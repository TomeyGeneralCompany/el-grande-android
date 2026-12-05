"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin

import httpx

from config import ENRICH
from enrichment import email_finder


@dataclass
class EnrichResult:
    place_key: str
    email: str | None = None
    all_emails: list[str] = field(default_factory=list)
    source: str | None = None
    status: str = "no_email"
    socials: dict[str, str] = field(default_factory=dict)
    phones: list[str] = field(default_factory=list)
    page_text: str | None = None
    business_name: str | None = None


class _IdentityParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.og_site_name = ""
        self.title = ""
        self.h1 = ""
        self.meta_texts: list[str] = []
        self._capture: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "meta":
            prop = attr_map.get("property", "").lower() or attr_map.get("name", "").lower()
            content = " ".join(attr_map.get("content", "").split())
            if prop in ("og:site_name", "application-name") and content and not self.og_site_name:
                self.og_site_name = content
            if prop in (
                "description",
                "og:title",
                "og:description",
                "twitter:title",
                "twitter:description",
                "keywords",
            ) and content:
                self.meta_texts.append(content)
        elif t == "title" and not self.title:
            self._capture = "title"
            self._buf = []
        elif t == "h1" and not self.h1:
            self._capture = "h1"
            self._buf = []

    def handle_data(self, data):
        if self._capture:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if self._capture and tag.lower() == self._capture:
            text = " ".join("".join(self._buf).split())
            if self._capture == "title":
                self.title = text
            elif self._capture == "h1":
                self.h1 = text
            self._capture = None
            self._buf = []


def _business_name_of(html_text: str) -> str:
    parser = _IdentityParser()
    try:
        parser.feed(str(html_text or ""))
    except Exception:
        return ""
    if parser.og_site_name and len(parser.og_site_name) <= 100:
        return parser.og_site_name
    for raw in (parser.title, parser.h1):
        if not raw:
            continue
        cleaned = re.split(r"\s+[|\-–—•:]\s+", raw, maxsplit=1)[0].strip()
        if 2 <= len(cleaned) <= 100 and cleaned.lower() not in {"home", "welcome", "index"}:
            return cleaned
    return ""


def _jsonld_texts(html_text: str) -> list[str]:
    """Extract readable business strings from JSON-LD script blocks."""
    out: list[str] = []
    for match in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        str(html_text or ""),
        flags=re.IGNORECASE | re.DOTALL,
    ):
        raw = match.group(1).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue

        def _walk(node):
            if isinstance(node, dict):
                for key in ("name", "description", "slogan", "knowsAbout", "serviceType", "areaServed"):
                    val = node.get(key)
                    if isinstance(val, str):
                        cleaned = " ".join(val.split())
                        if len(cleaned) >= 4:
                            out.append(cleaned)
                    elif isinstance(val, list):
                        for item in val:
                            if isinstance(item, str) and len(item.strip()) >= 4:
                                out.append(" ".join(item.split()))
                for val in node.values():
                    if isinstance(val, (dict, list)):
                        _walk(val)
            elif isinstance(node, list):
                for item in node:
                    _walk(item)

        _walk(data)
    return out


def _head_metadata_text(html_text: str) -> str:
    """Extract clean metadata and noscript fallback text for JS-rendered pages."""
    parser = _IdentityParser()
    try:
        parser.feed(str(html_text or ""))
    except Exception:
        pass
    candidates: list[str] = []
    if parser.title:
        candidates.append(parser.title)
    candidates.extend(parser.meta_texts)
    candidates.extend(_jsonld_texts(html_text))
    for match in re.finditer(
        r"<noscript[^>]*>(.*?)</noscript>",
        str(html_text or ""),
        flags=re.IGNORECASE | re.DOTALL,
    ):
        inner = " ".join(unescape(re.sub(r"<[^>]+>", " ", match.group(1))).split())
        if len(inner) >= 20 and "enable javascript" not in inner.lower():
            candidates.append(inner)
    seen: set[str] = set()
    unique: list[str] = []
    for item in candidates:
        cleaned = " ".join(unescape(str(item or "")).split())
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            unique.append(cleaned)
    joined = ". ".join(unique)
    if joined and joined[-1] not in ".?!":
        joined += "."
    return joined


