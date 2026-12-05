"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from datetime import datetime, timedelta
import email
from email.header import decode_header
from email.utils import parseaddr
import imaplib
import os
import re

from config import IMAP, SMTP
from core.logbook import get_logger

log = get_logger(__name__)

_OPT_OUT_PATTERN = re.compile(
    r"\b(unsubscribe|opt\s*out|remove\s+me|take\s+me\s+off|stop\s+emailing|do\s+not\s+contact)\b",
    re.IGNORECASE,
)
_AUTO_OOO_PATTERN = re.compile(
    r"\b(out\s+of\s+(?:the\s+)?office|auto[-\s]?reply|automatic\s+reply|on\s+vacation|away\s+from\s+my\s+desk)\b",
    re.IGNORECASE,
)


def _decode(raw: str | None) -> str:
    if not raw:
        return ""
    parts = []
    for chunk, charset in decode_header(raw):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _extract_body(msg) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition") or "").lower():
                payload = part.get_payload(decode=True)
                if payload is not None:
                    return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        return ""
    payload = msg.get_payload(decode=True)
    if payload is None:
        return ""
    return payload.decode(msg.get_content_charset() or "utf-8", errors="replace")


def classify_reply(subject: str, body: str, headers: dict | None = None) -> str:
    """Classify an incoming mailbox reply as unsubscribe, ooo, bounce, or reply."""
    hdrs = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
    combined = f"{subject}\n{body}"
    sender = hdrs.get("from", "")
    if "mailer-daemon" in sender or "postmaster@" in sender or "delivery status notification" in combined.lower():
        return "bounce"
    if _OPT_OUT_PATTERN.search(combined):
        return "unsubscribe"
    if hdrs.get("auto-submitted", "no") not in ("", "no") or _AUTO_OOO_PATTERN.search(combined):
        return "ooo"
    return "reply"


def fetch_replies(lead_emails: set[str], since_days: int = 30,
                  timeout_s: float = 20.0) -> dict[str, str]:
    """Scan INBOX over IMAP4_SSL for replies, opt-outs, or bounces from active leads."""
    targets = {str(e).strip().lower() for e in (lead_emails or set()) if e}
    if not targets:
        return {}
    user = str(os.environ.get("SMTP_EMAIL") or SMTP.get("email") or "").strip()
    password = str(os.environ.get("SMTP_APP_PASSWORD") or SMTP.get("password") or "").strip()
    if not user or not password:
        return {}

    host = str(os.environ.get("IMAP_HOST") or IMAP.get("host") or "imap.gmail.com").strip()
    port = int(os.environ.get("IMAP_PORT") or IMAP.get("port") or 993)
    since_str = (datetime.now() - timedelta(days=max(1, int(since_days)))).strftime("%d-%b-%Y")
    outcomes: dict[str, str] = {}

    try:
        with imaplib.IMAP4_SSL(host, port, timeout=timeout_s) as box:
            box.login(user, password)
            box.select("INBOX", readonly=True)
            status, data = box.search(None, "SINCE", since_str)
            if status != "OK" or not data or not data[0]:
                return {}
            for msg_id in data[0].split()[-250:]:
                f_status, fetched = box.fetch(msg_id, "(RFC822)")
                if f_status != "OK" or not fetched or not isinstance(fetched[0], tuple):
                    continue
                msg = email.message_from_bytes(fetched[0][1])
                _, sender_addr = parseaddr(msg.get("From", ""))
                sender_addr = sender_addr.strip().lower()
                subject = _decode(msg.get("Subject"))
                body = _extract_body(msg)
                kind = classify_reply(subject, body, dict(msg.items()))

                if sender_addr in targets:
                    if outcomes.get(sender_addr) != "unsubscribe":
                        outcomes[sender_addr] = kind
                elif kind == "bounce":
                    body_low = body.lower()
                    for addr in targets:
                        if addr in body_low:
                            outcomes.setdefault(addr, "bounce")
    except Exception as exc:
        log.warning("IMAP reply scan skipped (%s): %s", type(exc).__name__, exc)
    return outcomes
