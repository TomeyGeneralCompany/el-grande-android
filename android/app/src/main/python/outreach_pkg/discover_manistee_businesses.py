"""Discover Manistee County businesses from the public Chamber directory.

The job is resumable, rate-limited, and local. It reads public member pages,
keeps only county-local listings (or flags their location for review), then
uses the existing website email finder, verifier, qualifier, and local Qwen
writer. It never sends email.
"""
from __future__ import annotations

import html
import json
import os
import re
import string
import time
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

from core.logbook import get_logger, setup_logging
from enrich import run_enrichment
from qualify import run_qualifier
from storage import store

SOURCE = "Manistee Area Chamber"
DIRECTORY_ROOT = "https://business.manisteechamber.com"
SOURCE_KEY = "manistee-chamber-directory-cursor"
USER_AGENT = "ElGrandeLocalProspectDiscovery/1.0"
ZIP_CODES = {"49411", "49613", "49614", "49619", "49625", "49626",
             "49634", "49645", "49660", "49675", "49689"}
LOCALITIES = {"arcadia", "bear lake", "brethren", "copemish", "eastlake",
              "filer city", "filer township", "free soil", "kaleva",
              "manistee", "onekama", "wellston", "stronach", "oak hill"}
PROFILE_LIMIT = max(1, int(os.environ.get("MANISTEE_DIRECTORY_BATCH_SIZE", "100")))
REQUEST_GAP_S = 0.4
log = get_logger(__name__)


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.text = []
        self.heading = []
        self._anchor = None
        self._in_h1 = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self._anchor = {"href": attrs.get("href", ""), "text": []}
        elif tag == "h1":
            self._in_h1 = True
        if tag in {"br", "p", "div", "li", "h1", "h2", "h3", "tr"}:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag == "a" and self._anchor is not None:
            self._anchor["text"] = " ".join(self._anchor["text"]).strip()
            self.anchors.append(self._anchor)
            self._anchor = None
        elif tag == "h1":
            self._in_h1 = False
        if tag in {"p", "div", "li", "h1", "h2", "h3", "tr"}:
            self.text.append("\n")

    def handle_data(self, data):
        value = data.strip()
        if not value:
            return
        self.text.append(value)
        if self._anchor is not None:
            self._anchor["text"].append(value)
        if self._in_h1:
            self.heading.append(value)

    @property
    def plain_text(self):
        return re.sub(r"\s+", " ", html.unescape(" ".join(self.text))).strip()


def _fetch(client, url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {
            "business.manisteechamber.com"}:
        raise ValueError("Refusing directory URL outside the Chamber host")
    response = client.get(url)
    response.raise_for_status()
    if len(response.content) > 2_000_000:
        raise ValueError("Directory page exceeded 2 MB")
    return response.text


def _member_urls(page):
    parser = PageParser()
    parser.feed(page)
    found = set()
    for anchor in parser.anchors:
        target = urljoin(DIRECTORY_ROOT, anchor["href"])
        parsed = urlparse(target)
        if (parsed.hostname == "business.manisteechamber.com" and
                parsed.path.startswith("/list/member/")):
            found.add(target.split("#", 1)[0])
    return found


def _county_match(address):
    text = (address or "").lower()
    zips = re.findall(r"\b\d{5}\b", text)
    if any(code in ZIP_CODES for code in zips):
        return True
    return any(re.search(rf"\b{re.escape(place)}\b", text)
               for place in LOCALITIES)


def _profile(page, source_url):
    parser = PageParser()
    parser.feed(page)
    text = parser.plain_text
    name = " ".join(parser.heading).strip()
    if not name:
        return None

    website = ""
    for anchor in parser.anchors:
        target = urljoin(source_url, anchor["href"])
        host = (urlparse(target).hostname or "").lower()
        label = anchor["text"].strip().lower()
        if ("visit website" in label and host and
                host != "business.manisteechamber.com" and
                not host.endswith(".manisteechamber.com") and
                urlparse(target).scheme in {"http", "https"}):
            website = target
            break

    address = ""
    for anchor in parser.anchors:
        label = anchor["text"].strip()
        if "MI" in label and re.search(r"\b\d{5}\b", label):
            address = re.sub(r"\s+", " ", label)
            break
    if not address:
        match = re.search(r"([^|]{0,120}\b(?:MI|Michigan)\s+\d{5}(?:-\d{4})?)", text)
        if match:
            address = match.group(1).strip()

    phone = ""
    for found in re.findall(r"(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}", text):
        digits = re.sub(r"\D", "", found)
        if digits.endswith("2317232575"):
            continue  # Chamber footer number, not the member's number.
        phone = found.strip()
        break

    category = ""
    match = re.search(r"Categories\s+(.+?)\s+Driving Directions", text,
                      re.IGNORECASE)
    if match:
        category = match.group(1).strip()
    return {"name": name, "website": website, "address": address,
            "phone": phone, "category": category or "Chamber member",
            "source_url": source_url}


def _cursor_get(conn):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (SOURCE_KEY,)).fetchone()
    if not row:
        return 0
    try:
        return max(0, int(json.loads(row[0]).get("offset", 0)))
    except (ValueError, TypeError, json.JSONDecodeError):
        return 0


