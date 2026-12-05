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
_SINK = None


def set_sink(fn) -> None:
    """Register an in-process event callback (used by Android embedded WebUI)."""
    global _SINK
    _SINK = fn


def emit(kind: str, payload: dict) -> None:
    """Write a structured stream marker when launched by the local web UI."""
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    sink = _SINK
    if sink is not None:
        try:
            sink(kind.lower(), encoded)
        except Exception:
            pass
    if not _ACTIVE:
        return
    sys.stdout.write(f"@@{kind}@@{encoded}\n")
    sys.stdout.flush()
