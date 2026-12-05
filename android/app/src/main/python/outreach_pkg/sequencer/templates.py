"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re

from config import OUTREACH_IDENTITY
from enrichment import llm_writer
from sequencer import mailer

_HTML_TEMPLATE_PATH = Path(__file__).resolve().parent / "email_template.html"
_URL_RE = re.compile(r'https?://[^\s<>"]+')
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,15}")
_PHONE_RE = re.compile(r"(?:\+?1[\s.\-]?)?\(?([2-9][0-9]{2})\)?[\s.\-]?([2-9][0-9]{2})[\s.\-]?([0-9]{4})")


def _footer_note(service_fit: str | None = None) -> str:
    _ = service_fit
    note = str(os.environ.get("OUTREACH_REPLY_NOTE") or OUTREACH_IDENTITY.get("reply_note") or "").strip()
    return note or "Not a fit? Reply UNSUBSCRIBE and we will remove you immediately."


def _load(lead: dict | None) -> dict | None:
    if not isinstance(lead, dict):
        return None
    raw = lead.get("llm_emails")
    if not raw:
        return None
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("steps"), list):
        return None
    return parsed


def has_generated(lead: dict | None) -> bool:
    if not isinstance(lead, dict):
        return False
    if lead.get("email_gate_status") != "passed":
        return False
    return _load(lead) is not None


def _link_contact_details(escaped_text: str) -> str:
    """Turn escaped URLs, emails, and phone numbers into clickable HTML links."""
    tokens: list[str] = []

    def _stash(markup: str) -> str:
        idx = len(tokens)
        tokens.append(markup)
        return f"@@LINK{idx}@@"

    def _url_sub(match: re.Match) -> str:
        raw_url = match.group(0)
        trimmed = raw_url.rstrip(".,;:)")
        trail = raw_url[len(trimmed):]
        return _stash(f'<a href="{trimmed}" style="color:#0f6b64;text-decoration:underline;">{trimmed}</a>') + trail

    def _email_sub(match: re.Match) -> str:
        addr = match.group(0)
        return _stash(f'<a href="mailto:{addr}" style="color:#0f6b64;text-decoration:underline;">{addr}</a>')

    def _phone_sub(match: re.Match) -> str:
        shown = match.group(0)
        digits = f"{match.group(1)}{match.group(2)}{match.group(3)}"
        return _stash(f'<a href="tel:{digits}" style="color:#0f6b64;text-decoration:underline;">{shown}</a>')

    linked = _URL_RE.sub(_url_sub, escaped_text)
    linked = _EMAIL_RE.sub(_email_sub, linked)
    linked = _PHONE_RE.sub(_phone_sub, linked)
    for idx, markup in enumerate(tokens):
        linked = linked.replace(f"@@LINK{idx}@@", markup)
    return linked


def _render_html(greeting: str, body_raw: str, note: str) -> str:
    template = _HTML_TEMPLATE_PATH.read_text(encoding="utf-8")
    paragraphs = []
    for chunk in re.split(r"\n\s*\n", body_raw.strip()):
        lines = [_link_contact_details(html.escape(line)) for line in chunk.splitlines()]
        paragraphs.append('<p style="margin:0 0 14px 0;">' + "<br>".join(lines) + "</p>")

    if mailer._all_by_devoll_logo() is not None:
        biz = html.escape(str(os.environ.get("OUTREACH_BUSINESS_NAME") or OUTREACH_IDENTITY.get("business_name") or "Business"))
        paragraphs.append(
            f'<p style="margin:12px 0 14px 0;"><img src="cid:all-by-devoll-logo" '
            f'alt="{biz} logo" style="max-height:56px;width:auto;display:block;"></p>'
        )

    out = template.replace("__GREETING__", html.escape(greeting))
    out = out.replace("__BODY_HTML__", "".join(paragraphs))
    out = out.replace("__FOOTER_NOTE__", html.escape(note))
    return out


def render_email(service_fit: str | None, step: int,
                 lead: dict | None) -> tuple[str, str, str] | None:
    """Revalidate controller-gated copy and render (subject, plain_text, html)."""
    if not has_generated(lead):
        return None
    draft = _load(lead)
    if draft is None:
        return None
    steps = draft.get("steps") or []
    if not (0 <= int(step) < len(steps)):
        return None

    # Re-run deterministic controller verification before any send or preview.
    if hasattr(llm_writer, "validate_saved_sequence"):
        if not llm_writer.validate_saved_sequence(lead, draft):
            return None

    item = steps[int(step)]
    sections = item.get("sections") or {}
    subject = str(item.get("subject") or "").strip()
    greeting = str(sections.get("greeting") or "").strip()
    body_raw = str(item.get("body") or "").strip()
    if not body_raw:
        body_raw = "\n\n".join(
            str(sections.get(key) or "").strip()
            for key in ("business_intro", "research_intro", "tailored_benefit", "invitation", "closing")
            if str(sections.get(key) or "").strip()
        )
    if not subject or not greeting or not body_raw:
        return None

    note = _footer_note(service_fit)
    plain_text = f"{greeting}\n\n{body_raw}\n\n--\n{note}"
    html_body = _render_html(greeting, body_raw, note)
    return subject, plain_text, html_body
