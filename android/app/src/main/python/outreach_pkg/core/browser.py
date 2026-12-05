"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import re

from config import BROWSER, LOGS_DIR, PROFILE_DIR
from core.logbook import get_logger
from core.reliability import guard_block

log = get_logger(__name__)

GOOGLE_AUTH_COOKIES = frozenset({"SID", "HSID", "SSID", "APISID", "SAPISID", "__Secure-1PSID"})


def is_signed_in(context) -> bool:
    try:
        names = {c.get("name") for c in context.cookies("https://www.google.com")}
    except Exception:
        return False
    return bool(names & GOOGLE_AUTH_COOKIES)


def save_failure_screenshot(page, label: str) -> Path | None:
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", str(label or "error").lower()).strip("-")[:40] or "error"
        target = LOGS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}.png"
        page.screenshot(path=str(target))
        return target
    except Exception:
        return None


def _dismiss_consent(page) -> None:
    for label in ("Accept all", "Reject all", "I agree"):
        try:
            btn = page.get_by_role("button", name=label).first
            if btn.is_visible(timeout=800):
                btn.click(timeout=1500)
                return
        except Exception:
            continue


@contextmanager
def maps_session(*, warm: bool = True, locale: str = "en-US",
                 headless: bool | None = None):
    """Open a local persistent Chromium context for Google Maps discovery."""
    from playwright.sync_api import sync_playwright

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    use_headless = BROWSER.get("headless", False) if headless is None else bool(headless)
    vw, vh = BROWSER.get("viewport", (1366, 860))

    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=use_headless,
            locale=locale,
            viewport={"width": vw, "height": vh},
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(int(BROWSER.get("timeout_ms", 25000)))
            if warm:
                page.goto("https://www.google.com/maps", wait_until="domcontentloaded")
                _dismiss_consent(page)
                guard_block(page)
            yield page
        finally:
            context.close()
