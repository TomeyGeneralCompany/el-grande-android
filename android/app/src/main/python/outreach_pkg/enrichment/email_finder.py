"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

SOCIAL_PLATFORMS = ("facebook", "instagram", "linkedin", "youtube", "tiktok", "twitter")

_EMAIL_PATTERN = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,15}")
_CF_ATTR_PATTERN = re.compile(r'data-cfemail=["\']([0-9a-fA-F]{4,})["\']')
_PHONE_PATTERN = re.compile(r"(?:\+?1[\s.\-]?)?\(?([2-9][0-9]{2})\)?[\s.\-]?([2-9][0-9]{2})[\s.\-]?([0-9]{4})")
_ASSET_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".css", ".js", ".woff", ".woff2")
_ROLE_PREFIXES = frozenset({"info", "contact", "office", "service", "sales", "support", "hello", "admin", "estimates", "quotes"})
_FREEMAIL_HOSTS = frozenset({"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "aol.com", "icloud.com", "live.com", "proton.me"})
_IGNORED_HOSTS = frozenset({
    "example.com", "example.org", "example.net", "wixpress.com", "sentry.io",
    "sentry-next.wixpress.com", "googleapis.com", "googleusercontent.com",
    "w3.org", "schema.org", "cloudflare.com", "wordpress.org", "gravatar.com",
    "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com",
})
_IGNORED_SUBSTRINGS = ("noreply", "no-reply", "donotreply", "mailer-daemon", "webmaster@", "postmaster@", "abuse@")
_HEX_LOCAL = re.compile(r"^[0-9a-f]{16,}$")

_SOCIAL_HOST_MAP = {
    "facebook.com": "facebook",
    "fb.com": "facebook",
    "instagram.com": "instagram",
    "linkedin.com": "linkedin",
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "tiktok.com": "tiktok",
    "twitter.com": "twitter",
    "x.com": "twitter",
}
_SOCIAL_SKIP_PATHS = ("/sharer", "/share", "/intent", "/plugins", "/dialog", "/tr", "/privacy", "/terms", "/login", "/signup", "/hashtag", "/watch")


class _LinkScanner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._cur_href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href:
                self._cur_href = href
                self._buf = []

    def handle_data(self, data):
        if self._cur_href is not None:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._cur_href is not None:
            self.anchors.append((self._cur_href, " ".join("".join(self._buf).split())))
            self._cur_href = None
            self._buf = []


def decode_cfemail(hex_value: str) -> str:
    """Decode Cloudflare email protection hex payloads."""
    try:
        raw = bytes.fromhex(hex_value)
    except ValueError:
        return ""
    if len(raw) < 2:
        return ""
    key = raw[0]
    return "".join(chr(b ^ key) for b in raw[1:])


def deobfuscate(text: str) -> str:
    cleaned = unescape(str(text or ""))
    cleaned = re.sub(r"\s*(?:\[|\()\s*at\s*(?:\]|\))\s*", "@", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*(?:\[|\()\s*dot\s*(?:\]|\))\s*", ".", cleaned, flags=re.IGNORECASE)
    return cleaned


def domain_of(url: str | None) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = (urlsplit(raw).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def is_junk(email: str) -> bool:
    addr = str(email or "").strip().lower()
    if "@" not in addr or len(addr) > 254:
        return True
    if any(addr.endswith(ext) for ext in _ASSET_SUFFIXES):
        return True
    if any(bad in addr for bad in _IGNORED_SUBSTRINGS):
        return True
    local, _, host = addr.partition("@")
    if not local or not host or "." not in host:
        return True
    if _HEX_LOCAL.fullmatch(local):
        return True
    if host in _IGNORED_HOSTS or any(host.endswith("." + h) for h in _IGNORED_HOSTS):
        return True
    return False


def emails_from_html(page_html: str) -> list[str]:
    """Extract normalized, deduplicated candidate emails from raw HTML."""
    raw = str(page_html or "")
    found: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        addr = candidate.strip().strip(".,;:<>()[]\"'").lower()
        if addr and addr not in seen and not is_junk(addr):
            seen.add(addr)
            found.append(addr)

    parser = _LinkScanner()
    try:
        parser.feed(raw)
    except Exception:
        pass
    for href, _ in parser.anchors:
        if href.lower().startswith("mailto:"):
            target = unescape(href[7:]).split("?", 1)[0]
            for part in re.split(r"[,;]+", target):
                for m in _EMAIL_PATTERN.findall(part):
                    _add(m)

    for hex_str in _CF_ATTR_PATTERN.findall(raw):
        decoded = decode_cfemail(hex_str)
        for m in _EMAIL_PATTERN.findall(decoded):
            _add(m)

    searchable = deobfuscate(raw)
    for m in _EMAIL_PATTERN.findall(searchable):
        _add(m)

    return found


def score(email: str, site_domain: str = "") -> int:
    """Rank discovered emails so domain-matching business addresses win."""
    addr = str(email or "").strip().lower()
    local, _, host = addr.partition("@")
    host = host.removeprefix("www.")
    target = str(site_domain or "").strip().lower().removeprefix("www.")
    pts = 0
    if target and (host == target or host.endswith("." + target)):
        pts += 50
    elif host in _FREEMAIL_HOSTS:
        pts += 15
    else:
        pts += 25
    if local in _ROLE_PREFIXES:
        pts += 15
    elif re.fullmatch(r"[a-z]+[._]?[a-z]+", local):
        pts += 10
    return pts


def pick_best(emails: list[str], site_domain: str = "") -> tuple[str | None, list[str]]:
    clean = [e for e in emails if not is_junk(e)]
    ranked = sorted(dict.fromkeys(clean), key=lambda e: (-score(e, site_domain), e))
    return (ranked[0] if ranked else None), ranked


def contact_links(page_html: str, base_url: str,
                  hints: tuple[str, ...] = ("contact", "about", "team", "connect", "quote")) -> list[str]:
    """Find same-domain subpages likely to list public contact details."""
    base_host = domain_of(base_url)
    parser = _LinkScanner()
    try:
        parser.feed(str(page_html or ""))
    except Exception:
        return []

    seen: set[str] = set()
    scored: list[tuple[int, str]] = []
    for href, anchor_text in parser.anchors:
        low = href.lower()
        if low.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        absolute = urljoin(base_url, href).split("#", 1)[0]
        if not absolute.lower().startswith(("http://", "https://")):
            continue
        if base_host and domain_of(absolute) != base_host:
            continue
        if absolute.rstrip("/") == base_url.rstrip("/") or absolute in seen:
            continue
        path_and_text = f"{urlsplit(absolute).path} {anchor_text}".lower()
        rank = 0
        for idx, word in enumerate(hints):
            if word in path_and_text:
                rank = max(rank, 20 - idx)
        if rank > 0:
            seen.add(absolute)
            scored.append((rank, absolute))

    scored.sort(key=lambda item: (-item[0], len(item[1])))
    return [url for _, url in scored]


def phones_from_html(page_html: str, limit: int = 4) -> list[str]:
    """Extract clean US/North American phone numbers from tel: links and text."""
    raw = str(page_html or "")
    out: list[str] = []
    seen_digits: set[str] = set()

    def _record(a: str, b: str, c: str) -> None:
        digits = f"{a}{b}{c}"
        if digits not in seen_digits:
            seen_digits.add(digits)
            out.append(f"({a}) {b}-{c}")

    parser = _LinkScanner()
    try:
        parser.feed(raw)
    except Exception:
        pass
    for href, _ in parser.anchors:
        if href.lower().startswith("tel:"):
            for m in _PHONE_PATTERN.finditer(href[4:]):
                _record(m.group(1), m.group(2), m.group(3))
                if len(out) >= limit:
                    return out

    stripped = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    for m in _PHONE_PATTERN.finditer(unescape(stripped)):
        _record(m.group(1), m.group(2), m.group(3))
        if len(out) >= limit:
            break
    return out


def social_links_from_html(page_html: str, base_url: str = "") -> dict[str, str]:
    """Extract primary social profile links keyed by platform name."""
    parser = _LinkScanner()
    try:
        parser.feed(str(page_html or ""))
    except Exception:
        return {}
    profiles: dict[str, str] = {}
    for href, _ in parser.anchors:
        absolute = urljoin(base_url, href) if base_url else href
        if not absolute.lower().startswith(("http://", "https://")):
            continue
        parsed = urlsplit(absolute)
        host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
        platform = _SOCIAL_HOST_MAP.get(host)
        if not platform or platform in profiles:
            continue
        path = (parsed.path or "").strip()
        if not path or path == "/" or any(path.lower().startswith(bad) for bad in _SOCIAL_SKIP_PATHS):
            continue
        profiles[platform] = f"https://{host}{path.rstrip('/')}"
    return profiles