def _cursor_set(conn, offset):
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                 (SOURCE_KEY, json.dumps({"offset": offset})))
    conn.commit()


def discover_chamber_listings(conn, *, profile_limit: int = PROFILE_LIMIT,
                              now: str | None = None) -> dict:
    """Compile & deduplicate Manistee Chamber businesses and websites without LLM drafting."""
    now = now or datetime.now().astimezone().isoformat(timespec="seconds")
    start = _cursor_get(conn)
    urls = []
    with httpx.Client(timeout=20.0, follow_redirects=True,
                      headers={"User-Agent": USER_AGENT}) as client:
        for letter in string.ascii_lowercase:
            url = f"{DIRECTORY_ROOT}/list/searchalpha/{letter}"
            try:
                page_urls = _member_urls(_fetch(client, url))
                urls.extend(sorted(page_urls))
                log.info("Directory letter %s: %d member profiles", letter.upper(),
                         len(page_urls))
            except Exception as exc:
                log.warning("Could not read Chamber index %s (%s)",
                            letter.upper(), type(exc).__name__)
            time.sleep(REQUEST_GAP_S)

        urls = list(dict.fromkeys(urls))
        if not urls:
            log.error("The Chamber directory returned no member pages.")
            return {
                "ok": False, "found": 0, "new": 0, "merged": 0,
                "with_website": 0, "unverified_location": 0,
                "failed": 0, "total_directory": 0, "next_offset": start,
            }
        if start >= len(urls):
            start = 0
        cap = max(1, int(profile_limit))
        batch = urls[start:start + cap]
        inserted = updated = unverified_location = with_website = failed = 0
        log.info("Scanning profiles %d-%d of %d (batch cap %d).",
                 start + 1, start + len(batch), len(urls), cap)
        for index, url in enumerate(batch, start=start + 1):
            try:
                item = _profile(_fetch(client, url), url)
                if not item:
                    failed += 1
                    continue
                verified = _county_match(item["address"])
                _, is_new = store.record_directory_lead(
                    conn, item, SOURCE, now, verified)
                inserted += int(is_new)
                updated += int(not is_new)
                unverified_location += int(not verified)
                with_website += int(bool(item["website"]))
                log.info("[%d/%d] %s | website=%s | county=%s",
                         index, len(urls), item["name"],
                         "yes" if item["website"] else "no",
                         "verified" if verified else "review")
            except Exception as exc:
                failed += 1
                log.warning("Could not read member profile (%s)",
                            type(exc).__name__)
            finally:
                _cursor_set(conn, index)
                time.sleep(REQUEST_GAP_S)

        next_offset = start + len(batch)
        if next_offset >= len(urls):
            _cursor_set(conn, 0)
            next_offset = 0
            log.info("Reached the end of the Chamber directory; next scan starts over.")
        log.info("Directory scan: %d new, %d refreshed, %d with websites, "
                 "%d location-review, %d failed; next offset %d/%d.",
                 inserted, updated, with_website, unverified_location, failed,
                 next_offset, len(urls))
        return {
            "ok": True,
            "found": inserted + updated,
            "new": inserted,
            "merged": updated,
            "with_website": with_website,
            "unverified_location": unverified_location,
            "failed": failed,
            "total_directory": len(urls),
            "next_offset": next_offset,
        }


def main() -> int:
    setup_logging("manistee-directory-discovery")
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    with store.connect() as conn:
        result = discover_chamber_listings(conn, profile_limit=PROFILE_LIMIT, now=now)
        if not result.get("ok"):
            return 2
        log.info("Finding public website emails and drafting with local Qwen…")
        enrich_counts = run_enrichment(conn, discovery_source=SOURCE, workers=2)
        qualify_counts = run_qualifier(conn, discovery_source=SOURCE)
        log.info("Email scan: %d websites, %d valid emails; %d businesses qualified.",
                 enrich_counts.get("total", 0), enrich_counts.get("valid", 0),
                 qualify_counts.get("qualified", 0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
