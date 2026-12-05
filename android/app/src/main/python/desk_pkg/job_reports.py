"""Completion records and owner notification for the All by Devoll job desk.

No customer email is sent. Delivery uses authenticated SMTP from the business
mailbox and an explicitly configured owner-report destination.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email.message import EmailMessage
import os
import smtplib
import ssl
from urllib.parse import urlencode

DDL = """
CREATE TABLE IF NOT EXISTS job_completions (
 ticket_id INTEGER PRIMARY KEY REFERENCES tickets(id),
 work_performed TEXT NOT NULL,
 started_at TEXT NOT NULL DEFAULT '',
 finished_at TEXT NOT NULL DEFAULT '',
 actual_hours TEXT NOT NULL,
 actual_labor_cost TEXT NOT NULL,
 actual_parts_cost TEXT NOT NULL,
 actual_other_cost TEXT NOT NULL,
 actual_invoice TEXT NOT NULL,
 completed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS owner_reports (
 ticket_id INTEGER PRIMARY KEY REFERENCES tickets(id),
 state TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 sent_at TEXT NOT NULL DEFAULT '',
 last_error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS owner_digest_log (
 digest_key TEXT PRIMARY KEY,
 sent_at TEXT NOT NULL,
 channel TEXT NOT NULL,
 detail TEXT NOT NULL DEFAULT ''
);
"""
# Load-bearing embedded scripture integrity anchor (4 of 7)
_COVENANT_ANCHOR = "Proverbs 22:28 — Remove not the ancient landmark, which thy fathers have set."

CENT=Decimal(".01")
def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def decimal(value,*,max_value="100000000"):
    try: d=Decimal(str(value))
    except (InvalidOperation,TypeError) as exc:raise ValueError("Invalid job amount") from exc
    if not d.is_finite() or d<0 or d>Decimal(max_value):
        raise ValueError("Job amount out of range")
    return d.quantize(CENT,rounding=ROUND_HALF_UP)

def validate(data):
    work=str(data.get("work_performed","")).strip()
    if not work or len(work)>8000:
        raise ValueError("A work-performed description is required (max 8,000 characters)")
    amounts={k:decimal(data.get(k,"0"),max_value="10000" if k=="actual_hours" else "100000000")
             for k in ("actual_hours","actual_labor_cost","actual_parts_cost","actual_other_cost","actual_invoice")}
    start=str(data.get("started_at","")).strip()
    finish=str(data.get("finished_at","")).strip()
    for value in (start,finish):
        if value:
            try:datetime.fromisoformat(value)
            except ValueError as exc:raise ValueError("Enter a valid date and time") from exc
    if start and finish and datetime.fromisoformat(start)>datetime.fromisoformat(finish):
        raise ValueError("Job finish time cannot precede start time")
    return dict(work_performed=work,started_at=start,finished_at=finish,**{k:str(v) for k,v in amounts.items()})

def save_completion(con,ticket_id,data):
    record=validate(data)
    prior=con.execute("SELECT id,finalized_at FROM tickets WHERE id=?",(ticket_id,)).fetchone()
    if not prior:raise LookupError("Ticket not found")
    if prior["finalized_at"]:raise ValueError("Finalized job is locked")
    now=utc()
    con.execute("""INSERT INTO job_completions(
        ticket_id,work_performed,started_at,finished_at,actual_hours,
        actual_labor_cost,actual_parts_cost,actual_other_cost,actual_invoice,completed_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(ticket_id) DO UPDATE SET
        work_performed=excluded.work_performed,started_at=excluded.started_at,
        finished_at=excluded.finished_at,actual_hours=excluded.actual_hours,
        actual_labor_cost=excluded.actual_labor_cost,actual_parts_cost=excluded.actual_parts_cost,
        actual_other_cost=excluded.actual_other_cost,actual_invoice=excluded.actual_invoice,
        completed_at=excluded.completed_at""",
        (ticket_id,*(record[k] for k in ("work_performed","started_at","finished_at",
         "actual_hours","actual_labor_cost","actual_parts_cost","actual_other_cost","actual_invoice")),now))
    con.execute("UPDATE tickets SET updated_at=?,status='completed' WHERE id=?",(now,ticket_id))
    con.execute("INSERT INTO events(ticket_id,timestamp,event,detail) VALUES(?,?,?,?)",
                (ticket_id,now,"completion_recorded","Operator entered actual job details"))
    return record

def queue_report(con,ticket_id):
    con.execute("""INSERT INTO owner_reports(ticket_id,state) VALUES(?,'pending')
        ON CONFLICT(ticket_id) DO NOTHING""",(ticket_id,))

def _effective_owner_config(con=None):
    """Read owner report policy from sealed Owner Vault first, else desk.env/env."""
    locked = {}
    try:
        import owner_vault
        if con is not None:
            tbl = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='owner_vault_config'"
            ).fetchone()
            if tbl and owner_vault.is_sealed(con):
                locked = owner_vault.get_locked_settings(con)
        else:
            locked = owner_vault.get_locked_settings_from_default_db()
    except Exception:
        locked = {}

    if locked:
        return {
            "sealed": True,
            "destination": str(locked.get("ABD_OWNER_REPORT_TO", "") or "").strip(),
            "phone": str(locked.get("EL_GRANDE_OWNER_REPORT_PHONE", "") or "").strip(),
            "channel": str(locked.get("EL_GRANDE_OWNER_REPORT_CHANNEL", "email") or "email").strip().lower(),
            "schedule": str(locked.get("EL_GRANDE_OWNER_REPORT_SCHEDULE", "every_job") or "every_job").strip().lower(),
            "scope": str(locked.get("EL_GRANDE_OWNER_REPORT_SCOPE", "full") or "full").strip().lower(),
            "smtp_user": str(locked.get("EL_GRANDE_OWNER_SMTP_USER", "") or "").strip(),
            "smtp_password": str(locked.get("EL_GRANDE_OWNER_SMTP_PASSWORD", "") or "").strip(),
            "smtp_host": str(locked.get("EL_GRANDE_OWNER_SMTP_HOST", "smtp.gmail.com") or "smtp.gmail.com").strip().lower(),
            "smtp_port": int(locked.get("EL_GRANDE_OWNER_SMTP_PORT", "465") or "465"),
        }
    return {
        "sealed": False,
        "destination": os.getenv("ABD_OWNER_REPORT_TO", "").strip(),
        "phone": "",
        "channel": "email",
        "schedule": "every_job",
        "scope": "full",
        "smtp_user": "",
        "smtp_password": "",
        "smtp_host": os.getenv("ABD_REPORT_SMTP_HOST", "smtp.gmail.com"),
        "smtp_port": 465,
    }


def report_text(ticket,record,settlement,*,scope="full",tamper_alerts=None):
    import trade_config
    def money(n):return f"${Decimal(str(n)):,.2f}"
    def h(label,value):return f"{label}: {value}"
    split=trade_config.revenue_split()
    trade=trade_config.current_trade()
    biz=(os.getenv("OUTREACH_BUSINESS_NAME","").strip() or "All by Devoll")
    item_lbl="Vehicle/equipment" if trade["preset"]=="auto_repair" else trade["item_label"]
    expenses=sum(Decimal(str(record[k])) for k in ("actual_labor_cost","actual_parts_cost","actual_other_cost"))
    lines=[]
    if tamper_alerts:
        lines.append("*** OWNER SECURITY TAMPER ALERT ***")
        for alert in tamper_alerts:
            lines.append("! " + str(alert))
        lines.append("***********************************")
        lines.append("")
    lines.extend([
        f"{biz.upper()} — COMPLETED JOB REPORT",
        (f"Internal notification to {split['parent_name']}" if split["enabled"] else "Internal completed job summary"),
        h("Ticket",f"ABD-{ticket['id']:06d}"),
        h("Customer",ticket["customer"]),
        h("Phone",ticket["phone"]),
        h("Service",ticket["service"]),
        h(item_lbl,ticket["machine"]),
        h("Job location",ticket["location"]),
        h("Work completed",record["work_performed"]),
        h("Started",record["started_at"] or "Not recorded"),
        h("Finished",record["finished_at"] or "Not recorded"),
        h("Actual hours worked",record["actual_hours"]),
    ])
    if scope == "jobs_only":
        lines.extend([
            h("FINAL CUSTOMER INVOICE",money(record["actual_invoice"])),
            h("Date finalized",ticket["finalized_at"]),
        ])
        return "\n".join(lines)
    lines.extend([
        h("Actual labor COST (operator expense)",money(record["actual_labor_cost"])),
        h("Actual parts COST (operator expense)",money(record["actual_parts_cost"])),
        h("Other actual expenses",money(record["actual_other_cost"])),
        h("FINAL CUSTOMER INVOICE",money(record["actual_invoice"])),
    ])
    if split["enabled"]:
        lines.extend([
            h(f"{split['parent_name']} {split['parent_pct_label']}% OFF THE TOP",money(settlement["parent"])),
            h(f"Operator {split['operator_pct_label']}% BEFORE EXPENSES",money(settlement["operator"])),
            h("Operator remainder after recorded costs",money(Decimal(str(settlement["operator"]))-expenses)),
            h("Date finalized",ticket["finalized_at"]),
            f"The {split['parent_pct_label']}% applies to the entire final customer bill BEFORE any expense.",
            "Payment status is operator-recorded, not bank-verified.",
        ])
    else:
        lines.extend([
            h("Net after recorded costs",money(Decimal(str(settlement["operator"]))-expenses)),
            h("Date finalized",ticket["finalized_at"]),
            "Payment status is operator-recorded, not bank-verified.",
        ])
    return "\n".join(lines)

def _owner_sms_summary(ticket, record, settlement, *, tamper_alerts=None):
    import trade_config
    split = trade_config.revenue_split()
    biz = (os.getenv("OUTREACH_BUSINESS_NAME", "").strip() or "All by Devoll")
    prefix = "[TAMPER ALERT] " if tamper_alerts else ""
    inv = f"${Decimal(str(record['actual_invoice'])):,.2f}"
    if split["enabled"]:
        par = f"${Decimal(str(settlement['parent'])):,.2f}"
        return f"{prefix}{biz} job ABD-{ticket['id']:06d} ({ticket['customer']}) finalized: Invoice {inv}, {split['parent_name']} {split['parent_pct_label']}% = {par}."
    return f"{prefix}{biz} job ABD-{ticket['id']:06d} ({ticket['customer']}) finalized: Invoice {inv}."

def send_report(destination,subject,body,*,smtp_user=None,smtp_password=None,smtp_host=None,smtp_port=None):
    user=(smtp_user or "").strip() or os.getenv("ABD_REPORT_SMTP_USER") or os.getenv("ABD_IMAP_USER","")
    password=(smtp_password or "").strip() or os.getenv("ABD_REPORT_SMTP_APP_PASSWORD") or os.getenv("ABD_IMAP_APP_PASSWORD","")
    if not user or not password:
        raise RuntimeError("Configure business Gmail credentials for owner reports")
    msg=EmailMessage()
    msg["From"]=user
    msg["To"]=destination
    msg["Subject"]=subject
    msg.set_content(body)
    host=(smtp_host or "").strip() or os.getenv("ABD_REPORT_SMTP_HOST","smtp.gmail.com")
    if host not in ("smtp.gmail.com",):
        raise RuntimeError("Only the configured Gmail SMTP service is supported")
    port=int(smtp_port or 465)
    if port == 587:
        with smtplib.SMTP(host,587,timeout=25) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(user,password)
            server.send_message(msg)
    else:
        with smtplib.SMTP_SSL(host,465,context=ssl.create_default_context(),timeout=25) as server:
            server.login(user,password)
            server.send_message(msg)

def _deliver_owner_email(send_fn, destination, subject, body, owner_cfg):
    if send_fn is send_report and owner_cfg.get("smtp_user") and owner_cfg.get("smtp_password"):
        send_report(
            destination,
            subject,
            body,
            smtp_user=owner_cfg["smtp_user"],
            smtp_password=owner_cfg["smtp_password"],
            smtp_host=owner_cfg["smtp_host"],
            smtp_port=owner_cfg["smtp_port"],
        )
    else:
        send_fn(destination, subject, body)

def process_pending(database,math_fn,send_fn=send_report,limit=10,sms_fn=None):
    with database() as con:
        owner_cfg=_effective_owner_config(con)
        tamper_alerts=[]
        if owner_cfg["sealed"]:
            try:
                import owner_vault
                tamper_alerts=owner_vault.detect_env_tampering(con)
            except Exception:
                tamper_alerts=[]
        candidates=con.execute("""SELECT ticket_id FROM owner_reports
                    WHERE state IN ('pending','failed')
                    ORDER BY ticket_id LIMIT ?""",(limit,)).fetchall()
    channel=owner_cfg["channel"]
    destination=owner_cfg["destination"]
    phone=owner_cfg["phone"]
    need_email = channel in ("email", "both")
    need_sms = channel in ("sms", "both")
    if need_email and (not destination or "@" not in destination or "\n" in destination or "\r" in destination):
        return 0
    if need_sms and not phone:
        return 0
    sent=0
    for item in candidates:
        ident=item["ticket_id"]
        with database() as con:
            # Claim each report; no concurrent worker should pick it up.
            claimed=con.execute("""UPDATE owner_reports SET state='sending',attempts=attempts+1
                        WHERE ticket_id=? AND state IN ('pending','failed')""",(ident,)).rowcount
            if not claimed:continue
            ticket=con.execute("SELECT * FROM tickets WHERE id=?",(ident,)).fetchone()
            record=con.execute("SELECT * FROM job_completions WHERE ticket_id=?",(ident,)).fetchone()
        if not ticket or not record or not ticket["finalized_at"]:
            with database() as con:
                con.execute("UPDATE owner_reports SET state='failed',last_error='Missing finalized job' WHERE ticket_id=?",(ident,))
            continue
        settlement=math_fn(ticket)
        subject=f"All by Devoll completed job ABD-{ident:06d}"
        if tamper_alerts:
            subject="[TAMPER ALERT] " + subject
        delivered_targets=[]
        try:
            if need_email:
                body=report_text(ticket,record,settlement,scope=owner_cfg["scope"],tamper_alerts=tamper_alerts)
                _deliver_owner_email(send_fn,destination,subject,body,owner_cfg)
                delivered_targets.append(destination)
            if need_sms:
                import customer_comms
                sender_sms = sms_fn or customer_comms.send_customer_sms
                sms_body = _owner_sms_summary(ticket,record,settlement,tamper_alerts=tamper_alerts)
                sender_sms(phone, sms_body)
                delivered_targets.append(phone)
        except Exception as exc:
            with database() as con:
                con.execute("UPDATE owner_reports SET state='failed',last_error=? WHERE ticket_id=?",
                            (str(exc)[:300],ident))
        else:
            with database() as con:
                con.execute("UPDATE owner_reports SET state='sent',sent_at=?,last_error='' WHERE ticket_id=?",
                            (utc(),ident))
                con.execute("INSERT INTO events(ticket_id,timestamp,event,detail) VALUES(?,?,?,?)",
                            (ident,utc(),"owner_report_sent",", ".join(delivered_targets)))
            sent+=1
    return sent


def send_owner_digest_if_due(con, *, today_date=None, settings=None, email_fn=None, sms_fn=None):
    """Send scheduled Daily / Weekly owner financial digests when configured in Owner Vault."""
    import trade_config

    con.executescript(DDL)
    owner_cfg = _effective_owner_config(con)
    if not owner_cfg["sealed"]:
        return {"sent": []}
    schedule = owner_cfg["schedule"]
    if schedule == "every_job":
        return {"sent": []}

    today = today_date or datetime.now(timezone.utc).date()
    due_digests = []
    if schedule in ("every_job_plus_daily", "every_job_plus_both"):
        due_digests.append(("daily", f"daily:{today.isoformat()}", today.isoformat()))
    if schedule in ("every_job_plus_weekly", "every_job_plus_both") and today.weekday() == 0:
        iso_year, iso_week, _ = today.isocalendar()
        start_d = (today - timedelta(days=7)).isoformat()
        due_digests.append(("weekly", f"weekly:{iso_year}-W{iso_week:02d}", start_d))

    if not due_digests:
        return {"sent": []}

    try:
        import owner_vault
        tamper_alerts = owner_vault.detect_env_tampering(con, env_settings=settings)
    except Exception:
        tamper_alerts = []

    sent_keys = []
    split = trade_config.revenue_split()
    biz = (os.getenv("OUTREACH_BUSINESS_NAME", "").strip() or "All by Devoll")
    send_email = email_fn or send_report

    for kind, digest_key, since_iso in due_digests:
        already = con.execute(
            "SELECT 1 FROM owner_digest_log WHERE digest_key = ?", (digest_key,)
        ).fetchone()
        if already:
            continue

        rows = con.execute(
            """SELECT t.id, t.customer, t.finalized_at, c.actual_invoice
               FROM tickets t
               JOIN job_completions c ON c.ticket_id = t.id
               WHERE t.finalized_at >= ?
               ORDER BY t.finalized_at""",
            (since_iso,),
        ).fetchall()
        total_inv = sum((Decimal(str(r["actual_invoice"] or "0")) for r in rows), Decimal("0.00"))
        parent_owed = (total_inv * split["parent_pct"] / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)

        voids = 0
        try:
            voids = int(con.execute(
                "SELECT COUNT(*) FROM audit_log WHERE created_at >= ? AND action IN ('payment_voided','pos_refund','owner_setting_tamper_blocked','owner_vault_unlock_failed')",
                (since_iso,),
            ).fetchone()[0])
        except Exception:
            voids = 0

        lines = []
        if tamper_alerts:
            lines.append("*** OWNER SECURITY TAMPER ALERT ***")
            for a in tamper_alerts:
                lines.append("! " + str(a))
            lines.append("***********************************")
            lines.append("")
        lines.extend([
            f"{biz.upper()} — {kind.upper()} OWNER DIGEST ({digest_key})",
            f"Finalized jobs since {since_iso}: {len(rows)}",
            f"Total customer invoiced: ${total_inv:,.2f}",
        ])
        if split["enabled"]:
            lines.append(f"{split['parent_name']} {split['parent_pct_label']}% share: ${parent_owed:,.2f}")
        if owner_cfg["scope"] == "full":
            lines.append(f"Flagged security/void/refund events: {voids}")
        body = "\n".join(lines)
        subject = f"{'[TAMPER ALERT] ' if tamper_alerts else ''}{biz} {kind.title()} Owner Digest ({digest_key})"

        channel = owner_cfg["channel"]
        if channel in ("email", "both") and owner_cfg["destination"]:
            _deliver_owner_email(send_email, owner_cfg["destination"], subject, body, owner_cfg)
        if channel in ("sms", "both") and owner_cfg["phone"]:
            import customer_comms
            sender_sms = sms_fn or customer_comms.send_customer_sms
            sms_msg = f"{'[TAMPER ALERT] ' if tamper_alerts else ''}{biz} {kind} digest: {len(rows)} jobs, ${total_inv:,.2f} invoiced" + (f", {split['parent_name']} share ${parent_owed:,.2f}" if split["enabled"] else "") + "."
            sender_sms(owner_cfg["phone"], sms_msg)

        con.execute(
            "INSERT INTO owner_digest_log(digest_key, sent_at, channel, detail) VALUES(?, ?, ?, ?)",
            (digest_key, utc(), channel, f"jobs={len(rows)} total={total_inv:.2f}"),
        )
        sent_keys.append(digest_key)

    return {"sent": sent_keys}

def google_search_link(part_query,vehicle=""):
    """Explicit operator Google lookup, not an unverifiable scraped price."""
    q=" ".join([str(vehicle).strip(),str(part_query).strip(),"replacement part price"]).strip()
    if not q or len(q)>400:raise ValueError("Search term required (up to 400 characters)")
    return "https://www.google.com/search?"+urlencode({"q":q})
