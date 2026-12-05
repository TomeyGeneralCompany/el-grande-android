"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import hashlib
import re

_CID_PATTERN = re.compile(r"0x[0-9a-fA-F]+:0x[0-9a-fA-F]+")


def place_key_from_url(url: str) -> str:
    """Derive a stable primary key for a business listing URL."""
    raw = str(url or "").strip()
    match = _CID_PATTERN.search(raw)
    if match:
        return match.group(0).lower()
    digest = hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:24]
    return f"url:{digest}"
