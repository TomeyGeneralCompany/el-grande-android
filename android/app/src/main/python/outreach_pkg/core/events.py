"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import json
import os
import sys

LEAD = "LEAD"
LEAD_UPDATE = "LEADUPDATE"
CURSOR = "CURSOR"
SYNC = "SYNC"

_ACTIVE = os.environ.get("LEADSCAN_EMIT_JSON") == "1"


def emit(kind: str, payload: dict) -> None:
    """Write a structured stream marker when launched by the local web UI."""
    if not _ACTIVE:
        return
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(f"@@{kind}@@{encoded}\n")
    sys.stdout.flush()
