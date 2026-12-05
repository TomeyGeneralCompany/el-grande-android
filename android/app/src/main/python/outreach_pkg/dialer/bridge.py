"""Twilio Power Dialer / Live Bridge client.

Connects your business phone number to your cell or desk phone using Twilio's
REST API with inline TwiML — no public webhook server, ngrok tunnel, or port
forwarding is required on your laptop.
"""

from __future__ import annotations

from datetime import datetime
import os
import re
from xml.sax.saxutils import escape as xml_escape

import httpx

from config import DIALER
from storage import store

_TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"
_ACCOUNT_SID_RE = re.compile(r"^AC[0-9a-fA-F]{32}$")
_CALL_SID_RE = re.compile(r"^CA[0-9a-fA-F]{32}$")
_E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
_BLOCKED_SHORT_CODES = frozenset({
    "911", "988", "999", "112", "000", "211", "311", "411", "511", "611", "711", "811",
})
VALID_MODES = frozenset({"prospect_first", "agent_first"})


class DialerError(ValueError):
    """Actionable error raised when a dialer gate or provider call fails."""


def validate_account_sid(sid: str) -> str:
    clean = str(sid or "").strip()
    if not _ACCOUNT_SID_RE.fullmatch(clean):
        raise DialerError(
            "Invalid Twilio Account SID (expected AC followed by 32 hex characters)."
        )
    return clean


def validate_call_sid(call_sid: str) -> str:
    clean = str(call_sid or "").strip()
    if not _CALL_SID_RE.fullmatch(clean):
        raise DialerError("Invalid Twilio Call SID.")
    return clean


