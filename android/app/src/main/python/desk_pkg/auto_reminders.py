"""Proprietary Tomey General Company, LLC automated appointment & overdue invoice reminders."""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import customer_comms
import customer_payments
import payment_gateways
import trade_config

OVERDUE_MILESTONES = (7, 14, 30)

DDL = """
CREATE TABLE IF NOT EXISTS reminder_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK(kind IN ('appointment','overdue_invoice')),
    target_id INTEGER NOT NULL,
    milestone TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('email','sms')),
    recipient TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent',
    detail TEXT NOT NULL DEFAULT '',
    UNIQUE(kind, target_id, milestone)
);
CREATE INDEX IF NOT EXISTS idx_reminder_log_sent ON reminder_log(sent_at DESC);
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(con) -> None:
    con.executescript(DDL)


def _cfg(settings: dict | None = None) -> dict:
    if settings is not None:
        return dict(settings)
    try:
        import office_settings
        return office_settings.existing()
    except Exception:
        return {}


def appt_reminders_enabled(settings: dict | None = None) -> bool:
    c = _cfg(settings)
    return str(c.get("EL_GRANDE_AUTO_APPT_REMINDERS") or os.environ.get("EL_GRANDE_AUTO_APPT_REMINDERS") or "0").strip() == "1"


def overdue_reminders_enabled(settings: dict | None = None) -> bool:
    c = _cfg(settings)
    return str(c.get("EL_GRANDE_AUTO_OVERDUE_REMINDERS") or os.environ.get("EL_GRANDE_AUTO_OVERDUE_REMINDERS") or "0").strip() == "1"


def _already_sent(con, kind: str, target_id: int, milestone: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM reminder_log WHERE kind = ? AND target_id = ? AND milestone = ?",
        (kind, int(target_id), milestone),
    ).fetchone()
    return row is not None


def _record_sent(con, kind: str, target_id: int, milestone: str, channel: str, recipient: str, detail: str = "") -> None:
    con.execute(
        """INSERT OR IGNORE INTO reminder_log (kind, target_id, milestone, channel, recipient, sent_at, status, detail)
           VALUES (?, ?, ?, ?, ?, ?, 'sent', ?)""",
        (kind, int(target_id), milestone, channel, recipient, utc(), detail[:240]),
    )


def compose_appointment_email(ticket, appt_date: str, appt_time: str, settings: dict | None = None) -> tuple[str, str]:
    info = customer_comms._sender_info(settings)
    customer = str(ticket["customer"] or "there").strip()
    machine = str(ticket["machine"] or ticket["service"] or "your service").strip()
    subject = f"Appointment reminder for {appt_date} at {appt_time} — {info['business']}"
    lines = [
        f"Hello {customer},",
        "",
        f"This is a friendly reminder of your upcoming appointment with {info['business']}:",
        f"  Date: {appt_date}",
        f"  Time: {appt_time}",
        f"  Job / Equipment: {machine}",
    ]
    if str(ticket["location"] or "").strip():
        lines.append(f"  Location: {ticket['location']}")
    lines.extend([
        "",
        "If you need to reschedule or have any questions, please reply or call us.",
        "",
        customer_comms._contact_footer(info),
    ])
    return subject, "\n".join(lines)


def compose_appointment_sms(ticket, appt_date: str, appt_time: str, settings: dict | None = None) -> str:
    info = customer_comms._sender_info(settings)
    customer = str(ticket["customer"] or "Customer").strip()
    parts = [
        f"Reminder from {info['business']}: Hi {customer}, you're scheduled for {appt_date} at {appt_time}."
    ]
    if info["phone"]:
        parts.append(f"Need to reschedule? Call {info['phone']}.")
    return " ".join(parts)


def run_appointment_reminders(
    con,
    *,
    today_date: date | None = None,
    settings: dict | None = None,
    email_fn=None,
    sms_fn=None,
) -> dict:
    """Send 24-hour ahead reminders for tomorrow's scheduled appointments (Email or Twilio SMS fallback)."""
    init(con)
    cfg = _cfg(settings)
    base_today = today_date or date.today()
    tomorrow = (base_today + timedelta(days=1)).isoformat()

    rows = con.execute(
        """SELECT a.ticket_id, a.appointment_date, a.appointment_time, t.*
           FROM job_appointments a
           JOIN tickets t ON t.id = a.ticket_id
           WHERE a.appointment_date = ?
             AND t.finalized_at IS NULL
             AND t.status IN ('new','estimating','quoted','approved','in_progress')
           ORDER BY a.appointment_time ASC, a.ticket_id ASC""",
        (tomorrow,),
    ).fetchall()

    sent = []
    errors = []
    mail_sender = email_fn or customer_comms.send_customer_email
    sms_sender = sms_fn or customer_comms.send_customer_sms
    can_email = bool(customer_comms._sender_info(cfg)["user"] and customer_comms._sender_info(cfg)["password"]) or email_fn is not None
    can_sms = customer_comms.sms_ready(cfg) or sms_fn is not None

    for row in rows:
        tid = int(row["ticket_id"])
        milestone = f"appt_24h:{row['appointment_date']}"
        if _already_sent(con, "appointment", tid, milestone):
            continue
        email_addr = str(row["customer_email"] or "").strip() if "customer_email" in row.keys() else ""
        phone_raw = str(row["phone"] or "").strip()
        if email_addr and can_email:
            try:
                subj, body = compose_appointment_email(row, row["appointment_date"], row["appointment_time"], settings=cfg)
                mail_sender(email_addr, subj, body, settings=cfg)
                _record_sent(con, "appointment", tid, milestone, "email", email_addr, subj)
                sent.append({"ticket_id": tid, "channel": "email", "recipient": email_addr, "milestone": milestone})
            except Exception as exc:
                errors.append(f"Ticket #{tid} appt email: {exc}")
        elif phone_raw and can_sms:
            try:
                to_e164 = customer_comms.normalize_phone_e164(phone_raw)
                body = compose_appointment_sms(row, row["appointment_date"], row["appointment_time"], settings=cfg)
                sms_sender(to_e164, body, settings=cfg)
                _record_sent(con, "appointment", tid, milestone, "sms", to_e164, "24h appointment reminder")
                sent.append({"ticket_id": tid, "channel": "sms", "recipient": to_e164, "milestone": milestone})
            except Exception as exc:
                errors.append(f"Ticket #{tid} appt SMS: {exc}")

    return {"sent": sent, "errors": errors}


