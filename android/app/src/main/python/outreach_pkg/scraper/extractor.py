"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import re

from core.humanizer import pause
from core.logbook import get_logger
from core.models import Lead
from core.reliability import guard_block, retry

log = get_logger(__name__)

_RATING_PATTERN = re.compile(r"([0-9](?:\.[0-9])?)\s*\(([\d,]+)\)")

_CARD_READ_JS = """() => {
  const txt = sel => {
    const el = document.querySelector(sel);
    return el ? (el.textContent || '').trim() : '';
  };
  const attr = (sel, name) => {
    const el = document.querySelector(sel);
    return el ? (el.getAttribute(name) || '').trim() : '';
  };
  const phoneBtn = document.querySelector('button[data-item-id^="phone:tel:"]');
  const phoneId = phoneBtn ? (phoneBtn.getAttribute('data-item-id') || '') : '';
  const phoneText = phoneBtn ? (phoneBtn.textContent || '').trim() : '';
  const addrBtn = document.querySelector('button[data-item-id="address"]');
  const siteLink = document.querySelector('a[data-item-id="authority"]');
  const catBtn = document.querySelector('button[jsaction*="category"]');
  const ratingEl = document.querySelector('div.F7nice');
  const openEl = document.querySelector('span[aria-label*="Open"], span[aria-label*="Closed"]');
  return {
    name: txt('h1'),
    category: catBtn ? (catBtn.textContent || '').trim() : '',
    address: addrBtn ? (addrBtn.textContent || '').trim() : '',
    phone_text: phoneText,
    phone_id: phoneId,
    website: siteLink ? (siteLink.getAttribute('href') || '').trim() : '',
    rating_blob: ratingEl ? (ratingEl.textContent || '').trim() : '',
    open_label: openEl ? (openEl.getAttribute('aria-label') || openEl.textContent || '').trim() : '',
  };
}"""


class NoConnection(RuntimeError):
    """Raised when a listing panel fails to load business metadata."""


def _clean(val: str | None) -> str | None:
    text = " ".join(str(val or "").split()).strip()
    return text or None


def _parse_rating(blob: str | None) -> tuple[float | None, int | None]:
    m = _RATING_PATTERN.search(str(blob or ""))
    if not m:
        return None, None
    try:
        return float(m.group(1)), int(m.group(2).replace(",", ""))
    except ValueError:
        return None, None


def _parse_open_state(raw: str | None) -> str | None:
    low = str(raw or "").lower()
    if "permanently closed" in low:
        return "Permanently closed"
    if "temporarily closed" in low:
        return "Temporarily closed"
    if "open" in low:
        return "Open"
    if "closed" in low:
        return "Closed"
    return None


def extract_lead(page, listing, query: str, want_reviews: bool = False) -> Lead | None:
    """Open a Google Maps place URL and extract public business contact fields."""
    _ = want_reviews

    def _open_and_read():
        page.goto(listing.url, wait_until="domcontentloaded")
        page.locator("h1").first.wait_for(timeout=12000)
        pause("listing")
        guard_block(page)
        return page.evaluate(_CARD_READ_JS)

    try:
        raw = retry(_open_and_read, label=f"extract {listing.name}", attempts=2) or {}
    except Exception as exc:
        log.warning("Skipping listing %r: %s", listing.name, exc)
        return None

    rating, reviews = _parse_rating(raw.get("rating_blob"))
    phone = _clean(raw.get("phone_text"))
    if not phone and str(raw.get("phone_id") or "").startswith("phone:tel:"):
        phone = _clean(str(raw["phone_id"]).split("phone:tel:", 1)[-1])

    return Lead(
        place_key=listing.place_key,
        name=_clean(raw.get("name")) or listing.name,
        category=_clean(raw.get("category")),
        address=_clean(raw.get("address")),
        phone=phone,
        website=_clean(raw.get("website")),
        rating=rating,
        reviews=reviews,
        maps_url=listing.url,
        query=query,
        open_state=_parse_open_state(raw.get("open_label")),
    )


def lead_passes(lead: Lead, *, min_rating: float | None = None,
                require_website: bool = False, skip_closed: bool = False) -> bool:
    if require_website and not lead.website:
        return False
    if skip_closed and lead.open_state in ("Permanently closed", "Temporarily closed"):
        return False
    if min_rating is not None and (lead.rating is None or lead.rating < float(min_rating)):
        return False
    return True
