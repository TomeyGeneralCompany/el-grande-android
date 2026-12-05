"""One-click customer quote, PDF invoice, and payment reminder emails."""
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formataddr
import os
from pathlib import Path
import re
import base64
import json
import smtplib
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import office_settings
import trade_config

_EMAIL_RE = re.compile(r"^[^@\s\r\n]+@[^@\s\r\n]+\.[^@\s\r\n]+$")


def validate_email(address):
    addr = str(address or "").strip()
    if not addr or len(addr) > 254 or not _EMAIL_RE.fullmatch(addr):
        raise ValueError("Enter a valid customer email address before sending")
    return addr


def _money(value):
    return "$" + format(Decimal(str(value or "0")), ",.2f")


def _sender_info(settings=None):
    cfg = office_settings.existing() if settings is None else settings
    def pick(*keys, default=""):
        for k in keys:
            v = str(cfg.get(k) or os.environ.get(k) or "").strip()
            if v:
                return v
        return default

    business = pick("OUTREACH_BUSINESS_NAME", default="El Grande Service Desk")
    from_name = pick("OUTREACH_FROM_NAME", default=business)
    phone = pick("OUTREACH_PHONE")
    website = pick("OUTREACH_WEBSITE")
    user = pick("SMTP_EMAIL", "ABD_REPORT_SMTP_USER", "ABD_IMAP_USER")
    password = pick("SMTP_APP_PASSWORD", "ABD_REPORT_SMTP_APP_PASSWORD", "ABD_IMAP_APP_PASSWORD")
    host = pick("SMTP_HOST", default="smtp.gmail.com")
    port_raw = pick("SMTP_PORT", default="587")
    port = int(port_raw) if port_raw.isdecimal() else 587
    contact_email = pick("OUTREACH_CONTACT_EMAIL", default=user)
    return {
        "business": business,
        "from_name": from_name,
        "phone": phone,
        "website": website,
        "user": user,
        "password": password,
        "host": host,
        "port": port,
        "contact_email": contact_email,
    }


def _contact_footer(info):
    parts = [info["from_name"]]
    if info["business"] and info["business"].lower() != info["from_name"].lower():
        parts.append(info["business"])
    lines = ["\n".join(parts)]
    reach = []
    if info["phone"]:
        reach.append("Phone: " + info["phone"])
    if info["contact_email"]:
        reach.append("Email: " + info["contact_email"])
    if info["website"]:
        reach.append("Web: " + info["website"])
    if reach:
        lines.append(" | ".join(reach))
    return "\n".join(lines)


def compose_quote(ticket, settlement, settings=None, approval_url=None):
    """Build a clear, polite customer quote email from ticket numbers."""
    info = _sender_info(settings)
    num = f"ABD-{int(ticket['id']):06d}"
    customer = str(ticket["customer"] or "there").strip()
    service = str(ticket["service"] or ticket["problem"] or "your requested service").strip()
    subject = f"Estimate for {service[:60]} ({num}) — {info['business']}"
    lines = [
        f"Hello {customer},",
        "",
        f"Here is your estimate from {info['business']} for job {num}:",
        f"  Service: {service}",
    ]
    if ticket["machine"]:
        lines.append(f"  Item / Scope: {ticket['machine']}")
    if ticket["location"]:
        lines.append(f"  Location: {ticket['location']}")
    lines.append("")
    if Decimal(str(settlement["labor"])) > 0:
        lines.append(f"  Estimated labor: {_money(settlement['labor'])}")
    if Decimal(str(ticket["parts_charge"] or "0")) > 0:
        lines.append(f"  Parts / materials: {_money(ticket['parts_charge'])}")
    if Decimal(str(ticket["travel_charge"] or "0")) > 0:
        lines.append(f"  Travel / callout: {_money(ticket['travel_charge'])}")
    if Decimal(str(ticket["extra_charge"] or "0")) > 0:
        lines.append(f"  Other charges: {_money(ticket['extra_charge'])}")
    lines.append(f"  Estimated total: {_money(settlement['total'])}")
    if str(ticket["notes"] or "").strip():
        lines.extend(["", "Notes:", str(ticket["notes"]).strip()])
    lines.extend([
        "",
        *(["  Review & approve this estimate online: " + str(approval_url), ""] if approval_url else []),
        "Reply to this email, use the approval link above, or give us a call if you would like to approve this estimate and get on the schedule.",
        "",
        _contact_footer(info),
    ])
    return subject, "\n".join(lines)