def run_overdue_invoice_reminders(
    con,
    *,
    today_date: date | None = None,
    settings: dict | None = None,
    email_fn=None,
    sms_fn=None,
) -> dict:
    """Send polite 7 / 14 / 30-day overdue payment reminders for unpaid finalized invoices."""
    init(con)
    cfg = _cfg(settings)
    base_today = today_date or date.today()

    rows = con.execute(
        """SELECT * FROM tickets
           WHERE finalized_at IS NOT NULL
             AND status NOT IN ('paid', 'cancelled')
           ORDER BY id ASC"""
    ).fetchall()

    sent = []
    errors = []
    mail_sender = email_fn or customer_comms.send_customer_email
    sms_sender = sms_fn or customer_comms.send_customer_sms
    can_email = bool(customer_comms._sender_info(cfg)["user"] and customer_comms._sender_info(cfg)["password"]) or email_fn is not None
    can_sms = customer_comms.sms_ready(cfg) or sms_fn is not None

    for ticket in rows:
        tid = int(ticket["id"])
        bal = customer_payments.balance(con, tid)
        if bal["due"] <= Decimal("0"):
            continue
        fin_str = str(ticket["finalized_at"] or "")[:10]
        try:
            fin_date = date.fromisoformat(fin_str)
        except ValueError:
            continue
        age_days = (base_today - fin_date).days
        # Pick the highest reached milestone not yet sent
        due_milestones = [d for d in OVERDUE_MILESTONES if age_days >= d]
        if not due_milestones:
            continue
        target_days = max(due_milestones)
        milestone = f"overdue_{target_days}d"
        if _already_sent(con, "overdue_invoice", tid, milestone):
            continue

        # Attach existing pending live checkout link (or create one if gateway configured)
        gw_url, gw_label = None, None
        try:
            existing_co = payment_gateways.latest_checkout(con, "ticket", tid)
            if (not existing_co or existing_co["status"] != "pending") and payment_gateways.configured_providers(cfg)["any_ready"]:
                existing_co = payment_gateways.create_ticket_checkout(con, tid, settings=cfg)
            if existing_co and existing_co["status"] == "pending":
                gw_url = existing_co["checkout_url"]
                gw_label = f"Pay online via {payment_gateways.PROVIDER_LABELS.get(existing_co['provider'], existing_co['provider'])}"
        except Exception:
            pass

        email_addr = str(ticket["customer_email"] or "").strip() if "customer_email" in ticket.keys() else ""
        phone_raw = str(ticket["phone"] or "").strip()
        if email_addr and can_email:
            try:
                subj, body = customer_comms.compose_reminder(
                    ticket, bal, settings=cfg, checkout_url=gw_url, checkout_label=gw_label
                )
                mail_sender(email_addr, subj, body, settings=cfg)
                _record_sent(con, "overdue_invoice", tid, milestone, "email", email_addr, subj)
                con.execute("UPDATE tickets SET reminder_sent_at=?, updated_at=? WHERE id=?", (utc(), utc(), tid))
                sent.append({"ticket_id": tid, "channel": "email", "recipient": email_addr, "milestone": milestone})
            except Exception as exc:
                errors.append(f"Ticket #{tid} overdue email: {exc}")
        elif phone_raw and can_sms:
            try:
                to_e164 = customer_comms.normalize_phone_e164(phone_raw)
                body = customer_comms.compose_reminder_sms(ticket, bal, settings=cfg, checkout_url=gw_url)
                sms_sender(to_e164, body, settings=cfg)
                _record_sent(con, "overdue_invoice", tid, milestone, "sms", to_e164, f"{target_days}d overdue reminder")
                con.execute("UPDATE tickets SET reminder_sent_at=?, updated_at=? WHERE id=?", (utc(), utc(), tid))
                sent.append({"ticket_id": tid, "channel": "sms", "recipient": to_e164, "milestone": milestone})
            except Exception as exc:
                errors.append(f"Ticket #{tid} overdue SMS: {exc}")

    return {"sent": sent, "errors": errors}


def run_all_due(
    con,
    *,
    today_date: date | None = None,
    settings: dict | None = None,
    email_fn=None,
    sms_fn=None,
    force: bool = False,
) -> dict:
    """Run both appointment and overdue invoice reminders according to settings (or forced)."""
    cfg = _cfg(settings)
    appt_res = {"sent": [], "errors": []}
    over_res = {"sent": [], "errors": []}
    if force or appt_reminders_enabled(cfg):
        appt_res = run_appointment_reminders(con, today_date=today_date, settings=cfg, email_fn=email_fn, sms_fn=sms_fn)
    if force or overdue_reminders_enabled(cfg):
        over_res = run_overdue_invoice_reminders(con, today_date=today_date, settings=cfg, email_fn=email_fn, sms_fn=sms_fn)
    return {
        "appointments_sent": appt_res["sent"],
        "overdue_sent": over_res["sent"],
        "errors": appt_res["errors"] + over_res["errors"],
    }


def recent_reminders(con, limit: int = 40) -> list[dict]:
    init(con)
    rows = con.execute("SELECT * FROM reminder_log ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]
