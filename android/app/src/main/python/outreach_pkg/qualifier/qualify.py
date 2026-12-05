"""El Grande local business qualifier.

Pure deterministic rules over already-collected prospect fields — zero network
calls, zero LLM overhead, instant on any laptop. Evaluates each prospect on
actual local outreach readiness (verified email, callable phone, website text
for Qwen research, and service-area match) instead of generic SaaS agency tiers.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re

from config import QUALIFY

SOCIAL_FIELDS = ("facebook", "instagram", "linkedin", "youtube", "tiktok", "twitter")
CLOSED_STATES = {"Permanently closed", "Temporarily closed"}
_BAD_EMAIL_STATUSES = {"invalid", "bounced", "suppressed"}


@dataclass
class Qualification:
    quality_score: int
    service_fit: str | None
    fit_reason: str | None
    qualify_status: str


def _get(row, key, default=None):
    try:
        val = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if val is None else val


def is_closed(row) -> bool:
    return str(_get(row, "open_state", "") or "").strip() in CLOSED_STATES


def has_phone(row) -> bool:
    for field in ("phone", "website_phones"):
        raw = str(_get(row, field, "") or "").strip()
        if len(re.sub(r"\D", "", raw)) >= 10:
            return True
    return False


def has_usable_email(row) -> bool:
    email = str(_get(row, "email", "") or "").strip()
    if not email or "@" not in email:
        return False
    status = str(_get(row, "email_status", "") or "").strip().lower()
    return status not in _BAD_EMAIL_STATUSES


def has_social(row) -> bool:
    return any(bool(_get(row, field)) for field in SOCIAL_FIELDS)


def is_reachable(row) -> bool:
    return has_usable_email(row) or has_phone(row)


def _matches_service_area(row) -> bool:
    if _get(row, "location_verified"):
        return True
    configured_loc = str(os.environ.get("OUTREACH_LOCATION", "") or "").strip().lower()
    if not configured_loc:
        return False
    haystack = " ".join(
        str(_get(row, f, "") or "") for f in ("address", "query", "discovery_source")
    ).lower()
    tokens = [
        tok for tok in re.split(r"[^a-z0-9]+", configured_loc)
        if len(tok) >= 4 and tok not in {"county", "area", "region", "michigan"}
    ]
    return any(tok in haystack for tok in tokens)


def score_lead(row) -> int:
    """Compute a 0–100 local outreach readiness score."""
    if is_closed(row) or not is_reachable(row):
        return 0

    points = QUALIFY["points"]
    score = 0

    email = str(_get(row, "email", "") or "").strip()
    email_status = str(_get(row, "email_status", "") or "").strip().lower()
    if email and "@" in email:
        if email_status == "valid":
            score += points.get("email_valid", 30)
        elif email_status == "risky":
            score += points.get("email_risky", 15)
        elif email_status not in _BAD_EMAIL_STATUSES:
            score += 12

    if has_phone(row):
        score += max(points.get("has_phone", 10), 15)

    if str(_get(row, "website", "") or "").strip():
        score += max(points.get("has_website", 10), 15)

    if len(str(_get(row, "website_text", "") or "").strip()) >= 120:
        score += 10

    if _matches_service_area(row):
        score += 15

    if has_social(row):
        score += points.get("has_social", 5)

    rating = _get(row, "rating")
    if isinstance(rating, (int, float)):
        if rating >= QUALIFY.get("rating_good", 4.0):
            score += points.get("rating_4", 10)
        if rating >= QUALIFY.get("rating_great", 4.5):
            score += points.get("rating_45", 5)

    reviews = _get(row, "reviews") or 0
    if isinstance(reviews, (int, float)) and reviews >= QUALIFY.get("reviews_established", 20):
        score += points.get("reviews_20", 10)

    if str(_get(row, "open_state", "") or "").strip() == "Open":
        score += points.get("open_now", 5)

    return max(0, min(100, int(score)))


def fit_service(row) -> tuple[str | None, str | None]:
    """Return (outreach_channel_fit, concise business-grounded summary)."""
    if is_closed(row) or not is_reachable(row):
        return None, None

    email_ok = has_usable_email(row)
    phone_ok = has_phone(row)
    website_ok = bool(str(_get(row, "website", "") or "").strip())

    if email_ok and phone_ok:
        channel = "email_and_call"
    elif email_ok:
        channel = "email_outreach"
    else:
        channel = "call_outreach"

    # Preserve an operator-supplied or discovery-supplied fit reason when present
    # and not from legacy agency templates.
    existing = str(_get(row, "fit_reason", "") or "").strip()
    legacy_markers = (
        "ai agent to handle inquiry volume",
        "automating follow-ups, bookings, and review requests",
        "needs a digital presence",
        "weak or outdated online presence",
    )
    if existing and not any(m in existing.lower() for m in legacy_markers):
        return channel, existing

    category = str(_get(row, "category", "") or "local business").strip()
    channels = []
    if email_ok:
        channels.append("verified email" if str(_get(row, "email_status", "")).lower() == "valid" else "public email")
    if phone_ok:
        channels.append("phone")
    if website_ok:
        channels.append("website")
    detail = ", ".join(channels)
    if _matches_service_area(row):
        return channel, f"Local {category} in service area ({detail})"
    return channel, f"{category} ready for outreach ({detail})"


def status_for(row, score: int) -> str:
    if is_closed(row) or not is_reachable(row):
        return "skip"
    if score < QUALIFY.get("min_qualified_score", 30):
        return "low_priority"
    return "qualified"


def qualify(row) -> Qualification:
    """Run deterministic local qualification on one prospect row."""
    score = score_lead(row)
    fit, reason = fit_service(row)
    status = status_for(row, score)
    return Qualification(
        quality_score=score,
        service_fit=fit,
        fit_reason=reason,
        qualify_status=status,
    )
