"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from core.humanizer import pause
from core.ids import place_key_from_url
from core.models import Listing
from core.reliability import guard_block


def _harvest_visible(page, seen: dict[str, Listing]) -> int:
    added = 0
    anchors = page.locator('a[href*="/maps/place/"]')
    count = anchors.count()
    for idx in range(count):
        el = anchors.nth(idx)
        try:
            href = el.get_attribute("href") or ""
            label = (el.get_attribute("aria-label") or el.inner_text() or "").strip()
        except Exception:
            continue
        if "/maps/place/" not in href:
            continue
        key = place_key_from_url(href)
        if key in seen:
            continue
        seen[key] = Listing(name=label or "Unnamed business", url=href, place_key=key)
        added += 1
    return added


def collect_listings(page, quiet: int = 4, target: int = 40) -> list[Listing]:
    """Scroll the Google Maps results feed until target listings or end of list."""
    seen: dict[str, Listing] = {}
    stagnant = 0
    feed = page.locator('div[role="feed"]').first

    while len(seen) < max(1, int(target)) and stagnant < max(1, int(quiet)):
        guard_block(page)
        gained = _harvest_visible(page, seen)
        stagnant = 0 if gained > 0 else stagnant + 1
        if len(seen) >= target:
            break
        try:
            feed.evaluate("node => { node.scrollTop = node.scrollHeight; }")
        except Exception:
            break
        pause("scroll")
        try:
            text = (feed.inner_text(timeout=800) or "").lower()
            if "you've reached the end of the list" in text:
                break
        except Exception:
            pass

    return list(seen.values())[:target]
