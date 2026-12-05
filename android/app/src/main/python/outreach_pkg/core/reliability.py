"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import time

from core.logbook import get_logger

log = get_logger(__name__)

try:
    from playwright.sync_api import Error as _PlaywrightError
    from playwright.sync_api import TimeoutError as _PlaywrightTimeout
    TRANSIENT: tuple[type[BaseException], ...] = (
        _PlaywrightTimeout, _PlaywrightError, TimeoutError, ConnectionError, OSError
    )
except ImportError:
    TRANSIENT = (TimeoutError, ConnectionError, OSError)

_CHALLENGE_URLS = ("/sorry/", "accounts.google.com/v3/signin/challenge", "consent.google.com/ml")
_CHALLENGE_TEXTS = (
    "unusual traffic from your computer network",
    "verify you are human",
    "detected unusual traffic",
)


class BlockDetected(RuntimeError):
    """Raised when a remote directory serves a CAPTCHA or rate-limit wall."""


def detect_block(page) -> str | None:
    try:
        current_url = (page.url or "").lower()
    except Exception:
        return None
    for marker in _CHALLENGE_URLS:
        if marker in current_url:
            return f"challenge URL ({marker})"
    try:
        snippet = (page.locator("body").inner_text(timeout=1500) or "").lower()[:2000]
    except Exception:
        return None
    for phrase in _CHALLENGE_TEXTS:
        if phrase in snippet:
            return f"challenge page ({phrase})"
    return None


def guard_block(page) -> None:
    reason = detect_block(page)
    if reason:
        raise BlockDetected(f"Remote directory blocked session: {reason}")


def retry(action, *, label: str = "operation", attempts: int = 3):
    """Execute action with exponential backoff on transient failures."""
    last_exc: BaseException | None = None
    for idx in range(1, max(1, int(attempts)) + 1):
        try:
            return action()
        except BlockDetected:
            raise
        except TRANSIENT as exc:
            last_exc = exc
            if idx >= attempts:
                break
            wait_s = min(8.0, 1.5 * idx)
            log.warning("%s failed (attempt %d/%d): %s; retrying in %.1fs",
                        label, idx, attempts, exc, wait_s)
            time.sleep(wait_s)
    if last_exc is not None:
        raise last_exc
    return None