def normalize_e164(raw: str | None, default_country: str = "1") -> str:
    """Normalize a phone string to E.164 (+1XXXXXXXXXX) or raise DialerError."""
    text = str(raw or "").strip()
    if not text:
        raise DialerError("Phone number is blank.")
    # Strip extension suffixes like "ext 204" or "x12" before parsing.
    text = re.split(r"(?:\bext\.?|\bx)\s*\d+", text, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    digits = re.sub(r"\D", "", text)
    if digits in _BLOCKED_SHORT_CODES or (
        len(digits) == 4 and digits.startswith("1") and digits[1:] in _BLOCKED_SHORT_CODES
    ):
        raise DialerError("Emergency and service short codes cannot be dialed.")
    if text.startswith("+"):
        candidate = "+" + digits
    elif len(digits) == 10:
        candidate = f"+{default_country}{digits}"
    elif len(digits) == 11 and digits.startswith(default_country):
        candidate = "+" + digits
    elif 11 <= len(digits) <= 15:
        candidate = "+" + digits
    else:
        raise DialerError(
            f"Phone number '{raw}' must be a valid 10-digit US number or E.164 (+...)."
        )
    if not _E164_RE.fullmatch(candidate):
        raise DialerError(f"Phone number '{raw}' is not a valid dialable number.")
    # Guard against US 911/555-style malformed 10-digit area codes starting with 0 or 1.
    if candidate.startswith("+1") and len(candidate) == 12:
        area = candidate[2:5]
        if area[0] in ("0", "1") or area in _BLOCKED_SHORT_CODES:
            raise DialerError(f"Phone number '{raw}' has an invalid US area code.")
    return candidate


def _env_int_from(env, name: str, default: int, minimum: int, maximum: int) -> int:
    raw = str(env.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def dialer_config(env: dict | None = None) -> dict:
    """Return active dialer configuration from environment (falling back to config.DIALER)."""
    src = os.environ if env is None else env
    mode = str(src.get("OUTREACH_DIALER_MODE") or DIALER["mode"]).strip()
    if mode not in VALID_MODES:
        mode = "prospect_first"
    return {
        "provider": "twilio",
        "twilio_account_sid": str(
            src.get("TWILIO_ACCOUNT_SID") or DIALER["twilio_account_sid"]
        ).strip(),
        "twilio_auth_token": str(
            src.get("TWILIO_AUTH_TOKEN") or DIALER["twilio_auth_token"]
        ).strip(),
        "from_number": str(
            src.get("TWILIO_FROM_NUMBER") or DIALER["from_number"]
        ).strip(),
        "agent_phone": str(
            src.get("OUTREACH_DIALER_AGENT_PHONE")
            or src.get("OUTREACH_PHONE")
            or DIALER["agent_phone"]
        ).strip(),
        "mode": mode,
        "daily_call_cap": _env_int_from(
            src, "OUTREACH_DIALER_DAILY_CAP", DIALER["daily_call_cap"], 1, 500
        ),
        "whisper": str(
            src.get("OUTREACH_DIALER_WHISPER", "1" if DIALER["whisper"] else "0")
        ).strip() != "0",
        "call_window_start_hour": _env_int_from(
            src, "OUTREACH_DIALER_START_HOUR", DIALER["call_window_start_hour"], 0, 23
        ),
        "call_window_end_hour": _env_int_from(
            src, "OUTREACH_DIALER_END_HOUR", DIALER["call_window_end_hour"], 1, 24
        ),
        "dial_timeout_s": _env_int_from(
            src, "OUTREACH_DIALER_TIMEOUT_S", DIALER["dial_timeout_s"], 10, 60
        ),
    }


def is_configured(cfg: dict | None = None) -> tuple[bool, str]:
    """Check whether Twilio credentials and phone numbers are ready for live bridging."""
    conf = cfg or dialer_config()
    missing: list[str] = []
    if not conf.get("twilio_account_sid"):
        missing.append("Twilio Account SID")
    if not conf.get("twilio_auth_token"):
        missing.append("Twilio Auth Token")
    if not conf.get("from_number"):
        missing.append("Twilio Business Phone Number")
    if not conf.get("agent_phone"):
        missing.append("Your Phone Number (live bridge destination)")
    if missing:
        return False, "Add in Settings: " + ", ".join(missing) + "."
    try:
        validate_account_sid(conf["twilio_account_sid"])
        from_e164 = normalize_e164(conf["from_number"])
        agent_e164 = normalize_e164(conf["agent_phone"])
    except DialerError as err:
        return False, str(err)
    return True, f"Twilio live bridge ready ({from_e164} -> {agent_e164})."


def check_calling_hours(now: datetime | None = None,
                        cfg: dict | None = None) -> tuple[bool, str]:
    """Guard against calling outside TCPA-friendly local daytime hours."""
    conf = cfg or dialer_config()
    current = now or datetime.now()
    start_h = int(conf.get("call_window_start_hour", 8))
    end_h = int(conf.get("call_window_end_hour", 20))
    if start_h <= current.hour < end_h:
        return True, f"Within local calling hours ({start_h:02d}:00–{end_h:02d}:00)."
    return False, (
        f"Outside local calling hours ({start_h:02d}:00–{end_h:02d}:00; "
        f"currently {current.strftime('%H:%M')}). Check the hours override only if "
        "calling another time zone."
    )


def _xml_text(value: str, limit: int = 120) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", str(value or "")).strip()[:limit]
    return xml_escape(cleaned, {'"': "&quot;", "'": "&apos;"})


def build_bridge_twiml(*, mode: str, prospect_phone: str, agent_phone: str,
                       from_number: str, business_name: str = "",
                       whisper: bool = True, timeout_s: int = 25) -> str:
    """Build inline TwiML for a live two-leg phone bridge.

    - prospect_first: Twilio dials the prospect first; when they pick up,
      TwiML immediately dials your phone (`agent_phone`) and bridges live.
    - agent_first: Twilio rings your phone first; when you answer, TwiML
      optionally announces the business name and dials `prospect_phone`.
    """
    if mode not in VALID_MODES:
        raise DialerError(f"Unsupported dialer mode: {mode}")
    prospect_e164 = normalize_e164(prospect_phone)
    agent_e164 = normalize_e164(agent_phone)
    from_e164 = normalize_e164(from_number)
    timeout = max(10, min(60, int(timeout_s)))

    if mode == "prospect_first":
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            f'<Dial callerId="{_xml_text(from_e164, 32)}" timeout="{timeout}">'
            f"<Number>{_xml_text(agent_e164, 32)}</Number>"
            "</Dial>"
            "</Response>"
        )

    whisper_xml = ""
    if whisper:
        label = _xml_text(business_name or "your next prospect", 80)
        whisper_xml = f'<Say voice="alice">Connecting you to {label}.</Say>'
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f"{whisper_xml}"
        f'<Dial callerId="{_xml_text(from_e164, 32)}" timeout="{timeout}">'
        f"<Number>{_xml_text(prospect_e164, 32)}</Number>"
        "</Dial>"
        "</Response>"
    )


