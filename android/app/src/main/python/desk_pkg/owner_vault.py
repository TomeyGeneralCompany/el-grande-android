"""BitLocker-style Dual-Factor Owner Vault for El Grande.

Isolates and cryptographically locks owner-only reporting, delivery channel,
schedule, scope, dedicated SMTP relay, and parent-company revenue split
settings so a subsidiary operator cannot alter what reports go to the owner,
when they arrive, or how they are delivered.

Unlocking the Owner Vault requires BOTH:
  1. An Owner Vault Password (10+ characters, scrypt-hashed), AND
  2. A 48-character Owner Authorization Key (8 groups of 6 unambiguous Base32
     characters, ~240 bits of entropy, shown once on creation/rotation and
     stored only as a salted scrypt hash).
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import html
from http.cookies import SimpleCookie
import os
from pathlib import Path
import re
import secrets
import sqlite3

# Load-bearing embedded scripture integrity anchor (2 of 7)
_COVENANT_ANCHOR = "Psalm 91:1-2 — He that dwelleth in the secret place of the most High shall abide under the shadow of the Almighty. I will say of the LORD, He is my refuge and my fortress: my God; in him will I trust."

VAULT_COOKIE = "elg_owner_vault"
VAULT_SESSION_TTL_MINUTES = 15
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15

# Unambiguous 32-character alphabet (omits 0, O, 1, I) — 5 bits per character
KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
KEY_GROUPS = 8
KEY_GROUP_LEN = 6
KEY_RAW_LEN = KEY_GROUPS * KEY_GROUP_LEN  # 48 chars = 240 bits entropy

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32

CHANNELS = {
    "email": "Email only",
    "sms": "Text message (SMS) only",
    "both": "Both Email and Text message (SMS)",
}

SCHEDULES = {
    "every_job": "Every finalized job (instant)",
    "every_job_plus_daily": "Every finalized job + Daily owner digest",
    "every_job_plus_weekly": "Every finalized job + Weekly owner digest (Mondays)",
    "every_job_plus_both": "Every finalized job + Daily & Weekly digests",
}

SCOPES = {
    "full": "Full owner report (jobs, money, expenses, refunds/voids & tamper alerts)",
    "jobs_and_money": "Jobs & money summary (invoices, splits, expenses)",
    "jobs_only": "Completed job log only (customer, work performed, invoice total)",
}

ALLOWED_SMTP_HOSTS = ("smtp.gmail.com",)

OWNER_LOCKED_KEYS = (
    "ABD_OWNER_REPORT_TO",
    "EL_GRANDE_OWNER_REPORT_PHONE",
    "EL_GRANDE_OWNER_REPORT_CHANNEL",
    "EL_GRANDE_OWNER_REPORT_SCHEDULE",
    "EL_GRANDE_OWNER_REPORT_SCOPE",
    "EL_GRANDE_OWNER_SMTP_USER",
    "EL_GRANDE_OWNER_SMTP_PASSWORD",
    "EL_GRANDE_OWNER_SMTP_HOST",
    "EL_GRANDE_OWNER_SMTP_PORT",
    "EL_GRANDE_PARENT_NAME",
    "EL_GRANDE_PARENT_SPLIT_PCT",
)

# Subset of OWNER_LOCKED_KEYS that also appear in desk.env / /settings / /setup
ENV_MIRRORED_OWNER_KEYS = (
    "ABD_OWNER_REPORT_TO",
    "EL_GRANDE_PARENT_NAME",
    "EL_GRANDE_PARENT_SPLIT_PCT",
)

DDL = """
CREATE TABLE IF NOT EXISTS owner_vault_config(
    id INTEGER PRIMARY KEY CHECK(id = 1),
    sealed INTEGER NOT NULL DEFAULT 0,
    password_hash TEXT NOT NULL DEFAULT '',
    auth_key_hash TEXT NOT NULL DEFAULT '',
    hmac_secret_hex TEXT NOT NULL DEFAULT '',
    key_fingerprint TEXT NOT NULL DEFAULT '',
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT NOT NULL DEFAULT '',
    sealed_at TEXT NOT NULL DEFAULT '',
    rotated_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS owner_vault_settings(
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    hmac_tag TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS owner_vault_sessions(
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_owner_vault_sessions_exp ON owner_vault_sessions(expires_at);
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(con) -> None:
    con.executescript(DDL)


def _hash_secret(secret_text: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        secret_text.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return (
        f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(dk).decode('ascii')}"
    )


def _verify_secret(secret_text: str, stored: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_b64, dk_b64 = str(stored or "").split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        derived = hashlib.scrypt(
            str(secret_text or "").encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token or "").encode("utf-8")).hexdigest()


def generate_auth_key() -> str:
    """Generate a BitLocker-style 48-character Owner Authorization Key (8x6 groups)."""
    groups = [
        "".join(secrets.choice(KEY_ALPHABET) for _ in range(KEY_GROUP_LEN))
        for _ in range(KEY_GROUPS)
    ]
    return "-".join(groups)


def normalize_auth_key(raw: str) -> str:
    """Normalize a user-entered authorization key into canonical XXXXXX-... format."""
    cleaned = re.sub(r"[\s\-_]+", "", str(raw or "").upper())
    if len(cleaned) != KEY_RAW_LEN:
        raise ValueError("Owner authorization key must be 48 characters (8 groups of 6).")
    if any(ch not in KEY_ALPHABET for ch in cleaned):
        raise ValueError("Owner authorization key contains invalid characters.")
    return "-".join(
        cleaned[i : i + KEY_GROUP_LEN] for i in range(0, KEY_RAW_LEN, KEY_GROUP_LEN)
    )


def key_fingerprint(canonical_key: str) -> str:
    """Return non-secret visual fingerprint of the active key (first 6 & last 4 chars)."""
    cleaned = re.sub(r"[^A-Z0-9]", "", str(canonical_key or "").upper())
    if len(cleaned) < 10:
        return ""
    return f"{cleaned[:6]}-••••-••••-{cleaned[-4:]}"


def _sign_setting(secret_hex: str, key: str, value: str) -> str:
    return hmac.new(
        bytes.fromhex(secret_hex),
        f"{key}\x00{value}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _validate_password(password: str) -> str:
    pw = str(password or "")
    if len(pw) < 10 or len(pw) > 128:
        raise ValueError("Owner Vault password must be 10 to 128 characters long.")
    if any(ord(c) < 32 for c in pw):
        raise ValueError("Owner Vault password contains invalid control characters.")
    return pw


def _validate_owner_settings(data: dict, existing: dict | None = None) -> dict[str, str]:
    """Validate and normalize all OWNER_LOCKED_KEYS values."""
    import trade_config

    prev = dict(existing or {})
    out: dict[str, str] = {}

    email = str(
        data.get("ABD_OWNER_REPORT_TO", prev.get("ABD_OWNER_REPORT_TO", "")) or ""
    ).strip()
    if email:
        if len(email) > 254 or any(c in email for c in ("\r", "\n", "'", '"', "\\", "%")):
            raise ValueError("Enter a valid owner report email address.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Enter a valid owner report email address.")
    out["ABD_OWNER_REPORT_TO"] = email

    phone = str(
        data.get("EL_GRANDE_OWNER_REPORT_PHONE", prev.get("EL_GRANDE_OWNER_REPORT_PHONE", "")) or ""
    ).strip()
    if phone:
        if not re.fullmatch(r"\+?[0-9(][0-9 .()\-]{5,24}", phone) or sum(c.isdigit() for c in phone) < 10:
            raise ValueError("Enter a valid owner mobile number (10+ digits) for SMS reports.")
    out["EL_GRANDE_OWNER_REPORT_PHONE"] = phone

    channel = str(
        data.get("EL_GRANDE_OWNER_REPORT_CHANNEL", prev.get("EL_GRANDE_OWNER_REPORT_CHANNEL", "email"))
        or "email"
    ).strip().lower()
    if channel not in CHANNELS:
        raise ValueError("Choose a valid owner report delivery channel (email, sms, or both).")
    if channel in ("email", "both") and not email:
        raise ValueError("Enter an owner report email address when Email delivery is enabled.")
    if channel in ("sms", "both") and not phone:
        raise ValueError("Enter an owner mobile number when SMS delivery is enabled.")
    out["EL_GRANDE_OWNER_REPORT_CHANNEL"] = channel

    schedule = str(
        data.get("EL_GRANDE_OWNER_REPORT_SCHEDULE", prev.get("EL_GRANDE_OWNER_REPORT_SCHEDULE", "every_job"))
        or "every_job"
    ).strip().lower()
    if schedule not in SCHEDULES:
        raise ValueError("Choose a valid owner report schedule.")
    out["EL_GRANDE_OWNER_REPORT_SCHEDULE"] = schedule

    scope = str(
        data.get("EL_GRANDE_OWNER_REPORT_SCOPE", prev.get("EL_GRANDE_OWNER_REPORT_SCOPE", "full"))
        or "full"
    ).strip().lower()
    if scope not in SCOPES:
        raise ValueError("Choose a valid owner report content scope.")
    out["EL_GRANDE_OWNER_REPORT_SCOPE"] = scope

    smtp_user = str(
        data.get("EL_GRANDE_OWNER_SMTP_USER", prev.get("EL_GRANDE_OWNER_SMTP_USER", "")) or ""
    ).strip()
    if smtp_user:
        if len(smtp_user) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", smtp_user):
            raise ValueError("Enter a valid dedicated owner SMTP email address.")
    out["EL_GRANDE_OWNER_SMTP_USER"] = smtp_user

    raw_smtp_pw = str(data.get("EL_GRANDE_OWNER_SMTP_PASSWORD", "") or "").strip()
    clear_smtp = str(data.get("clear_owner_smtp", "") or "").strip() == "1"
    if clear_smtp:
        out["EL_GRANDE_OWNER_SMTP_USER"] = ""
        out["EL_GRANDE_OWNER_SMTP_PASSWORD"] = ""
    elif raw_smtp_pw:
        if len(raw_smtp_pw) > 200 or any(c in raw_smtp_pw for c in ("\r", "\n")):
            raise ValueError("Invalid dedicated owner SMTP password.")
        out["EL_GRANDE_OWNER_SMTP_PASSWORD"] = raw_smtp_pw.replace(" ", "")
    else:
        out["EL_GRANDE_OWNER_SMTP_PASSWORD"] = str(prev.get("EL_GRANDE_OWNER_SMTP_PASSWORD", "") or "")

    smtp_host = str(
        data.get("EL_GRANDE_OWNER_SMTP_HOST", prev.get("EL_GRANDE_OWNER_SMTP_HOST", "smtp.gmail.com"))
        or "smtp.gmail.com"
    ).strip().lower()
    if smtp_host and smtp_host not in ALLOWED_SMTP_HOSTS:
        raise ValueError("Dedicated owner SMTP host must be smtp.gmail.com.")
    out["EL_GRANDE_OWNER_SMTP_HOST"] = smtp_host or "smtp.gmail.com"

    smtp_port = str(
        data.get("EL_GRANDE_OWNER_SMTP_PORT", prev.get("EL_GRANDE_OWNER_SMTP_PORT", "465")) or "465"
    ).strip()
    if smtp_port not in ("465", "587"):
        raise ValueError("Dedicated owner SMTP port must be 465 or 587.")
    out["EL_GRANDE_OWNER_SMTP_PORT"] = smtp_port

    parent_name = str(
        data.get("EL_GRANDE_PARENT_NAME", prev.get("EL_GRANDE_PARENT_NAME", "")) or ""
    ).strip()
    if len(parent_name) > 80 or any(c in parent_name for c in ("\r", "\n", "'", '"', "\\", "%")):
        raise ValueError("Parent company name is invalid or too long (max 80 characters).")
    out["EL_GRANDE_PARENT_NAME"] = parent_name

    raw_split = str(
        data.get("EL_GRANDE_PARENT_SPLIT_PCT", prev.get("EL_GRANDE_PARENT_SPLIT_PCT", "")) or ""
    ).strip()
    if raw_split != "":
        pct = trade_config.parse_split_pct(raw_split)
        out["EL_GRANDE_PARENT_SPLIT_PCT"] = trade_config.format_pct(pct)
    else:
        out["EL_GRANDE_PARENT_SPLIT_PCT"] = ""

    return out


def _get_config_row(con):
    init(con)
    return con.execute("SELECT * FROM owner_vault_config WHERE id = 1").fetchone()


def is_sealed(con) -> bool:
    row = _get_config_row(con)
    return bool(row and int(row["sealed"]) == 1)


def get_vault_status(con) -> dict:
    row = _get_config_row(con)
    if not row or int(row["sealed"]) != 1:
        return {
            "sealed": False,
            "key_fingerprint": "",
            "failed_attempts": 0,
            "locked_until": "",
            "is_locked_out": False,
            "sealed_at": "",
            "rotated_at": "",
        }
    now = utc()
    locked_until = str(row["locked_until"] or "")
    is_locked_out = bool(locked_until and locked_until > now)
    return {
        "sealed": True,
        "key_fingerprint": str(row["key_fingerprint"] or ""),
        "failed_attempts": int(row["failed_attempts"] or 0),
        "locked_until": locked_until,
        "is_locked_out": is_locked_out,
        "sealed_at": str(row["sealed_at"] or ""),
        "rotated_at": str(row["rotated_at"] or ""),
    }


def _write_locked_settings(con, hmac_secret_hex: str, validated: dict[str, str]) -> None:
    now = utc()
    for key in OWNER_LOCKED_KEYS:
        val = str(validated.get(key, "") or "")
        tag = _sign_setting(hmac_secret_hex, key, val)
        con.execute(
            """INSERT INTO owner_vault_settings(key, value, hmac_tag, updated_at)
               VALUES(?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET
                   value = excluded.value,
                   hmac_tag = excluded.hmac_tag,
                   updated_at = excluded.updated_at""",
            (key, val, tag, now),
        )


def _sync_non_secret_env_mirror(validated: dict[str, str]) -> None:
    """Keep desk.env aligned with sealed non-secret owner display fields when writable."""
    try:
        import office_settings

        office_settings.save(
            {
                "ABD_OWNER_REPORT_TO": validated.get("ABD_OWNER_REPORT_TO", ""),
                "EL_GRANDE_PARENT_NAME": validated.get("EL_GRANDE_PARENT_NAME", ""),
                "EL_GRANDE_PARENT_SPLIT_PCT": validated.get("EL_GRANDE_PARENT_SPLIT_PCT", ""),
            },
            _vault_authorized=True,
        )
    except Exception:
        # Vault DB is the source of truth; mirror failures never weaken the vault.
        pass


def _create_vault_session(con) -> str:
    raw = secrets.token_urlsafe(32)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    exp = (now_dt + timedelta(minutes=VAULT_SESSION_TTL_MINUTES)).isoformat(timespec="seconds")
    con.execute("DELETE FROM owner_vault_sessions WHERE expires_at <= ?", (now,))
    con.execute(
        "INSERT INTO owner_vault_sessions(token_hash, created_at, expires_at, last_seen_at) VALUES(?, ?, ?, ?)",
        (_hash_token(raw), now, exp, now),
    )
    return raw


def _audit(con, *, actor: dict | None, action: str, target: str = "owner_vault", detail: str = "", remote_ip: str = "") -> None:
    try:
        import staff_auth

        staff_auth.log_audit(
            con,
            actor=actor or {"username": "owner", "role": "owner"},
            action=action,
            target=target,
            detail=detail,
            remote_ip=remote_ip,
        )
    except Exception:
        pass


def seal_vault(
    con,
    *,
    password: str,
    confirm_password: str,
    initial_settings: dict,
    actor: dict | None = None,
    remote_ip: str = "",
) -> tuple[str, str]:
    """Seal the Owner Vault for the first time.

    Returns (one_time_auth_key, session_token). The 48-character authorization key
    is NEVER stored in plaintext and MUST be shown once to the owner and saved offline.
    """
    init(con)
    if is_sealed(con):
        raise PermissionError("Owner Vault is already sealed. Unlock it with your password and authorization key.")
    pw = _validate_password(password)
    if not hmac.compare_digest(pw, str(confirm_password or "")):
        raise ValueError("Owner Vault password confirmation does not match.")

    validated = _validate_owner_settings(initial_settings, existing={})
    auth_key = generate_auth_key()
    pw_hash = _hash_secret(pw)
    key_hash = _hash_secret(auth_key)
    hmac_secret_hex = secrets.token_hex(32)
    fp = key_fingerprint(auth_key)
    now = utc()

    con.execute(
        """INSERT INTO owner_vault_config(
               id, sealed, password_hash, auth_key_hash, hmac_secret_hex,
               key_fingerprint, failed_attempts, locked_until, sealed_at, rotated_at, updated_at
           ) VALUES(1, 1, ?, ?, ?, ?, 0, '', ?, '', ?)
           ON CONFLICT(id) DO UPDATE SET
               sealed = 1,
               password_hash = excluded.password_hash,
               auth_key_hash = excluded.auth_key_hash,
               hmac_secret_hex = excluded.hmac_secret_hex,
               key_fingerprint = excluded.key_fingerprint,
               failed_attempts = 0,
               locked_until = '',
               sealed_at = excluded.sealed_at,
               rotated_at = '',
               updated_at = excluded.updated_at""",
        (pw_hash, key_hash, hmac_secret_hex, fp, now, now),
    )
    _write_locked_settings(con, hmac_secret_hex, validated)
    session_token = _create_vault_session(con)
    _audit(
        con,
        actor=actor,
        action="owner_vault_sealed",
        target="owner_vault",
        detail=f"fingerprint={fp} channel={validated['EL_GRANDE_OWNER_REPORT_CHANNEL']} schedule={validated['EL_GRANDE_OWNER_REPORT_SCHEDULE']}",
        remote_ip=remote_ip,
    )
    _sync_non_secret_env_mirror(validated)
    return auth_key, session_token


def unlock_vault(
    con,
    *,
    password: str,
    auth_key: str,
    actor: dict | None = None,
    remote_ip: str = "",
) -> str:
    """Verify BOTH the Owner Vault Password and 48-character Authorization Key."""
    init(con)
    row = _get_config_row(con)
    if not row or int(row["sealed"]) != 1:
        raise ValueError("Owner Vault is not sealed yet.")

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    locked_until = str(row["locked_until"] or "")
    if locked_until and locked_until > now:
        _audit(
            con,
            actor=actor,
            action="owner_vault_unlock_blocked",
            target="owner_vault",
            detail=f"locked_until={locked_until}",
            remote_ip=remote_ip,
        )
        raise PermissionError(
            f"Owner Vault is temporarily locked after repeated failed attempts until {locked_until} UTC."
        )

    # Always run both verifications so timing/messages never reveal which factor failed.
    pw_ok = _verify_secret(str(password or ""), row["password_hash"])
    try:
        canonical_key = normalize_auth_key(auth_key)
        key_ok = _verify_secret(canonical_key, row["auth_key_hash"])
    except ValueError:
        # Constant-ish work on invalid key format
        _verify_secret("INVALID-KEY-PADDING", row["auth_key_hash"])
        key_ok = False

    if not (pw_ok and key_ok):
        attempts = int(row["failed_attempts"] or 0) + 1
        next_lock = ""
        if attempts >= MAX_FAILED_ATTEMPTS:
            next_lock = (now_dt + timedelta(minutes=LOCKOUT_MINUTES)).isoformat(timespec="seconds")
        con.execute(
            "UPDATE owner_vault_config SET failed_attempts = ?, locked_until = ?, updated_at = ? WHERE id = 1",
            (attempts, next_lock, now),
        )
        _audit(
            con,
            actor=actor,
            action="owner_vault_unlock_failed",
            target="owner_vault",
            detail=f"attempt={attempts}" + (f" locked_until={next_lock}" if next_lock else ""),
            remote_ip=remote_ip,
        )
        if next_lock:
            raise PermissionError(
                f"Incorrect Owner Vault password or authorization key. Vault locked for {LOCKOUT_MINUTES} minutes."
            )
        remaining = MAX_FAILED_ATTEMPTS - attempts
        raise PermissionError(
            f"Incorrect Owner Vault password or authorization key ({remaining} attempt(s) left before lockout)."
        )

    con.execute(
        "UPDATE owner_vault_config SET failed_attempts = 0, locked_until = '', updated_at = ? WHERE id = 1",
        (now,),
    )
    token = _create_vault_session(con)
    _audit(
        con,
        actor=actor,
        action="owner_vault_unlocked",
        target="owner_vault",
        detail=f"fingerprint={row['key_fingerprint']}",
        remote_ip=remote_ip,
    )
    return token


def verify_vault_session_from_cookie(con, cookie_header: str) -> bool:
    """Return True only when the request carries a valid, unexpired elg_owner_vault cookie."""
    if not cookie_header or not is_sealed(con):
        return False
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        return False
    morsel = jar.get(VAULT_COOKIE)
    if not morsel or not morsel.value:
        return False
    now = utc()
    row = con.execute(
        "SELECT token_hash, expires_at FROM owner_vault_sessions WHERE token_hash = ?",
        (_hash_token(morsel.value),),
    ).fetchone()
    if not row or row["expires_at"] <= now:
        return False
    con.execute(
        "UPDATE owner_vault_sessions SET last_seen_at = ? WHERE token_hash = ?",
        (now, row["token_hash"]),
    )
    return True


def lock_vault_session(con, cookie_header: str, *, actor: dict | None = None, remote_ip: str = "") -> None:
    """Immediately destroy the active Owner Vault session."""
    init(con)
    if cookie_header:
        jar = SimpleCookie()
        try:
            jar.load(cookie_header)
            morsel = jar.get(VAULT_COOKIE)
            if morsel and morsel.value:
                con.execute(
                    "DELETE FROM owner_vault_sessions WHERE token_hash = ?",
                    (_hash_token(morsel.value),),
                )
        except Exception:
            pass
    _audit(con, actor=actor, action="owner_vault_locked", target="owner_vault", remote_ip=remote_ip)


def get_locked_settings(con) -> dict[str, str]:
    """Return the Owner Vault's sealed settings dictionary (empty dict if vault is not sealed)."""
    if not is_sealed(con):
        return {}
    rows = con.execute("SELECT key, value FROM owner_vault_settings").fetchall()
    result = {k: "" for k in OWNER_LOCKED_KEYS}
    for r in rows:
        if r["key"] in result:
            result[r["key"]] = str(r["value"] or "")
    return result


def save_locked_settings(
    con,
    data: dict,
    *,
    actor: dict | None = None,
    remote_ip: str = "",
) -> dict[str, str]:
    """Update sealed owner settings (caller MUST verify an active Owner Vault session first)."""
    row = _get_config_row(con)
    if not row or int(row["sealed"]) != 1:
        raise ValueError("Seal the Owner Vault first.")
    existing = get_locked_settings(con)
    validated = _validate_owner_settings(data, existing=existing)
    _write_locked_settings(con, row["hmac_secret_hex"], validated)
    _audit(
        con,
        actor=actor,
        action="owner_vault_settings_saved",
        target="owner_vault",
        detail=(
            f"to={validated['ABD_OWNER_REPORT_TO']} "
            f"channel={validated['EL_GRANDE_OWNER_REPORT_CHANNEL']} "
            f"schedule={validated['EL_GRANDE_OWNER_REPORT_SCHEDULE']} "
            f"scope={validated['EL_GRANDE_OWNER_REPORT_SCOPE']} "
            f"split={validated['EL_GRANDE_PARENT_SPLIT_PCT'] or 'default'}"
        ),
        remote_ip=remote_ip,
    )
    _sync_non_secret_env_mirror(validated)
    return validated


def rotate_vault_credentials(
    con,
    *,
    current_password: str,
    current_auth_key: str,
    new_password: str,
    confirm_new_password: str,
    actor: dict | None = None,
    remote_ip: str = "",
) -> tuple[str, str]:
    """Rotate the Owner Vault password AND issue a fresh 48-character Authorization Key.

    Invalidates the previous key and all prior vault sessions immediately.
    """
    row = _get_config_row(con)
    if not row or int(row["sealed"]) != 1:
        raise ValueError("Owner Vault is not sealed yet.")

    pw_ok = _verify_secret(str(current_password or ""), row["password_hash"])
    try:
        canonical_cur = normalize_auth_key(current_auth_key)
        key_ok = _verify_secret(canonical_cur, row["auth_key_hash"])
    except ValueError:
        _verify_secret("INVALID-KEY-PADDING", row["auth_key_hash"])
        key_ok = False
    if not (pw_ok and key_ok):
        _audit(
            con,
            actor=actor,
            action="owner_vault_rotate_failed",
            target="owner_vault",
            detail="current password or key mismatch",
            remote_ip=remote_ip,
        )
        raise PermissionError("Current Owner Vault password or authorization key is incorrect.")

    new_pw = _validate_password(new_password)
    if not hmac.compare_digest(new_pw, str(confirm_new_password or "")):
        raise ValueError("New Owner Vault password confirmation does not match.")

    new_key = generate_auth_key()
    new_fp = key_fingerprint(new_key)
    new_hmac_secret = secrets.token_hex(32)
    current_settings = get_locked_settings(con)
    now = utc()

    con.execute(
        """UPDATE owner_vault_config
           SET password_hash = ?, auth_key_hash = ?, hmac_secret_hex = ?,
               key_fingerprint = ?, failed_attempts = 0, locked_until = '',
               rotated_at = ?, updated_at = ?
           WHERE id = 1""",
        (_hash_secret(new_pw), _hash_secret(new_key), new_hmac_secret, new_fp, now, now),
    )
    # Re-seal all locked settings under the fresh HMAC key and revoke all old sessions
    _write_locked_settings(con, new_hmac_secret, current_settings)
    con.execute("DELETE FROM owner_vault_sessions")
    new_session = _create_vault_session(con)
    _audit(
        con,
        actor=actor,
        action="owner_vault_rotated",
        target="owner_vault",
        detail=f"new_fingerprint={new_fp}",
        remote_ip=remote_ip,
    )
    return new_key, new_session


def verify_settings_integrity(con) -> list[str]:
    """Return list of owner setting keys whose HMAC integrity tag failed verification."""
    row = _get_config_row(con)
    if not row or int(row["sealed"]) != 1:
        return []
    secret_hex = str(row["hmac_secret_hex"] or "")
    if not secret_hex:
        return ["VAULT_SEAL_MISSING"]
    bad: list[str] = []
    rows = con.execute("SELECT key, value, hmac_tag FROM owner_vault_settings").fetchall()
    seen = set()
    for r in rows:
        k = str(r["key"])
        seen.add(k)
        expected = _sign_setting(secret_hex, k, str(r["value"] or ""))
        if not hmac.compare_digest(expected, str(r["hmac_tag"] or "")):
            bad.append(k)
    for required_key in OWNER_LOCKED_KEYS:
        if required_key not in seen:
            bad.append(required_key)
    return bad


def _default_db_path() -> Path | None:
    """Resolve the active El Grande SQLite database path without creating new files."""
    try:
        import sys

        desk_mod = sys.modules.get("desk")
        if desk_mod is not None and getattr(desk_mod, "DB", None):
            return Path(desk_mod.DB)
    except Exception:
        pass
    env_db = os.getenv("ABD_DB_PATH", "").strip()
    if env_db:
        return Path(env_db)
    return Path.home() / ".local" / "share" / "all-by-devoll-desk" / "desk.db"


def _open_existing_default_db() -> sqlite3.Connection | None:
    db_path = _default_db_path()
    if not db_path or not db_path.exists():
        return None
    try:
        con = sqlite3.connect(str(db_path), timeout=5)
        con.row_factory = sqlite3.Row
        return con
    except Exception:
        return None


def is_sealed_from_default_db() -> bool:
    con = _open_existing_default_db()
    if con is None:
        return False
    try:
        tbl = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='owner_vault_config'"
        ).fetchone()
        if not tbl:
            return False
        row = con.execute("SELECT sealed FROM owner_vault_config WHERE id = 1").fetchone()
        return bool(row and int(row["sealed"]) == 1)
    except Exception:
        return False
    finally:
        con.close()


def get_locked_settings_from_default_db() -> dict[str, str]:
    con = _open_existing_default_db()
    if con is None:
        return {}
    try:
        tbl = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='owner_vault_config'"
        ).fetchone()
        if not tbl:
            return {}
        return get_locked_settings(con)
    except Exception:
        return {}
    finally:
        con.close()


def log_tamper_to_default_db(action: str, target: str, detail: str) -> None:
    con = _open_existing_default_db()
    if con is None:
        return
    try:
        with con:
            _audit(
                con,
                actor={"username": "subsidiary_operator", "role": "operator"},
                action=action,
                target=target,
                detail=detail,
            )
    except Exception:
        pass
    finally:
        con.close()


def detect_env_tampering(con=None, env_settings: dict | None = None) -> list[str]:
    """Detect if desk.env or SQLite owner_vault_settings were modified outside the Owner Vault."""
    close_after = False
    if con is None:
        con = _open_existing_default_db()
        if con is None:
            return []
        close_after = True
    try:
        tbl = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='owner_vault_config'"
        ).fetchone()
        if not tbl or not is_sealed(con):
            return []
        alerts: list[str] = []
        bad_hmac = verify_settings_integrity(con)
        if bad_hmac:
            alerts.append(
                "Owner Vault database integrity seal mismatch detected on: " + ", ".join(bad_hmac)
            )
        locked = get_locked_settings(con)
        if env_settings is None:
            try:
                import office_settings

                env_settings = office_settings.existing()
            except Exception:
                env_settings = {}
        for key in ENV_MIRRORED_OWNER_KEYS:
            vault_val = str(locked.get(key, "") or "").strip()
            disk_val = str((env_settings or {}).get(key, "") or "").strip()
            if vault_val and disk_val and disk_val != vault_val:
                alerts.append(
                    f"desk.env value for {key} ('{disk_val}') differs from sealed Owner Vault value ('{vault_val}'). "
                    "El Grande ignored the desk.env override and used the sealed Owner Vault setting."
                )
        return alerts
    except Exception:
        return []
    finally:
        if close_after:
            con.close()


def recent_vault_audit(con, limit: int = 30) -> list[dict]:
    try:
        import staff_auth

        staff_auth.init(con)
        rows = con.execute(
            """SELECT * FROM audit_log
               WHERE action LIKE 'owner_vault%' OR action LIKE 'owner_setting_tamper%'
               ORDER BY id DESC LIMIT ?""",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def render_vault_page(
    con,
    *,
    unlocked: bool = False,
    status: str = "",
    error: str = "",
    one_time_key: str = "",
    env_settings: dict | None = None,
) -> str:
    """Render the dedicated BitLocker-style Owner Vault HTML screen."""
    import shop_ui

    init(con)
    esc = html.escape
    st = get_vault_status(con)
    env = dict(env_settings or {})

    status_banners = {
        "unlocked": "Owner Vault unlocked for 15 minutes.",
        "locked": "Owner Vault locked. Both your password and 48-character authorization key are required to re-enter.",
        "saved": "Sealed owner reporting & split settings updated and cryptographically signed.",
    }
    notice_html = ""
    if status in status_banners:
        notice_html += f'<div class="notice" style="margin-bottom:14px">{esc(status_banners[status])}</div>'
    if error:
        notice_html += (
            '<div class="notice" style="margin-bottom:14px;border-left:4px solid #b91c1c">'
            f'<strong>Access Denied:</strong> {esc(error)}</div>'
        )

    one_time_html = ""
    if one_time_key:
        one_time_html = (
            '<section class="panel" style="border:2px solid #d97706">'
            '<h2>Save Your 48-Character Owner Authorization Key Now</h2>'
            '<p><strong>This key is shown ONCE and is never stored in readable form.</strong> '
            'Store it offline (password manager, printed safe copy, or encrypted USB) just like a BitLocker recovery key. '
            'You will need <strong>both</strong> your Owner Vault Password and this Authorization Key to change owner emails, report schedules, or revenue splits.</p>'
            f'<pre style="font-size:17px;font-weight:700;letter-spacing:1.2px;padding:16px;border-radius:8px;overflow-x:auto;user-select:all">{esc(one_time_key)}</pre>'
            '<p class="small muted">Tip: Select and copy or print this key before leaving this page. Hyphens and uppercase/lowercase are normalized automatically when you unlock.</p>'
            '</section>'
        )

    tamper_alerts = detect_env_tampering(con, env_settings=env) if st["sealed"] else []
    tamper_html = ""
    if tamper_alerts:
        items = "".join(f"<li>{esc(a)}</li>" for a in tamper_alerts)
        tamper_html = (
            '<section class="panel" style="border:2px solid #b91c1c">'
            '<h2>Owner Integrity &amp; Tamper Alert</h2>'
            '<p>El Grande detected an unauthorized configuration mismatch and enforced the sealed Owner Vault values:</p>'
            f'<ul>{items}</ul></section>'
        )

    if not st["sealed"]:
        # First-time enrollment: Seal the Owner Vault
        cur_email = env.get("ABD_OWNER_REPORT_TO") or env.get("SMTP_EMAIL") or ""
        cur_parent = env.get("EL_GRANDE_PARENT_NAME") or "Tomey General"
        cur_split = env.get("EL_GRANDE_PARENT_SPLIT_PCT") or "15"
        channel_opts = "".join(
            f'<option value="{k}">{esc(v)}</option>' for k, v in CHANNELS.items()
        )
        sched_opts = "".join(
            f'<option value="{k}">{esc(v)}</option>' for k, v in SCHEDULES.items()
        )
        scope_opts = "".join(
            f'<option value="{k}">{esc(v)}</option>' for k, v in SCOPES.items()
        )
        body = (
            '<div class="intro"><div><p class="eyebrow">DUAL-FACTOR OWNER LOCK</p>'
            '<h1>Owner Vault — Not Sealed Yet</h1>'
            '<p class="muted">Lock down your owner reporting emails, SMS alerts, report schedule, report content, dedicated SMTP relay, and parent-company revenue split before handing this machine to a subsidiary operator.</p>'
            '</div></div>'
            + notice_html
            + '<section class="panel"><h2>Seal the Owner Vault &amp; Generate 48-Character Authorization Key</h2>'
            '<p class="small muted">Once sealed, shop Settings and Setup Wizard can no longer view or change owner reporting rules or revenue split percentages. Every change requires BOTH your Owner Vault Password AND your 48-character Authorization Key.</p>'
            '<form method="post" action="/owner-vault/seal">'
            '<div class="fields">'
            '<label>Owner Vault Password (10+ characters)<input name="vault_password" type="password" required minlength="10" autocomplete="new-password"></label>'
            '<label>Confirm Owner Vault Password<input name="vault_password_confirm" type="password" required minlength="10" autocomplete="new-password"></label>'
            f'<label>Owner Report Email (where reports go)<input name="ABD_OWNER_REPORT_TO" type="email" required value="{esc(cur_email)}" placeholder="owner@tomeygeneral.com"></label>'
            '<label>Owner Mobile Phone for SMS reports/alerts (optional)<input name="EL_GRANDE_OWNER_REPORT_PHONE" type="tel" placeholder="+1 (555) 234-5678"></label>'
            f'<label>How reports are delivered<select name="EL_GRANDE_OWNER_REPORT_CHANNEL">{channel_opts}</select></label>'
            f'<label>When reports are sent<select name="EL_GRANDE_OWNER_REPORT_SCHEDULE">{sched_opts}</select></label>'
            f'<label>What reports include<select name="EL_GRANDE_OWNER_REPORT_SCOPE">{scope_opts}</select></label>'
            f'<label>Parent Company Name<input name="EL_GRANDE_PARENT_NAME" type="text" value="{esc(cur_parent)}" placeholder="Tomey General"></label>'
            f'<label>Parent Revenue Split % (0 = standalone)<input name="EL_GRANDE_PARENT_SPLIT_PCT" type="number" min="0" max="100" step="0.5" value="{esc(cur_split)}"></label>'
            '</div>'
            '<h3 style="margin-top:16px">Optional Dedicated Owner Email Relay (Independent of Subsidiary Mailbox)</h3>'
            '<p class="small muted">Set your own owner-controlled Gmail account &amp; app password here so a subsidiary operator cannot interrupt your reports by changing the shop mailbox.</p>'
            '<div class="fields">'
            '<label>Dedicated Owner Gmail Address (optional)<input name="EL_GRANDE_OWNER_SMTP_USER" type="email" placeholder="reports@tomeygeneral.com"></label>'
            '<label>Dedicated Owner Gmail App Password (optional)<input name="EL_GRANDE_OWNER_SMTP_PASSWORD" type="password" autocomplete="new-password" placeholder="16-character Google app password"></label>'
            '</div>'
            '<div class="footactions"><button type="submit">Seal Owner Vault &amp; Generate 48-Character Key</button></div>'
            '</form></section>'
        )
        return shop_ui.page_shell(body)

    if not unlocked:
        # Sealed & locked: require BOTH password and 48-char BitLocker-style key
        lockout_note = ""
        if st["is_locked_out"]:
            lockout_note = (
                f'<p class="notice" style="border-left:4px solid #b91c1c">'
                f'<strong>Temporarily Locked Out:</strong> Too many failed unlock attempts. Try again after {esc(st["locked_until"])} UTC.</p>'
            )
        body = (
            '<div class="intro"><div><p class="eyebrow">DUAL-FACTOR OWNER LOCK &middot; SEALED</p>'
            '<h1>Owner Vault Locked</h1>'
            '<p class="muted">Owner reporting destinations, schedules, delivery methods, and parent revenue split are sealed against subsidiary changes. Enter <strong>both</strong> your Owner Vault Password and your 48-character Owner Authorization Key to unlock.</p>'
            '</div></div>'
            + notice_html
            + tamper_html
            + lockout_note
            + '<section class="panel"><h2>Dual-Factor Owner Verification</h2>'
            f'<p class="small muted">Active Authorization Key Fingerprint: <code>{esc(st["key_fingerprint"])}</code> &middot; Sealed: {esc(st["sealed_at"])}</p>'
            '<form method="post" action="/owner-vault/unlock">'
            '<div class="fields">'
            '<label>Owner Vault Password<input name="vault_password" type="password" required autocomplete="current-password" autofocus></label>'
            '<label>48-Character Owner Authorization Key (BitLocker-style)<input name="auth_key" type="text" required autocomplete="off" spellcheck="false" placeholder="XXXXXX-XXXXXX-XXXXXX-XXXXXX-XXXXXX-XXXXXX-XXXXXX-XXXXXX"></label>'
            '</div>'
            '<div class="footactions"><button type="submit">Unlock Owner Vault (15 min session)</button></div>'
            '</form></section>'
        )
        return shop_ui.page_shell(body)

    # Sealed & Unlocked Console
    locked_cfg = get_locked_settings(con)
    channel_opts = "".join(
        f'<option value="{k}"{" selected" if locked_cfg.get("EL_GRANDE_OWNER_REPORT_CHANNEL", "email") == k else ""}>{esc(v)}</option>'
        for k, v in CHANNELS.items()
    )
    sched_opts = "".join(
        f'<option value="{k}"{" selected" if locked_cfg.get("EL_GRANDE_OWNER_REPORT_SCHEDULE", "every_job") == k else ""}>{esc(v)}</option>'
        for k, v in SCHEDULES.items()
    )
    scope_opts = "".join(
        f'<option value="{k}"{" selected" if locked_cfg.get("EL_GRANDE_OWNER_REPORT_SCOPE", "full") == k else ""}>{esc(v)}</option>'
        for k, v in SCOPES.items()
    )
    smtp_pw_saved = bool(locked_cfg.get("EL_GRANDE_OWNER_SMTP_PASSWORD"))

    audits = recent_vault_audit(con, limit=30)
    audit_rows = "".join(
        f"<tr><td class='small'>{esc(a['created_at'])}</td>"
        f"<td>{esc(a['actor_username'])}</td>"
        f"<td><strong>{esc(a['action'])}</strong></td>"
        f"<td class='small'>{esc(a['detail'])}</td></tr>"
        for a in audits
    )
    audit_table = (
        "<table><thead><tr><th>Time (UTC)</th><th>Actor</th><th>Event</th><th>Detail</th></tr></thead><tbody>"
        + (audit_rows if audit_rows else "<tr><td colspan='4' class='small'>No vault events yet.</td></tr>")
        + "</tbody></table>"
    )

    body = (
        '<div class="intro"><div><p class="eyebrow">DUAL-FACTOR OWNER LOCK &middot; UNLOCKED (15 MIN)</p>'
        '<h1>Owner Vault Console</h1>'
        f'<p class="muted">Active Key Fingerprint: <code>{esc(st["key_fingerprint"])}</code>. '
        'All settings below are HMAC-signed in SQLite and enforced over desk.env and shop Settings.</p>'
        '</div><div>'
        '<form method="post" action="/owner-vault/lock"><button type="submit" class="action secondary">Lock Vault Now</button></form>'
        '</div></div>'
        + notice_html
        + one_time_html
        + tamper_html
        + '<section class="panel"><h2>Owner Reporting, Delivery, Schedule &amp; Revenue Split</h2>'
        '<form method="post" action="/owner-vault/save">'
        '<div class="fields">'
        f'<label>Owner Report Email (where reports go)<input name="ABD_OWNER_REPORT_TO" type="email" value="{esc(locked_cfg.get("ABD_OWNER_REPORT_TO", ""))}"></label>'
        f'<label>Owner Mobile Phone for SMS reports/alerts<input name="EL_GRANDE_OWNER_REPORT_PHONE" type="tel" value="{esc(locked_cfg.get("EL_GRANDE_OWNER_REPORT_PHONE", ""))}" placeholder="+1 (555) 234-5678"></label>'
        f'<label>How reports are delivered<select name="EL_GRANDE_OWNER_REPORT_CHANNEL">{channel_opts}</select></label>'
        f'<label>When reports are sent<select name="EL_GRANDE_OWNER_REPORT_SCHEDULE">{sched_opts}</select></label>'
        f'<label>What reports include<select name="EL_GRANDE_OWNER_REPORT_SCOPE">{scope_opts}</select></label>'
        f'<label>Parent Company Name<input name="EL_GRANDE_PARENT_NAME" type="text" value="{esc(locked_cfg.get("EL_GRANDE_PARENT_NAME", ""))}"></label>'
        f'<label>Parent Revenue Split % (0 = standalone)<input name="EL_GRANDE_PARENT_SPLIT_PCT" type="number" min="0" max="100" step="0.5" value="{esc(locked_cfg.get("EL_GRANDE_PARENT_SPLIT_PCT", ""))}"></label>'
        '</div>'
        '<h3 style="margin-top:16px">Dedicated Owner SMTP Relay (Optional)</h3>'
        '<p class="small muted">When set, owner reports send through your own Gmail relay instead of the subsidiary mailbox.</p>'
        '<div class="fields">'
        f'<label>Dedicated Owner Gmail Address<input name="EL_GRANDE_OWNER_SMTP_USER" type="email" value="{esc(locked_cfg.get("EL_GRANDE_OWNER_SMTP_USER", ""))}"></label>'
        f'<label>Dedicated Owner Gmail App Password<input name="EL_GRANDE_OWNER_SMTP_PASSWORD" type="password" autocomplete="new-password" placeholder="{"Saved — leave blank to keep" if smtp_pw_saved else "Paste 16-character Google app password"}"></label>'
        '<label><input type="checkbox" name="clear_owner_smtp" value="1" style="width:auto;margin-right:8px">Clear dedicated owner SMTP relay (fall back to shop mailbox)</label>'
        '</div>'
        '<div class="footactions"><button type="submit">Save &amp; Re-Sign Locked Owner Settings</button></div>'
        '</form></section>'
        + '<section class="panel"><h2>Rotate Owner Vault Password &amp; 48-Character Authorization Key</h2>'
        '<p class="small muted">Immediately invalidates the previous 48-character key and issues a brand new key (shown once).</p>'
        '<form method="post" action="/owner-vault/rotate">'
        '<div class="fields">'
        '<label>Current Owner Vault Password<input name="current_password" type="password" required autocomplete="current-password"></label>'
        '<label>Current 48-Character Authorization Key<input name="current_auth_key" type="text" required autocomplete="off" spellcheck="false"></label>'
        '<label>New Owner Vault Password (10+ characters)<input name="new_password" type="password" required minlength="10" autocomplete="new-password"></label>'
        '<label>Confirm New Owner Vault Password<input name="confirm_new_password" type="password" required minlength="10" autocomplete="new-password"></label>'
        '</div>'
        '<div class="footactions"><button type="submit" class="action secondary">Rotate Password &amp; Generate New 48-Character Key</button></div>'
        '</form></section>'
        + '<section class="panel"><h2>Owner Vault &amp; Tamper Audit Trail (Latest 30)</h2>' + audit_table + '</section>'
    )
    return shop_ui.page_shell(body)