def compose_invoice(ticket, completed, balance, settings=None, checkout_url=None, checkout_label=None):
    """Build a customer invoice email to accompany the PDF attachment."""
    info = _sender_info(settings)
    num = f"ABD-{int(ticket['id']):06d}"
    customer = str(ticket["customer"] or "there").strip()
    work = (completed["work_performed"] if completed is not None else ticket["notes"] or ticket["service"] or "Completed service")
    subject = f"Invoice {num} from {info['business']}"
    due_dec = Decimal(str(balance["due"]))
    if due_dec > 0 and checkout_url:
        pay = {"label": checkout_label or "Pay invoice online", "url": str(checkout_url)}
    else:
        pay = trade_config.payment_link(ticket["id"], due_dec, settings=settings) if due_dec > 0 else None
    lines = [
        f"Hello {customer},",
        "",
        f"Thank you for your business. Your PDF invoice ({num}.pdf) from {info['business']} is attached.",
        "",
        f"  Work completed: {work}",
        f"  Invoice total: {_money(balance['invoice'])}",
        f"  Amount paid: {_money(balance['received'])}",
        f"  Balance due: {_money(balance['due'])}",
    ]
    if pay:
        lines.extend(["", f"  {pay['label']}: {pay['url']}"])
    lines.extend([
        "",
        ("This invoice is paid in full — thank you!" if due_dec <= 0
         else "Please reply to this email or reach out by phone if you have any questions about this invoice."),
        "",
        _contact_footer(info),
    ])
    return subject, "\n".join(lines)


def compose_reminder(ticket, balance, settings=None, checkout_url=None, checkout_label=None):
    """Build a polite unpaid-invoice reminder email."""
    info = _sender_info(settings)
    num = f"ABD-{int(ticket['id']):06d}"
    customer = str(ticket["customer"] or "there").strip()
    subject = f"Friendly reminder: Invoice {num} ({_money(balance['due'])} balance due) — {info['business']}"
    due_dec = Decimal(str(balance["due"]))
    if due_dec > 0 and checkout_url:
        pay = {"label": checkout_label or "Pay invoice online", "url": str(checkout_url)}
    else:
        pay = trade_config.payment_link(ticket["id"], due_dec, settings=settings) if due_dec > 0 else None
    lines = [
        f"Hello {customer},",
        "",
        f"This is a friendly reminder regarding invoice {num} from {info['business']}.",
        f"  Invoice total: {_money(balance['invoice'])}",
        f"  Amount paid so far: {_money(balance['received'])}",
        f"  Remaining balance due: {_money(balance['due'])}",
    ]
    if pay:
        lines.extend(["", f"  {pay['label']}: {pay['url']}"])
    lines.extend([
        "",
        "We have attached another copy of your PDF invoice for convenience. "
        "If you have already sent payment, please disregard this note — otherwise reply or call us with any questions.",
        "",
        _contact_footer(info),
    ])
    return subject, "\n".join(lines)


def send_customer_email(to_email, subject, body, attachment_path=None, settings=None):
    """Send a customer email with an optional PDF attachment via configured SMTP."""
    recipient = validate_email(to_email)
    info = _sender_info(settings)
    if not info["user"] or not info["password"]:
        raise ValueError("Configure your email address and app password in Setup or Settings before emailing customers")
    msg = EmailMessage()
    msg["From"] = formataddr((info["from_name"], info["user"])) if info["from_name"] else info["user"]
    msg["To"] = recipient
    if info["contact_email"] and _EMAIL_RE.fullmatch(info["contact_email"]):
        msg["Reply-To"] = info["contact_email"]
    msg["Subject"] = subject
    msg.set_content(body)
    if attachment_path is not None:
        pdf = Path(attachment_path)
        if pdf.is_file():
            msg.add_attachment(
                pdf.read_bytes(),
                maintype="application",
                subtype="pdf",
                filename=pdf.name,
            )
    if info["port"] == 465:
        with smtplib.SMTP_SSL(info["host"], info["port"], context=ssl.create_default_context(), timeout=20) as server:
            server.login(info["user"], info["password"])
            server.send_message(msg)
    else:
        with smtplib.SMTP(info["host"], info["port"], timeout=20) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            server.login(info["user"], info["password"])
            server.send_message(msg)


_TWILIO_SID_RE = re.compile(r"^AC[0-9a-fA-F]{32}$")
_TWILIO_HOST = "api.twilio.com"


def normalize_phone_e164(raw):
    """Validate and normalize a customer or business phone number to E.164."""
    text = str(raw or "").strip()
    if not text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("Enter a valid customer phone number (for example, (231) 555-0100 or +12315550100)")
    digits = re.sub(r"\D", "", text)
    if text.startswith("+"):
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("Enter a valid international phone number with 10 to 15 digits")
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    raise ValueError("Enter a valid 10-digit US phone number or E.164 number starting with +")


def _twilio_config(settings=None):
    cfg = office_settings.existing() if settings is None else dict(settings)
    sid = str(cfg.get("TWILIO_ACCOUNT_SID") or os.environ.get("TWILIO_ACCOUNT_SID") or "").strip()
    token = str(cfg.get("TWILIO_AUTH_TOKEN") or os.environ.get("TWILIO_AUTH_TOKEN") or "").strip()
    from_num = str(cfg.get("TWILIO_FROM_NUMBER") or os.environ.get("TWILIO_FROM_NUMBER") or "").strip()
    return {"sid": sid, "token": token, "from_number": from_num}