def build_test_call_twiml(business_name: str = "") -> str:
    biz = _xml_text(business_name or "El Grande", 80)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Say voice="alice">Hello from {biz}. Your power dialer live phone bridge '
        "is connected and ready to place calls.</Say>"
        "</Response>"
    )


def _twilio_error_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            msg = str(body.get("message") or "").strip()
            code = body.get("code")
            if msg:
                return f"Twilio error ({code}): {msg}" if code else f"Twilio error: {msg}"
    except ValueError:
        pass
    return f"Twilio request failed with HTTP {resp.status_code}."


def _twilio_request(method: str, path: str, *, cfg: dict,
                    data: dict | None = None,
                    http_client: httpx.Client | None = None) -> dict:
    sid = validate_account_sid(cfg.get("twilio_account_sid", ""))
    token = str(cfg.get("twilio_auth_token") or "").strip()
    if not token:
        raise DialerError("Twilio Auth Token is missing.")
    url = f"{_TWILIO_API_BASE}/Accounts/{sid}/{path.lstrip('/')}"
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=15.0)
    try:
        resp = client.request(
            method,
            url,
            data=data,
            auth=(sid, token),
            headers={"Accept": "application/json"},
        )
    except httpx.HTTPError as exc:
        raise DialerError(f"Could not reach Twilio API ({type(exc).__name__}).") from exc
    finally:
        if owns_client:
            client.close()

    if resp.status_code >= 400:
        raise DialerError(_twilio_error_message(resp))
    try:
        payload = resp.json()
    except ValueError as exc:
        raise DialerError("Twilio returned an unreadable response.") from exc
    if not isinstance(payload, dict):
        raise DialerError("Twilio returned an unexpected response payload.")
    return payload


def place_bridge_call(conn, *, place_key: str, mode_override: str | None = None,
                      ignore_hours: bool = False, cfg: dict | None = None,
                      http_client: httpx.Client | None = None,
                      now: datetime | None = None) -> dict:
    """Validate safety gates, dial via Twilio live bridge, and log the call."""
    conf = cfg or dialer_config()
    ready, reason = is_configured(conf)
    if not ready:
        raise DialerError(reason)

    current = now or datetime.now()
    now_iso = current.isoformat(timespec="seconds")
    today = current.strftime("%Y-%m-%d")

    if not ignore_hours:
        in_hours, hours_msg = check_calling_hours(current, conf)
        if not in_hours:
            raise DialerError(hours_msg)

    daily_cap = int(conf["daily_call_cap"])
    used_today = store.calls_today(conn, today)
    if used_today >= daily_cap:
        raise DialerError(
            f"Daily call cap reached ({used_today}/{daily_cap}). "
            "Raise OUTREACH_DIALER_DAILY_CAP in Settings if you need more calls today."
        )

    lead = store.get_lead_for_dialer(conn, place_key)
    if not lead:
        raise DialerError("Prospect not found.")
    if lead.get("do_not_call") or lead.get("call_suppressed"):
        raise DialerError(
            f"{lead.get('name') or 'This prospect'} is on the Do Not Call list."
        )

    raw_phone = lead.get("dial_phone") or ""
    prospect_e164 = normalize_e164(raw_phone)
    if store.is_call_suppressed(conn, prospect_e164):
        raise DialerError("That phone number is suppressed (Do Not Call / wrong number).")

    from_e164 = normalize_e164(conf["from_number"])
    agent_e164 = normalize_e164(conf["agent_phone"])
    mode = str(mode_override or conf["mode"]).strip()
    if mode not in VALID_MODES:
        raise DialerError("Choose either 'prospect_first' or 'agent_first' bridge mode.")

    twiml = build_bridge_twiml(
        mode=mode,
        prospect_phone=prospect_e164,
        agent_phone=agent_e164,
        from_number=from_e164,
        business_name=str(lead.get("name") or ""),
        whisper=bool(conf.get("whisper", True)),
        timeout_s=int(conf.get("dial_timeout_s", 25)),
    )

    first_leg_to = prospect_e164 if mode == "prospect_first" else agent_e164
    form_data = {
        "To": first_leg_to,
        "From": from_e164,
        "Twiml": twiml,
        "Timeout": str(int(conf.get("dial_timeout_s", 25))),
    }

    try:
        payload = _twilio_request(
            "POST", "Calls.json", cfg=conf, data=form_data, http_client=http_client
        )
    except DialerError as err:
        store.record_call_start(
            conn,
            place_key=place_key,
            business_name=str(lead.get("name") or ""),
            to_number=prospect_e164,
            from_number=from_e164,
            agent_number=agent_e164,
            mode=mode,
            call_sid="",
            status="failed",
            started_at=now_iso,
            error=str(err),
        )
        raise

    call_sid = str(payload.get("sid") or "").strip()
    status = str(payload.get("status") or "queued").strip().lower()
    call_id = store.record_call_start(
        conn,
        place_key=place_key,
        business_name=str(lead.get("name") or ""),
        to_number=prospect_e164,
        from_number=from_e164,
        agent_number=agent_e164,
        mode=mode,
        call_sid=call_sid,
        status=status,
        started_at=now_iso,
    )
    return {
        "ok": True,
        "call_id": call_id,
        "call_sid": call_sid,
        "status": status,
        "mode": mode,
        "place_key": place_key,
        "business_name": str(lead.get("name") or ""),
        "to_number": prospect_e164,
        "from_number": from_e164,
        "agent_number": agent_e164,
        "calls_today": used_today + 1,
        "daily_cap": daily_cap,
    }