def _text_of(html_text: str, cap: int = 8000) -> str:
    cleaned = re.sub(r"<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ",
                     str(html_text or ""), flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = " ".join(unescape(cleaned).split())
    return cleaned[:cap]


_SPA_CODE_NOISE = (
    "http://", "https://", "www.w3.org", "function(", "=>", "return ",
    "typeof ", "classname", "rgba(", "hsla(", "cubic-bezier", "addeventlistener",
    "document.", "window.", "console.", "webpack", "posthog", "request timed out",
    "failed to ", "cannot ", "invalid ", "unexpected ", "missing ", "expected ",
    "error:", "exception", "stack trace", "undefined", "notnull", "aria-",
    "data-testid", "xmlns", "viewbox", "translate(", "rotate(", "scale(",
    "keyframes", "@media", "font-family", "border-radius", "linear-gradient",
    "grid-cols-", "flex-col", "items-center", "justify-between", "bg-gradient",
    "text-muted", "hover:", "focus:", "dark:", "md:", "lg:", "sm:", "xl:",
    "apt installs", "npm install", "yarn ", "pip install",
)

_SPA_STRING_RE = re.compile(r'"([^"\\\n\r]{28,360})"')
_SPA_SVG_PATH_RE = re.compile(r"\b[MLHVCSQTAZmlhvcsqtaz]\s*-?\d")
_SPA_CSS_UTILITY_RE = re.compile(r"(?:^|\s)(?:px|py|mx|my|mt|mb|ml|mr|pt|pb|pl|pr|bg|text|border|rounded|shadow|gap|w|h|min-h|max-w)-[a-z0-9\[]")


def _same_origin_script_urls(html_text: str, base_url: str, site_host: str) -> list[str]:
    """Return bounded same-origin app script URLs from an HTML shell."""
    if not site_host:
        return []
    found: list[tuple[int, str]] = []
    seen: set[str] = set()
    for match in re.finditer(
        r'<script\b([^>]*)>',
        str(html_text or ""),
        flags=re.IGNORECASE,
    ):
        attrs = match.group(1)
        src_match = re.search(r'\bsrc\s*=\s*["\']([^"\']+)["\']', attrs, flags=re.IGNORECASE)
        if not src_match:
            continue
        raw_src = src_match.group(1).strip()
        if not raw_src or raw_src.startswith("data:"):
            continue
        full_url = urljoin(base_url, raw_src)
        if not full_url.lower().startswith(("http://", "https://")):
            continue
        if email_finder.domain_of(full_url) != site_host:
            continue
        if full_url in seen:
            continue
        seen.add(full_url)
        low_src = raw_src.lower()
        is_module = bool(re.search(r'\btype\s*=\s*["\']module["\']', attrs, flags=re.IGNORECASE))
        priority = 0 if (is_module or "/assets/index" in low_src or "/main" in low_src or "/app" in low_src) else 1
        found.append((priority, full_url))
    found.sort(key=lambda item: item[0])
    return [u for _, u in found[:2]]


def _extract_spa_bundle_text(js_text: str, cap: int = 5000) -> str:
    """Extract clean human-readable copy sentences from a same-origin SPA JS bundle."""
    if not js_text:
        return ""
    seen: set[str] = set()
    snippets: list[str] = []
    total_len = 0
    for match in _SPA_STRING_RE.finditer(js_text):
        raw = match.group(1).strip()
        if not raw or not raw[0].isupper():
            continue
        words = raw.split()
        if len(words) < 5:
            continue
        low = raw.lower()
        if any(noise in low for noise in _SPA_CODE_NOISE):
            continue
        if _SPA_SVG_PATH_RE.search(raw) or _SPA_CSS_UTILITY_RE.search(raw):
            continue
        if any(ch in raw for ch in ("{", "}", "<", ">", "=", ";", "`", "[", "]", "\\")):
            continue
        alpha_space = sum(1 for ch in raw if ch.isalpha() or ch.isspace())
        if alpha_space / max(1, len(raw)) < 0.78:
            continue
        # Reject camelCase or snake_case identifier lists.
        if re.search(r"[a-z][A-Z]|_[a-zA-Z]", raw):
            continue
        cleaned = " ".join(unescape(raw).split())
        if cleaned[-1] not in ".?!":
            cleaned = cleaned + "."
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        snippets.append(cleaned)
        total_len += len(cleaned) + 1
        if total_len >= cap:
            break
    return " ".join(snippets)[:cap]


def _fetch(client: httpx.Client, url: str) -> str | None:
    try:
        resp = client.get(url, follow_redirects=True)
    except httpx.HTTPError:
        return None
    if resp.status_code >= 400:
        return None
    ctype = (resp.headers.get("content-type") or "").lower()
    if ctype and "html" not in ctype and "text" not in ctype:
        return None
    limit = int(ENRICH.get("max_bytes", 1_500_000))
    return resp.text[:limit]


def _fetch_script(client: httpx.Client, url: str) -> str | None:
    """Fetch a bounded same-origin JavaScript asset for SPA text fallback."""
    try:
        resp = client.get(url, follow_redirects=True)
    except httpx.HTTPError:
        return None
    if resp.status_code >= 400:
        return None
    ctype = (resp.headers.get("content-type") or "").lower()
    if ctype and not any(tok in ctype for tok in ("javascript", "ecmascript", "text/")):
        return None
    limit = min(int(ENRICH.get("max_bytes", 1_500_000)), 1_000_000)
    return resp.text[:limit]


def harvest_site(place_key: str, website: str | None) -> EnrichResult:
    """Crawl a prospect's homepage and contact/about pages for emails, phones, and text."""
    url = str(website or "").strip()
    if not url:
        return EnrichResult(place_key=place_key, status="no_website")
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url

    site_host = email_finder.domain_of(url)
    timeout_s = float(ENRICH.get("timeout_s", 12.0))
    headers = {"User-Agent": ENRICH.get("user_agent", "ElGrandeBot/1.0")}

    with httpx.Client(timeout=timeout_s, headers=headers) as client:
        home_html = _fetch(client, url)
        if not home_html:
            return EnrichResult(place_key=place_key, status="unreachable")

        business_name = _business_name_of(home_html)
        home_text = _text_of(home_html)
        socials = email_finder.social_links_from_html(home_html, url)
        phones = email_finder.phones_from_html(home_html)
        found_emails: list[str] = []
        email_sources: dict[str, str] = {}

        for addr in email_finder.emails_from_html(home_html):
            found_emails.append(addr)
            email_sources.setdefault(addr, "homepage")

        max_subpages = int(ENRICH.get("max_subpages", 3))
        hints = tuple(ENRICH.get("contact_hints", ("contact", "about", "team", "quote")))
        extra_texts = [home_text] if home_text else []

        # Modern JS/React/Vite single-page apps often serve an empty <div id="root">
        # with metadata in <head> and page copy inside a same-origin module bundle.
        if len(home_text) < 250:
            meta_text = _head_metadata_text(home_html)
            if meta_text:
                extra_texts.append(meta_text)
            for script_url in _same_origin_script_urls(home_html, url, site_host):
                js_body = _fetch_script(client, script_url)
                if not js_body:
                    continue
                spa_text = _extract_spa_bundle_text(js_body, cap=5000)
                if spa_text:
                    extra_texts.append(spa_text)
                for addr in email_finder.emails_from_html(js_body):
                    found_emails.append(addr)
                    email_sources.setdefault(addr, "homepage")
                for p in email_finder.phones_from_html(js_body):
                    if p not in phones and len(phones) < 6:
                        phones.append(p)

        for sub_url in email_finder.contact_links(home_html, url, hints)[:max_subpages]:
            sub_html = _fetch(client, sub_url)
            if not sub_html:
                continue
            for addr in email_finder.emails_from_html(sub_html):
                found_emails.append(addr)
                email_sources.setdefault(addr, sub_url)
            for p in email_finder.phones_from_html(sub_html):
                if p not in phones and len(phones) < 6:
                    phones.append(p)
            for plat, link in email_finder.social_links_from_html(sub_html, sub_url).items():
                socials.setdefault(plat, link)
            sub_text = _text_of(sub_html, cap=3000)
            if sub_text:
                extra_texts.append(sub_text)

    best, ranked = email_finder.pick_best(found_emails, site_host)
    combined_text = " ".join(extra_texts).strip()[:10000] or None
    return EnrichResult(
        place_key=place_key,
        email=best,
        all_emails=ranked,
        source=email_sources.get(best) if best else None,
        status="enriched" if best else "no_email",
        socials=socials,
        phones=phones,
        page_text=combined_text,
        business_name=business_name or None,
    )