def sms_ready(settings=None):
    """Return True when Twilio SMS settings are configured and valid."""
    tw = _twilio_config(settings)
    if not (_TWILIO_SID_RE.fullmatch(tw["sid"]) and tw["token"] and tw["from_number"]):
        return False
    try:
        normalize_phone_e164(tw["from_number"])
    except ValueError:
        return False
    return True


def compose_invoice_sms(ticket, balance, settings=None, checkout_url=None):
    """Build a concise customer invoice text message with balance and optional pay link."""
    info = _sender_info(settings)
    num = f"ABD-{int(ticket['id']):06d}"
    customer = str(ticket["customer"] or "Customer").strip()
    due_dec = Decimal(str(balance["due"]))
    if due_dec > 0 and checkout_url:
        pay_url = str(checkout_url).strip()
    else:
        pay = trade_config.payment_link(ticket["id"], due_dec, settings=settings) if due_dec > 0 else None
        pay_url = pay["url"] if pay else ""
    parts = [f"{info['business']} — Invoice {num} for {customer}."]
    if due_dec <= 0:
        parts.append(f"Total: {_money(balance['invoice'])} — Paid in full. Thank you!")
    else:
        parts.append(f"Total: {_money(balance['invoice'])}, Balance due: {_money(balance['due'])}.")
        if pay_url:
            parts.append(f"Pay online: {pay_url}")
    if info["phone"]:
        parts.append(f"Questions? Call {info['phone']}.")
    return " ".join(parts)


def compose_reminder_sms(ticket, balance, settings=None, checkout_url=None):
    """Build a concise polite payment reminder SMS with balance due and optional pay link."""
    info = _sender_info(settings)
    num = f"ABD-{int(ticket['id']):06d}"
    customer = str(ticket["customer"] or "Customer").strip()
    due_dec = Decimal(str(balance["due"]))
    if due_dec > 0 and checkout_url:
        pay_url = str(checkout_url).strip()
    else:
        pay = trade_config.payment_link(ticket["id"], due_dec, settings=settings) if due_dec > 0 else None
        pay_url = pay["url"] if pay else ""
    parts = [
        f"Friendly reminder from {info['business']}: Invoice {num} for {customer} "
        f"has a remaining balance of {_money(balance['due'])}."
    ]
    if pay_url:
        parts.append(f"Pay online: {pay_url}")
    if info["phone"]:
        parts.append(f"Questions? Call {info['phone']}.")
    return " ".join(parts)


def _twilio_http(url, headers, body_bytes, timeout=15):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != _TWILIO_HOST:
        raise ValueError("Outbound SMS host is not permitted.")
    req = Request(url, data=body_bytes, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(raw).get("message") or raw[:200]
        except Exception:
            detail = raw[:200]
        raise ValueError(f"Twilio SMS error ({err.code}): {detail}") from None
    except URLError as err:
        raise OSError(f"Could not reach Twilio SMS service: {err.reason}") from None


def send_customer_sms(to_phone, body, settings=None, http_fn=None):
    """Send an SMS to a customer using the shop's configured Twilio business number."""
    to_e164 = normalize_phone_e164(to_phone)
    tw = _twilio_config(settings)
    if not tw["sid"] or not tw["token"] or not tw["from_number"]:
        raise ValueError("Configure your Twilio Account SID, Auth Token, and business phone number in Settings before texting customers")
    if not _TWILIO_SID_RE.fullmatch(tw["sid"]):
        raise ValueError("Configured Twilio Account SID is invalid")
    from_e164 = normalize_phone_e164(tw["from_number"])
    msg_text = str(body or "").strip()
    if not msg_text:
        raise ValueError("SMS message body cannot be empty")
    if len(msg_text) > 1500:
        msg_text = msg_text[:1497] + "..."
    url = f"https://{_TWILIO_HOST}/2010-04-01/Accounts/{tw['sid']}/Messages.json"
    auth = base64.b64encode(f"{tw['sid']}:{tw['token']}".encode("utf-8")).decode("ascii")
    headers = {
        "Authorization": f"Basic {auth}",
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }
    form_bytes = urlencode({"To": to_e164, "From": from_e164, "Body": msg_text}).encode("utf-8")
    caller = http_fn or _twilio_http
    status, payload = caller(url, headers, form_bytes)
    if status < 200 or status >= 300:
        raise ValueError(f"Twilio SMS request failed with status {status}")
    return str((payload or {}).get("sid") or "sent")


def compose_quote_sms(ticket, settlement, settings=None, approval_url=None):
    """Build a concise quote text message with estimated total and optional approval link."""
    info = _sender_info(settings)
    num = f"ABD-{int(ticket['id']):06d}"
    customer = str(ticket["customer"] or "Customer").strip()
    parts = [
        f"{info['business']} — Estimate {num} for {customer}: {_money(settlement['total'])}."
    ]
    if approval_url:
        parts.append(f"Approve & sign online: {approval_url}")
    if info["phone"]:
        parts.append(f"Questions? Call {info['phone']}.")
    return " ".join(parts)
