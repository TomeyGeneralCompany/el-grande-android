"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from dataclasses import dataclass
import time
from urllib.parse import quote_plus

from config import MAPS_URL
from core.humanizer import pause
from core.reliability import guard_block


@dataclass
class SearchResult:
    kind: str        # list | single | empty
    query: str
    url: str = ""


def _wait_for_outcome(page, timeout_s: float = 15.0) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        guard_block(page)
        if page.locator('div[role="feed"]').count() > 0:
            return "list"
        if "/maps/place/" in (page.url or "") and page.locator("h1").count() > 0:
            return "single"
        try:
            body = page.locator("body").inner_text(timeout=600)
            if "can't find" in body.lower() or "no results found" in body.lower():
                return "empty"
        except Exception:
            pass
        time.sleep(0.4)
    return "list" if page.locator('a[href*="/maps/place/"]').count() > 0 else "empty"


def run_search(page, query: str) -> SearchResult:
    """Open Google Maps search results for a local trade + location query."""
    target_url = f"{MAPS_URL}/search/{quote_plus(str(query or '').strip())}/"
    page.goto(target_url, wait_until="domcontentloaded")
    pause("search")
    kind = _wait_for_outcome(page)
    return SearchResult(kind=kind, query=query, url=page.url or target_url)
