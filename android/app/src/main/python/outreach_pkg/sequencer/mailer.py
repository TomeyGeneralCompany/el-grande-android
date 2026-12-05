"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from dataclasses import dataclass
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
import os
from pathlib import Path
import smtplib
import socket
import time

from config import OUTREACH_IDENTITY, SMTP
from core.logbook import get_logger

log = get_logger(__name__)

_TRANSIENT_ERRORS = (
    socket.gaierror, socket.timeout, TimeoutError, ConnectionError,
    smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError,
    smtplib.SMTPHeloError, smtplib.SMTPDataError,
)
_PERMANENT_ERRORS = (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)


@dataclass
class SendResult:
    status: str           # sent | dry_run | retry_later | failed
    error: str | None = None


def _credentials() -> tuple[str, str]:
    email_addr = str(os.environ.get("SMTP_EMAIL") or SMTP.get("email") or "").strip()
    password = str(os.environ.get("SMTP_APP_PASSWORD") or SMTP.get("password") or "").strip()
    return email_addr, password


def _bundled_devoll_logo() -> Path | None:
    here = Path(__file__).resolve()
    candidates = [
        here.parents[3] / "integrations" / "all_by_devoll" / "brand" / "devoll.png",
        here.parents[2] / "integrations" / "all_by_devoll" / "brand" / "devoll.png",
        Path("/opt/el-grande/integrations/all_by_devoll/brand/devoll.png"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _resolve_logo() -> Path | None:
    """Return only a user-supplied business logo; never attach a hardcoded default."""
    if "OUTREACH_LOGO_PATH" in os.environ:
        custom = str(os.environ.get("OUTREACH_LOGO_PATH") or "").strip()
    else:
        custom = ""
        try:
            import office_settings
            saved = office_settings.existing()
            custom = str(saved.get("OUTREACH_LOGO_PATH") or "").strip()
        except Exception:
            custom = ""
    if not custom:
        return None
    path = Path(custom).expanduser()
    return path if path.is_file() else None


def _all_by_devoll_logo() -> Path | None:
    return _resolve_logo()


def _build_message(from_email: str, to_email: str, subject: str,
                   body: str, html_body: str | None = None) -> MIMEMultipart:
    sender_name = str(os.environ.get("OUTREACH_FROM_NAME") or OUTREACH_IDENTITY.get("from_name") or "").strip()
    outer = MIMEMultipart("related")
    outer["From"] = formataddr((sender_name, from_email)) if sender_name else from_email
    outer["To"] = to_email
    outer["Subject"] = subject
    outer["Date"] = formatdate(localtime=True)
    outer["Message-ID"] = make_msgid(domain=from_email.split("@", 1)[-1] if "@" in from_email else None)

    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(body, "plain", "utf-8"))
    if html_body:
        alt.attach(MIMEText(html_body, "html", "utf-8"))
    outer.attach(alt)

    if html_body and "cid:all-by-devoll-logo" in html_body:
        logo_path = _all_by_devoll_logo()
        if logo_path is not None:
            raw_logo = logo_path.read_bytes()
            ext = logo_path.suffix.lower()
            subtype = "jpeg" if ext in (".jpg", ".jpeg") else ("webp" if ext == ".webp" else "png")
            img = MIMEImage(raw_logo, _subtype=subtype)
            img.add_header("Content-ID", "<all-by-devoll-logo>")
            img.add_header("Content-Disposition", "inline", filename=logo_path.name)
            outer.attach(img)
    return outer


def send_email(to_email: str, subject: str, body: str, *,
               dry_run: bool = True, html_body: str | None = None,
               attempts: int = 2) -> SendResult:
    """Deliver one MIME email over STARTTLS SMTP (or simulate when dry_run=True)."""
    if dry_run:
        log.info("[dry-run] Would email %s | %s", to_email, subject)
        return SendResult(status="dry_run")

    from_email, password = _credentials()
    if not from_email or not password:
        return SendResult(status="failed", error="SMTP email or app password is not configured.")

    host = str(os.environ.get("SMTP_HOST") or SMTP.get("host") or "smtp.gmail.com").strip()
    port = int(os.environ.get("SMTP_PORT") or SMTP.get("port") or 587)
    msg = _build_message(from_email, to_email, subject, body, html_body)

    last_err = ""
    for attempt in range(1, max(1, int(attempts)) + 1):
        try:
            with smtplib.SMTP(host, port, timeout=float(SMTP.get("timeout_s", 20.0))) as client:
                client.ehlo()
                client.starttls()
                client.ehlo()
                client.login(from_email, password)
                client.sendmail(from_email, [to_email], msg.as_string())
            return SendResult(status="sent")
        except _PERMANENT_ERRORS as exc:
            return SendResult(status="failed", error=f"Recipient refused: {exc}")
        except smtplib.SMTPAuthenticationError as exc:
            return SendResult(status="failed", error=f"SMTP login rejected: {exc}")
        except _TRANSIENT_ERRORS as exc:
            last_err = str(exc)
            if attempt < attempts:
                time.sleep(2.0 * attempt)
        except Exception as exc:
            return SendResult(status="failed", error=f"SMTP error: {exc}")

    return SendResult(status="retry_later", error=last_err or "Transient mail error")
