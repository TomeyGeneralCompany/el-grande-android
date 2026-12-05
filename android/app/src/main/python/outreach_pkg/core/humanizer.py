"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import random
import time

from config import DELAYS


def pause_range(lo: float, hi: float) -> float:
    """Sleep for a randomized interval between lo and hi seconds."""
    low = max(0.0, float(lo))
    high = max(low, float(hi))
    duration = random.uniform(low, high)
    time.sleep(duration)
    return duration


def pause(kind: str) -> float:
    """Sleep using the named pacing band from config.DELAYS."""
    band = DELAYS.get(kind, (0.4, 1.0))
    return pause_range(band[0], band[1])


def type_like_human(page, selector: str, text: str) -> None:
    """Fill a search input with realistic keystroke spacing."""
    field = page.locator(selector).first
    field.click()
    field.fill("")
    for ch in str(text or ""):
        field.type(ch, delay=random.randint(35, 110))
