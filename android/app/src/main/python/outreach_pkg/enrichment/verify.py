"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from functools import lru_cache
import os
import re

import dns.resolver
import httpx

from config import MAILBOX_VERIFY

_SYNTAX_PATTERN = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,15}$")
_SAMPLE_LOCALS = frozenset({"test", "testing", "sample", "demo", "user", "yourname", "name", "email", "someone"})
_SAMPLE_DOMAINS = re.compile(r"^(?:example|test|domain|company|yourdomain|yoursite|email)\.[a-z]+$", re.IGNORECASE)
_REOON_ENDPOINT = "https://emailverifier.reoon.com/api/v1/verify"
_REOON_STATUS = {
    "safe": "valid",
    "role_account": "valid",
    "catch_all": "risky",
    "unknown": "unknown",
    "invalid": "invalid",
    "disabled": "invalid",
    "disposable": "invalid",
    "spamtrap": "invalid",
    "inbox_full": "risky",
}


def is_placeholder(email: str) -> bool:
    addr = str(email or "").strip().lower()
    if "@" not in addr:
        return True
    local, _, domain = addr.partition("@")
    return local in _SAMPLE_LOCALS or bool(_SAMPLE_DOMAINS.fullmatch(domain))


@lru_cache(maxsize=512)
def _domain_accepts_mail(domain: str) -> str:
    resolver = dns.resolver.Resolver()
    resolver.lifetime = 5.0
    resolver.timeout = 4.0
    try:
        answers = resolver.resolve(domain, "MX")
        if any(str(r.exchange).strip(".") for r in answers):
            return "valid"
        return "invalid"
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        try:
            resolver.resolve(domain, "A")
            return "risky"
        except Exception:
            return "invalid"
    except Exception:
        return "unknown"


def verify_email(email: str) -> str:
    """Validate email syntax, placeholder rules, and DNS mail-domain records."""
    addr = str(email or "").strip().lower()
    if not _SYNTAX_PATTERN.fullmatch(addr) or is_placeholder(addr):
        return "invalid"
    _, _, domain = addr.partition("@")
    return _domain_accepts_mail(domain)


def mailbox_status(email: str) -> str | None:
    """Optional Reoon mailbox check when REOON_API_KEY is configured."""
    if not MAILBOX_VERIFY.get("enabled", True):
        return None
    api_key = str(os.environ.get("REOON_API_KEY") or "").strip()
    if not api_key:
        return None
    try:
        resp = httpx.get(
            _REOON_ENDPOINT,
            params={"email": email, "key": api_key, "mode": MAILBOX_VERIFY.get("mode", "power")},
            timeout=float(MAILBOX_VERIFY.get("timeout_s", 30.0)),
        )
        if resp.status_code != 200:
            return None
        verdict = str((resp.json() or {}).get("status") or "").strip().lower()
        mapped = _REOON_STATUS.get(verdict)
        if verdict == "catch_all" and MAILBOX_VERIFY.get("catch_all_ok"):
            return "valid"
        return mapped
    except (httpx.HTTPError, ValueError):
        return None


def best_verified(ranked_emails: list[str]) -> tuple[str | None, str]:
    """Select the highest-ranked deliverable email and its verification status."""
    fallback: tuple[str, str] | None = None
    for candidate in ranked_emails or []:
        dns_status = verify_email(candidate)
        if dns_status == "invalid":
            continue
        live_status = mailbox_status(candidate)
        final_status = live_status or dns_status
        if final_status == "valid":
            return candidate, "valid"
        if final_status in ("risky", "unknown") and fallback is None:
            fallback = (candidate, final_status)
    if fallback is not None:
        return fallback
    return (ranked_emails[0], "invalid") if ranked_emails else (None, "unknown")
