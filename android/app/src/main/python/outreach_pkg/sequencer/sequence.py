"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from config import SEQUENCE

_ACTIVE_DELAYS: list[int] | None = None


def set_delays(delays: list[int] | None) -> None:
    global _ACTIVE_DELAYS
    if delays and delays[0] == 0:
        _ACTIVE_DELAYS = [int(d) for d in delays]
    else:
        _ACTIVE_DELAYS = None


def _delays() -> list[int]:
    return list(_ACTIVE_DELAYS if _ACTIVE_DELAYS is not None else SEQUENCE["step_delay_days"])


@dataclass
class StepPlan:
    step_sent: int
    next_step: int | None
    next_send_at: str | None
    completed: bool


def total_steps() -> int:
    return len(_delays())


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(str(ts))


def plan_step(current_step: int, first_sent_at: str | None, now: str) -> StepPlan:
    """Compute the next step timestamp after sending current_step."""
    delays = _delays()
    anchor = _parse(first_sent_at or now)
    upcoming = int(current_step) + 1
    if upcoming >= len(delays):
        return StepPlan(step_sent=int(current_step), next_step=None,
                        next_send_at=None, completed=True)
    target = anchor + timedelta(days=int(delays[upcoming]))
    return StepPlan(
        step_sent=int(current_step),
        next_step=upcoming,
        next_send_at=target.isoformat(timespec="seconds"),
        completed=False,
    )


def checklist(lead_email: str | None, suppressed: bool) -> tuple[bool, str]:
    if not lead_email or "@" not in str(lead_email):
        return False, "missing_email"
    if suppressed:
        return False, "suppressed"
    return True, "ok"
