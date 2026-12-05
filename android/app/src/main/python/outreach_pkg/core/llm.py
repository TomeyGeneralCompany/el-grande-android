"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import os
from pathlib import Path
import sys

from config import LLM
from core.logbook import get_logger

log = get_logger(__name__)


def _ensure_controller_client_path() -> None:
    here = Path(__file__).resolve()
    candidates = [
        here.parents[3] / "integrations" / "all_by_devoll",
        here.parents[2] / "integrations" / "all_by_devoll",
        Path("/opt/el-grande/integrations/all_by_devoll"),
    ]
    for path in candidates:
        if (path / "controller_client.py").is_file():
            text = str(path)
            if text not in sys.path:
                sys.path.insert(0, text)
            return


def spent_usd() -> float:
    return 0.0


def record_spend(prompt_tokens: int, completion_tokens: int) -> None:
    _ = (prompt_tokens, completion_tokens)


def available() -> bool:
    if not LLM.get("enabled", True):
        return False
    token = str(os.environ.get("EL_GRANDE_CONTROLLER_TOKEN") or "").strip()
    return len(token) >= 32


def ask_json(system: str, user: str, max_tokens: int = 800, label: str = "llm",
             temperature: float = 0.0) -> dict | None:
    if not available():
        log.warning("%s skipped: El Grande local Qwen controller token is not configured", label)
        return None
    _ensure_controller_client_path()
    try:
        from controller_client import ControllerError, run_qwen_json
    except ImportError as exc:
        log.warning("%s skipped: controller_client unavailable (%s)", label, exc)
        return None
    try:
        return run_qwen_json(
            service="outlead",
            operation=label,
            system=system,
            user=user,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=float(LLM.get("timeout_s", 7200.0)),
        )
    except ControllerError as exc:
        log.warning("%s controller call failed: %s", label, exc)
        return None
