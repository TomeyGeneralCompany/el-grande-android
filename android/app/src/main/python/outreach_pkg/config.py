"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import os
from pathlib import Path
import re

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
OUTLEAD_HOME = Path(os.environ.get("OUTLEAD_HOME", str(BASE_DIR)))

# Load local desk.env first (if present) and project .env without overriding
# explicit process environment variables.
_DESK_ENV = Path.home() / ".config" / "el-grande" / "desk.env"
if _DESK_ENV.is_file():
    load_dotenv(_DESK_ENV, override=False)
load_dotenv(OUTLEAD_HOME / ".env", override=False)

LOGS_DIR = OUTLEAD_HOME / "logs"
PROFILE_DIR = OUTLEAD_HOME / "profile"
DB_PATH = OUTLEAD_HOME / "leads.db"
EXPORTS_DIR = OUTLEAD_HOME / "exports"

MAPS_URL = "https://www.google.com/maps"


def _env_int(name: str, default: int, *, minimum: int = 1, maximum: int = 500) -> int:
    raw = str(os.environ.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


BROWSER = {
    "headless": os.environ.get("OUTREACH_HEADLESS", "1").strip() != "0",
    "viewport": (1366, 860),
    "timeout_ms": 25000,
    "locale": "en-US",
}

DELAYS = {
    "search": (1.5, 3.0),
    "scroll": (1.0, 2.2),
    "listing": (1.2, 2.5),
    "between_queries": (3.0, 6.0),
}
DELAYS_S = DELAYS

RATE = {
    "daily_max_extractions": 250,
    "cooldown_minutes": 10,
}

ENRICH = {
    "timeout_s": 12.0,
    "max_bytes": 1_500_000,
    "max_subpages": 3,
    "contact_hints": ("contact", "about", "team", "connect", "quote"),
    "user_agent": "ElGrandeLocalOutreach/1.0 (+https://tomeygeneral.local)",
}

QUALIFY = {
    "points": {
        "email_valid": 30,
        "email_risky": 15,
        "has_phone": 15,
        "has_website": 15,
        "has_social": 5,
        "rating_4": 10,
        "rating_45": 5,
        "reviews_20": 10,
        "reviews_100": 5,
        "open_now": 5,
    },
    "rating_good": 4.0,
    "rating_great": 4.5,
    "reviews_established": 20,
    "reviews_popular": 100,
    "min_qualified_score": 30,
}

SMTP = {
    "host": os.environ.get("SMTP_HOST", "smtp.gmail.com"),
    "port": _env_int("SMTP_PORT", 587, minimum=1, maximum=65535),
    "imap_host": os.environ.get("IMAP_HOST", "imap.gmail.com"),
    "imap_port": _env_int("IMAP_PORT", 993, minimum=1, maximum=65535),
    "email": os.environ.get("SMTP_EMAIL", ""),
    "password": os.environ.get("SMTP_APP_PASSWORD", ""),
    "timeout_s": 20.0,
}
IMAP = {"host": SMTP["imap_host"], "port": SMTP["imap_port"]}

OUTREACH_IDENTITY = {
    "from_name": os.environ.get("OUTREACH_FROM_NAME", "Matthew DeVall"),
    "title": os.environ.get("OUTREACH_TITLE", "Operator"),
    "business_name": os.environ.get("OUTREACH_BUSINESS_NAME", "All By DeVoll"),
    "tagline": os.environ.get("OUTREACH_TAGLINE", "").strip(),
    "location": os.environ.get("OUTREACH_LOCATION", "").strip(),
    "phone": os.environ.get("OUTREACH_PHONE", ""),
    "email": os.environ.get("OUTREACH_CONTACT_EMAIL") or os.environ.get("SMTP_EMAIL", ""),
    "website": (
        os.environ.get("OUTREACH_WEBSITE", "example.com")
        .strip().removeprefix("https://").removeprefix("http://").strip("/")
    ),
    "calendly_url": os.environ.get("OUTREACH_BOOKING_URL", ""),
    "reply_note": os.environ.get(
        "OUTREACH_REPLY_NOTE",
        "Not a fit? Just reply UNSUBSCRIBE and we will remove your address permanently.",
    ),
}

IDENTITY_IS_PLACEHOLDER = (
    OUTREACH_IDENTITY["from_name"] == "Your Name"
    or OUTREACH_IDENTITY["business_name"] == "Your Company"
)

_DEFAULT_OUTREACH_SERVICES = {
    "cleanouts": "low-cost cleanouts and removal of old stock and fixtures",
    "routine_trash": "scheduled business trash pickup",
    "scrap_metal": "scrap metal collection for welders and contractors",
    "construction_debris": "construction debris and trash removal",
    "vehicle_maintenance": "business vehicle service and maintenance",
    "snow_removal": "commercial snow plowing and winter lot clearing",
}

_DEFAULT_SERVICE_KEYWORDS = {
    "cleanouts": ["cleanout", "old", "stock", "fixture", "jewelry", "display"],
    "routine_trash": ["routine", "trash", "pickup", "waste"],
    "scrap_metal": ["scrap", "metal", "welding", "welder", "fabrication"],
    "construction_debris": ["construction", "debris", "job-site", "contractor"],
    "vehicle_maintenance": ["vehicle", "servicing", "maintenance", "fleet"],
    "snow_removal": ["snow", "plowing", "plow", "winter", "lot clearing"],
}

_SERVICE_STOPWORDS = frozenset({
    "and", "for", "the", "with", "from", "into", "your", "their", "local",
    "business", "commercial", "service", "services", "options", "support",
})


def parse_outreach_services(raw: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Parse semicolon- or newline-separated services into (catalog, keywords)."""
    services: dict[str, str] = {}
    keywords: dict[str, list[str]] = {}
    entries = [part.strip() for part in re.split(r"[;\n]+", str(raw or "")) if part.strip()]
    for index, entry in enumerate(entries, start=1):
        if ":" in entry:
            raw_id, desc = entry.split(":", 1)
            slug = re.sub(r"[^a-z0-9]+", "_", raw_id.strip().lower()).strip("_")
            description = desc.strip()
        else:
            description = entry
            slug = re.sub(r"[^a-z0-9]+", "_", description.lower()).strip("_")[:32].strip("_")
        if not description:
            continue
        if not slug:
            slug = f"service_{index}"
        base_slug = slug
        suffix = 2
        while slug in services:
            slug = f"{base_slug}_{suffix}"
            suffix += 1
        services[slug] = description
        tokens = [
            tok for tok in re.findall(r"[a-z]{4,}", f"{slug.replace('_', ' ')} {description}".lower())
            if tok not in _SERVICE_STOPWORDS
        ]
        if not tokens:
            tokens = re.findall(r"[a-z0-9]{2,}", description.lower()) or [slug]
        keywords[slug] = list(dict.fromkeys(tokens))
    return services, keywords


_CUSTOM_SERVICES, _CUSTOM_SERVICE_KEYWORDS = parse_outreach_services(
    os.environ.get("OUTREACH_SERVICES", "")
)

OUTREACH_OFFER = {
    "what_you_sell": os.environ.get(
        "OUTREACH_WHAT_YOU_SELL",
        "All By DeVoll is a mobile mechanic service based in Manistee County. "
        "We also provide cleanouts and removal of old stock and fixtures, "
        "scheduled business trash pickup, scrap metal collection, construction "
        "debris removal, business vehicle service and maintenance, and "
        "commercial snow plowing and winter lot clearing.",
    ),
    "services": _CUSTOM_SERVICES or _DEFAULT_OUTREACH_SERVICES,
    "service_keywords": _CUSTOM_SERVICE_KEYWORDS or _DEFAULT_SERVICE_KEYWORDS,
    "angle": os.environ.get(
        "OUTREACH_ANGLE",
        "offer a practical, lower-cost option for routine removal and maintenance; "
        "never invent a price or savings amount.",
    ),
}

OUTREACH_TEMPLATE = {
    "greeting": os.environ.get("OUTREACH_TEMPLATE_GREETING", "").strip(),
    "business_intro": os.environ.get("OUTREACH_TEMPLATE_INTRO", "").strip(),
    "research_intro": os.environ.get("OUTREACH_TEMPLATE_RESEARCH_INTRO", "").strip(),
    "invitation": os.environ.get("OUTREACH_TEMPLATE_INVITATION", "").strip(),
    "closing": os.environ.get("OUTREACH_TEMPLATE_CLOSING", "").strip(),
    "subjects": [
        item.strip()
        for item in os.environ.get("OUTREACH_TEMPLATE_SUBJECTS", "").split("|")
        if item.strip()
    ],
    "qwen_prefix": os.environ.get("OUTREACH_TEMPLATE_QWEN_PREFIX", "").strip(),
    "model_instructions": os.environ.get("OUTREACH_MODEL_INSTRUCTIONS", "").strip(),
}

MAILBOX_VERIFY = {
    "enabled": True,
    "mode": "power",
    "timeout_s": 30.0,
    "catch_all_ok": False,
}

LLM = {
    "enabled": True,
    "model": os.environ.get("EL_GRANDE_QWEN_MODEL", "qwen3:4b"),
    "timeout_s": 7200.0,
    "max_site_chars": 3500,
    "min_site_chars": 200,
    "budget_usd": 0.0,
}

TEST_SEND_ADDRESS = (
    os.environ.get("TEST_SEND_ADDRESS") or os.environ.get("SMTP_EMAIL", "")
)

SEQUENCE = {
    "step_delay_days": [0, 3, 7],
    "daily_send_cap": _env_int("OUTREACH_DAILY_SEND_CAP", 20, minimum=1, maximum=500),
    "autodraft_batch": _env_int("OUTREACH_AUTODRAFT_BATCH", 3, minimum=1, maximum=50),
    "draft_retry_cooldown_hours": _env_int("OUTREACH_DRAFT_RETRY_HOURS", 6, minimum=1, maximum=168),
    "between_sends_s": (8.0, 20.0),
    "reply_check_window_days": 30,
    "dry_run": False,
}

DISCOVERY = {
    "enabled": os.environ.get("OUTREACH_DISCOVERY_ENABLED", "1").strip() != "0",
    "interval_hours": _env_int("OUTREACH_DISCOVERY_INTERVAL_HOURS", 24, minimum=1, maximum=168),
    "empty_cooldown_hours": _env_int("OUTREACH_DISCOVERY_EMPTY_COOLDOWN_HOURS", 2, minimum=1, maximum=48),
    "chamber_enabled": os.environ.get("OUTREACH_CHAMBER_ENABLED", "1").strip() != "0",
    "chamber_batch_limit": _env_int("OUTREACH_CHAMBER_BATCH_LIMIT", 100, minimum=10, maximum=500),
    "google_queries_per_cycle": _env_int("OUTREACH_GOOGLE_QUERIES_PER_CYCLE", 2, minimum=1, maximum=10),
    "google_limit_per_query": _env_int("OUTREACH_GOOGLE_LIMIT_PER_QUERY", 30, minimum=5, maximum=100),
    "custom_queries": [
        part.strip()
        for part in re.split(r"[;\n]+", os.environ.get("OUTREACH_DISCOVERY_QUERIES", ""))
        if part.strip()
    ],
}

DIALER = {
    "provider": "twilio",
    "twilio_account_sid": os.environ.get("TWILIO_ACCOUNT_SID", "").strip(),
    "twilio_auth_token": os.environ.get("TWILIO_AUTH_TOKEN", "").strip(),
    "from_number": os.environ.get("TWILIO_FROM_NUMBER", "").strip(),
    "agent_phone": (
        os.environ.get("OUTREACH_DIALER_AGENT_PHONE", "").strip()
        or os.environ.get("OUTREACH_PHONE", "").strip()
    ),
    "mode": (
        os.environ.get("OUTREACH_DIALER_MODE", "prospect_first").strip()
        if os.environ.get("OUTREACH_DIALER_MODE", "prospect_first").strip()
        in ("prospect_first", "agent_first")
        else "prospect_first"
    ),
    "daily_call_cap": _env_int("OUTREACH_DIALER_DAILY_CAP", 40, minimum=1, maximum=500),
    "whisper": os.environ.get("OUTREACH_DIALER_WHISPER", "1").strip() != "0",
    "call_window_start_hour": _env_int("OUTREACH_DIALER_START_HOUR", 8, minimum=0, maximum=23),
    "call_window_end_hour": _env_int("OUTREACH_DIALER_END_HOUR", 20, minimum=1, maximum=24),
    "dial_timeout_s": _env_int("OUTREACH_DIALER_TIMEOUT_S", 25, minimum=10, maximum=60),
}


def reload_runtime_settings() -> None:
    """Reload desk.env into live config dicts (used on Android where Desk and Outreach share a process)."""
    env_file = Path(os.environ.get("OUTLEAD_ENV_FILE") or (Path.home() / ".config" / "el-grande" / "desk.env"))
    if env_file.exists():
        load_dotenv(env_file, override=True)
    SMTP["host"] = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    SMTP["port"] = _env_int("SMTP_PORT", 587, minimum=1, maximum=65535)
    SMTP["imap_host"] = os.environ.get("IMAP_HOST", "imap.gmail.com")
    SMTP["imap_port"] = _env_int("IMAP_PORT", 993, minimum=1, maximum=65535)
    SMTP["email"] = os.environ.get("SMTP_EMAIL", "")
    SMTP["password"] = os.environ.get("SMTP_APP_PASSWORD", "")
    IMAP["host"] = SMTP["imap_host"]
    IMAP["port"] = SMTP["imap_port"]
    OUTREACH_IDENTITY["from_name"] = os.environ.get("OUTREACH_FROM_NAME", "Matthew DeVall")
    OUTREACH_IDENTITY["title"] = os.environ.get("OUTREACH_TITLE", "Operator")
    OUTREACH_IDENTITY["business_name"] = os.environ.get("OUTREACH_BUSINESS_NAME", "All By DeVoll")
    OUTREACH_IDENTITY["tagline"] = os.environ.get("OUTREACH_TAGLINE", "").strip()
    OUTREACH_IDENTITY["location"] = os.environ.get("OUTREACH_LOCATION", "").strip()
    OUTREACH_IDENTITY["phone"] = os.environ.get("OUTREACH_PHONE", "")
    OUTREACH_IDENTITY["email"] = os.environ.get("OUTREACH_CONTACT_EMAIL") or os.environ.get("SMTP_EMAIL", "")
    OUTREACH_IDENTITY["website"] = (
        os.environ.get("OUTREACH_WEBSITE", "example.com")
        .strip().removeprefix("https://").removeprefix("http://").strip("/")
    )
    OUTREACH_IDENTITY["calendly_url"] = os.environ.get("OUTREACH_BOOKING_URL", "")
    OUTREACH_IDENTITY["reply_note"] = os.environ.get(
        "OUTREACH_REPLY_NOTE",
        "Not a fit? Just reply UNSUBSCRIBE and we will remove your address permanently.",
    )
    custom_services, custom_keywords = parse_outreach_services(os.environ.get("OUTREACH_SERVICES", ""))
    OUTREACH_OFFER["what_you_sell"] = os.environ.get("OUTREACH_WHAT_YOU_SELL", "").strip() or OUTREACH_OFFER["what_you_sell"]
    OUTREACH_OFFER["services"] = custom_services or _DEFAULT_OUTREACH_SERVICES
    OUTREACH_OFFER["service_keywords"] = custom_keywords or _DEFAULT_SERVICE_KEYWORDS
    OUTREACH_OFFER["angle"] = os.environ.get("OUTREACH_ANGLE", "").strip() or OUTREACH_OFFER["angle"]
    OUTREACH_TEMPLATE["greeting"] = os.environ.get("OUTREACH_TEMPLATE_GREETING", "").strip()
    OUTREACH_TEMPLATE["business_intro"] = os.environ.get("OUTREACH_TEMPLATE_INTRO", "").strip()
    OUTREACH_TEMPLATE["research_intro"] = os.environ.get("OUTREACH_TEMPLATE_RESEARCH_INTRO", "").strip()
    OUTREACH_TEMPLATE["invitation"] = os.environ.get("OUTREACH_TEMPLATE_INVITATION", "").strip()
    OUTREACH_TEMPLATE["closing"] = os.environ.get("OUTREACH_TEMPLATE_CLOSING", "").strip()
    OUTREACH_TEMPLATE["qwen_prefix"] = os.environ.get("OUTREACH_TEMPLATE_QWEN_PREFIX", "").strip()
    OUTREACH_TEMPLATE["subjects"] = [
        part.strip() for part in os.environ.get("OUTREACH_TEMPLATE_SUBJECTS", "").split("|") if part.strip()
    ]
    OUTREACH_TEMPLATE["model_instructions"] = os.environ.get("OUTREACH_MODEL_INSTRUCTIONS", "").strip()
    SEQUENCE["daily_send_cap"] = _env_int("OUTREACH_DAILY_SEND_CAP", 20, minimum=1, maximum=500)
    SEQUENCE["autodraft_batch"] = _env_int("OUTREACH_AUTODRAFT_BATCH", 3, minimum=1, maximum=50)
    DISCOVERY["enabled"] = os.environ.get("OUTREACH_DISCOVERY_ENABLED", "1").strip() != "0"
    DISCOVERY["interval_hours"] = _env_int("OUTREACH_DISCOVERY_INTERVAL_HOURS", 24, minimum=1, maximum=168)
    DISCOVERY["custom_queries"] = [
        part.strip() for part in re.split(r"[;\n]+", os.environ.get("OUTREACH_DISCOVERY_QUERIES", "")) if part.strip()
    ]