def place_test_call(*, cfg: dict | None = None, business_name: str = "",
                    http_client: httpx.Client | None = None) -> dict:
    """Place a safe test call strictly to the operator's own configured agent phone.

    Never accepts a destination number from request data.
    """
    conf = cfg or dialer_config()
    ready, reason = is_configured(conf)
    if not ready:
        raise DialerError(reason)
    from_e164 = normalize_e164(conf["from_number"])
    agent_e164 = normalize_e164(conf["agent_phone"])
    twiml = build_test_call_twiml(
        business_name or os.environ.get("OUTREACH_BUSINESS_NAME", "El Grande")
    )
    payload = _twilio_request(
        "POST",
        "Calls.json",
        cfg=conf,
        data={"To": agent_e164, "From": from_e164, "Twiml": twiml, "Timeout": "25"},
        http_client=http_client,
    )
    return {
        "ok": True,
        "call_sid": str(payload.get("sid") or ""),
        "status": str(payload.get("status") or "queued").lower(),
        "to_number": agent_e164,
        "from_number": from_e164,
        "message": f"Calling your phone ({agent_e164}) from {from_e164}.",
    }


def fetch_call_status(call_sid: str, *, conn=None, cfg: dict | None = None,
                      http_client: httpx.Client | None = None) -> dict:
    """Poll Twilio for live call progress and persist terminal states."""
    conf = cfg or dialer_config()
    clean_sid = validate_call_sid(call_sid)
    payload = _twilio_request(
        "GET", f"Calls/{clean_sid}.json", cfg=conf, http_client=http_client
    )
    status = str(payload.get("status") or "unknown").strip().lower()
    raw_dur = payload.get("duration")
    duration_s = int(raw_dur) if raw_dur is not None and str(raw_dur).isdigit() else 0
    is_terminal = status in store.TERMINAL_CALL_STATUSES
    ended_at = datetime.now().isoformat(timespec="seconds") if is_terminal else None
    if conn is not None:
        store.update_call_status(
            conn, clean_sid, status=status, duration_s=duration_s, ended_at=ended_at
        )
    return {
        "ok": True,
        "call_sid": clean_sid,
        "status": status,
        "duration_s": duration_s,
        "terminal": is_terminal,
    }


def hangup_call(call_sid: str, *, conn=None, cfg: dict | None = None,
                http_client: httpx.Client | None = None) -> dict:
    """Terminate an active or ringing Twilio call."""
    conf = cfg or dialer_config()
    clean_sid = validate_call_sid(call_sid)
    payload = _twilio_request(
        "POST",
        f"Calls/{clean_sid}.json",
        cfg=conf,
        data={"Status": "completed"},
        http_client=http_client,
    )
    status = str(payload.get("status") or "completed").strip().lower()
    if conn is not None:
        store.update_call_status(
            conn,
            clean_sid,
            status=status,
            ended_at=datetime.now().isoformat(timespec="seconds"),
        )
    return {"ok": True, "call_sid": clean_sid, "status": status}
