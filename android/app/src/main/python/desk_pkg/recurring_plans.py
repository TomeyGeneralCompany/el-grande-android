"""Proprietary Tomey General Company, LLC recurring service agreements & repeat job scheduler."""
from __future__ import annotations

import calendar
import html
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import customer_comms

FREQUENCIES = {
    "weekly": "Weekly",
    "biweekly": "Every 2 Weeks",
    "monthly": "Monthly",
    "quarterly": "Quarterly (Every 3 Months)",
    "semiannual": "Every 6 Months",
    "annual": "Annual",
}

DDL = """
CREATE TABLE IF NOT EXISTS recurring_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_name TEXT NOT NULL,
    customer TEXT NOT NULL,
    customer_email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    service TEXT NOT NULL DEFAULT '',
    machine TEXT NOT NULL DEFAULT '',
    problem TEXT NOT NULL DEFAULT '',
    frequency TEXT NOT NULL CHECK(frequency IN ('weekly','biweekly','monthly','quarterly','semiannual','annual')),
    next_run_date TEXT NOT NULL,
    appointment_time TEXT NOT NULL DEFAULT '',
    labor_hours TEXT NOT NULL DEFAULT '0',
    labor_rate TEXT NOT NULL DEFAULT '0',
    parts_charge TEXT NOT NULL DEFAULT '0',
    travel_charge TEXT NOT NULL DEFAULT '0',
    extra_charge TEXT NOT NULL DEFAULT '0',
    active INTEGER NOT NULL DEFAULT 1,
    last_run_at TEXT NOT NULL DEFAULT '',
    last_ticket_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recurring_plans_due ON recurring_plans(active, next_run_date);
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(con) -> None:
    con.executescript(DDL)


def auto_recurring_enabled(settings: dict | None = None) -> bool:
    if settings is None:
        try:
            import office_settings
            settings = office_settings.existing()
        except Exception:
            settings = {}
    return str(settings.get("EL_GRANDE_AUTO_RECURRING_ENABLED") or os.environ.get("EL_GRANDE_AUTO_RECURRING_ENABLED") or "0").strip() == "1"


def _add_months(d: date, months: int) -> date:
    m0 = (d.month - 1) + months
    year = d.year + m0 // 12
    month = (m0 % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def advance_date(run_date: date, frequency: str) -> date:
    if frequency == "weekly":
        return run_date + timedelta(days=7)
    if frequency == "biweekly":
        return run_date + timedelta(days=14)
    if frequency == "monthly":
        return _add_months(run_date, 1)
    if frequency == "quarterly":
        return _add_months(run_date, 3)
    if frequency == "semiannual":
        return _add_months(run_date, 6)
    if frequency == "annual":
        return _add_months(run_date, 12)
    raise ValueError(f"Unsupported frequency: {frequency}")


def _clean_money_str(raw, label: str) -> str:
    txt = str(raw or "0").strip() or "0"
    try:
        val = Decimal(txt)
    except Exception:
        raise ValueError(f"Enter a valid number for {label}.")
    if not val.is_finite() or val < 0 or val > Decimal("1000000"):
        raise ValueError(f"{label} must be between 0 and 1,000,000.")
    return f"{val.quantize(Decimal('0.01'))}"


def _clean_date_str(raw: str) -> str:
    txt = str(raw or "").strip()
    try:
        return date.fromisoformat(txt).isoformat()
    except ValueError:
        raise ValueError("Enter a valid YYYY-MM-DD next service date.")


def save_plan(con, data: dict) -> int:
    init(con)
    plan_name = str(data.get("plan_name") or "").strip()[:120]
    customer = str(data.get("customer") or "").strip()[:120]
    if not plan_name or not customer:
        raise ValueError("Enter both a plan name and a customer name.")
    email_raw = str(data.get("customer_email") or "").strip()
    email = customer_comms.validate_email(email_raw) if email_raw else ""
    phone = str(data.get("phone") or "").strip()[:40]
    location = str(data.get("location") or "").strip()[:160]
    service = str(data.get("service") or "").strip()[:120]
    machine = str(data.get("machine") or "").strip()[:120]
    problem = str(data.get("problem") or plan_name).strip()[:400]
    freq = str(data.get("frequency") or "monthly").strip().lower()
    if freq not in FREQUENCIES:
        raise ValueError("Choose a valid billing/service frequency.")
    next_run = _clean_date_str(data.get("next_run_date") or date.today().isoformat())
    appt_time = str(data.get("appointment_time") or "").strip()[:5]
    if appt_time and (len(appt_time) != 5 or appt_time[2] != ":"):
        raise ValueError("Appointment time must be HH:MM (or left blank).")
    labor_hours = _clean_money_str(data.get("labor_hours", "0"), "labor hours")
    labor_rate = _clean_money_str(data.get("labor_rate", "0"), "labor rate")
    parts_charge = _clean_money_str(data.get("parts_charge", "0"), "parts charge")
    travel_charge = _clean_money_str(data.get("travel_charge", "0"), "travel charge")
    extra_charge = _clean_money_str(data.get("extra_charge", "0"), "extra charge")
    active = 1 if str(data.get("active", "1")).strip() in ("1", "true", "on", "yes") else 0
    now = utc()

    plan_id = int(data.get("id") or 0)
    if plan_id > 0:
        cur = con.execute(
            """UPDATE recurring_plans SET
                   plan_name=?, customer=?, customer_email=?, phone=?, location=?,
                   service=?, machine=?, problem=?, frequency=?, next_run_date=?, appointment_time=?,
                   labor_hours=?, labor_rate=?, parts_charge=?, travel_charge=?, extra_charge=?,
                   active=?, updated_at=?
               WHERE id=?""",
            (
                plan_name, customer, email, phone, location,
                service, machine, problem, freq, next_run, appt_time,
                labor_hours, labor_rate, parts_charge, travel_charge, extra_charge,
                active, now, plan_id,
            ),
        )
        if cur.rowcount == 0:
            raise LookupError("Recurring plan not found.")
        return plan_id

    cur = con.execute(
        """INSERT INTO recurring_plans (
               plan_name, customer, customer_email, phone, location,
               service, machine, problem, frequency, next_run_date, appointment_time,
               labor_hours, labor_rate, parts_charge, travel_charge, extra_charge,
               active, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            plan_name, customer, email, phone, location,
            service, machine, problem, freq, next_run, appt_time,
            labor_hours, labor_rate, parts_charge, travel_charge, extra_charge,
            active, now, now,
        ),
    )
    return int(cur.lastrowid)


def toggle_plan(con, plan_id: int, active: bool) -> None:
    init(con)
    cur = con.execute(
        "UPDATE recurring_plans SET active = ?, updated_at = ? WHERE id = ?",
        (1 if active else 0, utc(), int(plan_id)),
    )
    if cur.rowcount == 0:
        raise LookupError("Recurring plan not found.")


def list_plans(con) -> list[dict]:
    init(con)
    rows = con.execute("SELECT * FROM recurring_plans ORDER BY active DESC, next_run_date ASC, id ASC").fetchall()
    return [dict(r) for r in rows]


def _plan_estimated_total(plan: dict) -> Decimal:
    hours = Decimal(str(plan["labor_hours"] or "0"))
    rate = Decimal(str(plan["labor_rate"] or "0"))
    return (
        hours * rate
        + Decimal(str(plan["parts_charge"] or "0"))
        + Decimal(str(plan["travel_charge"] or "0"))
        + Decimal(str(plan["extra_charge"] or "0"))
    ).quantize(Decimal("0.01"))


def run_due_plans(con, *, today_date: date | None = None) -> dict:
    """Create scheduled job tickets for all active recurring plans with next_run_date <= today."""
    init(con)
    ref_today = today_date or date.today()
    today_iso = ref_today.isoformat()
    due_rows = con.execute(
        "SELECT * FROM recurring_plans WHERE active = 1 AND next_run_date <= ? ORDER BY next_run_date ASC, id ASC",
        (today_iso,),
    ).fetchall()

    created = []
    now = utc()
    for row in due_rows:
        plan = dict(row)
        run_d = date.fromisoformat(plan["next_run_date"])
        source_id = f"recurring:{plan['id']}:{run_d.isoformat()}"
        # Idempotency: if this exact plan+date already created a ticket, just advance next_run_date
        existing = con.execute("SELECT id FROM tickets WHERE source_id = ?", (source_id,)).fetchone()
        if existing:
            tid = int(existing["id"])
        else:
            cur = con.execute(
                """INSERT INTO tickets (
                       source_id, received_at, customer, customer_email, phone, location,
                       service, machine, mobility, problem, status,
                       labor_hours, labor_rate, parts_charge, travel_charge, extra_charge,
                       notes, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'approved', ?, ?, ?, ?, ?, ?, ?)""",
                (
                    source_id, now, plan["customer"], plan["customer_email"], plan["phone"], plan["location"],
                    plan["service"] or plan["plan_name"], plan["machine"], plan["problem"],
                    plan["labor_hours"], plan["labor_rate"], plan["parts_charge"], plan["travel_charge"],
                    plan["extra_charge"], f"Auto-generated from recurring service plan: {plan['plan_name']}", now,
                ),
            )
            tid = int(cur.lastrowid)
            con.execute(
                "INSERT INTO events (ticket_id, timestamp, event, detail) VALUES (?, ?, 'recurring_created', ?)",
                (tid, now, f"Plan #{plan['id']}: {plan['plan_name']}"),
            )
            if plan["appointment_time"]:
                try:
                    con.execute(
                        "INSERT OR IGNORE INTO job_appointments (ticket_id, appointment_date, appointment_time) VALUES (?, ?, ?)",
                        (tid, run_d.isoformat(), plan["appointment_time"]),
                    )
                except Exception:
                    pass
            created.append({"plan_id": int(plan["id"]), "ticket_id": tid, "run_date": run_d.isoformat()})

        next_d = advance_date(run_d, plan["frequency"])
        while next_d <= ref_today:
            next_d = advance_date(next_d, plan["frequency"])
        con.execute(
            "UPDATE recurring_plans SET next_run_date = ?, last_run_at = ?, last_ticket_id = ?, updated_at = ? WHERE id = ?",
            (next_d.isoformat(), now, tid, now, int(plan["id"])),
        )

    return {"created": created}


def render_page(con, *, status: str = "", settings: dict | None = None) -> str:
    import shop_ui
    esc = html.escape
    plans = list_plans(con)
    auto_on = auto_recurring_enabled(settings)
    banners = {
        "saved": "Recurring service plan saved.",
        "toggled": "Recurring plan status updated.",
        "ran-created": "Generated due recurring service job(s) and updated next service dates.",
        "ran-none": "Checked all active recurring plans — no plans are due today.",
    }
    notice = f'<div class="notice" style="margin-bottom:14px">{esc(banners[status])}</div>' if status in banners else ""

    freq_opts = "".join(f'<option value="{k}">{esc(v)}</option>' for k, v in FREQUENCIES.items())
    rows_html = []
    for p in plans:
        est = _plan_estimated_total(p)
        last_link = f"<a href='/ticket/{p['last_ticket_id']}'>#{p['last_ticket_id']}</a>" if p["last_ticket_id"] else "-"
        toggle_val = "0" if p["active"] else "1"
        toggle_lbl = "Pause" if p["active"] else "Resume"
        rows_html.append(
            f"<tr><td><strong>{esc(p['plan_name'])}</strong><div class='small muted'>{esc(p['service'] or p['machine'])}</div></td>"
            f"<td>{esc(p['customer'])}<div class='small muted'>{esc(p['customer_email'] or p['phone'])}</div></td>"
            f"<td>{esc(FREQUENCIES.get(p['frequency'], p['frequency']))}</td>"
            f"<td><strong>{esc(p['next_run_date'])}</strong>{' @ ' + esc(p['appointment_time']) if p['appointment_time'] else ''}</td>"
            f"<td>${est:,.2f}</td>"
            f"<td>{last_link}</td>"
            f"<td>{'Active' if p['active'] else 'Paused'}</td>"
            f"<td><form method='post' action='/recurring/{p['id']}/toggle'>"
            f"<input type='hidden' name='active' value='{toggle_val}'>"
            f"<button type='submit' class='action secondary'>{toggle_lbl}</button></form></td></tr>"
        )
    table = (
        "<table><thead><tr><th>Plan</th><th>Customer</th><th>Frequency</th><th>Next Service</th>"
        "<th>Est. Total</th><th>Last Job</th><th>Status</th><th>Action</th></tr></thead><tbody>"
        + ("".join(rows_html) if rows_html else "<tr><td colspan='8' class='small'>No recurring service plans yet. Add a commercial maintenance or repeat customer plan below.</td></tr>")
        + "</tbody></table>"
    )

    body = (
        '<div class="intro"><div><p class="eyebrow">REPEAT SERVICE &amp; MAINTENANCE CONTRACTS</p>'
        '<h1>Recurring Service Plans</h1>'
        f'<p class="muted">Automatic daily job creation: <strong>{"Enabled" if auto_on else "Manual run"}</strong> '
        '(<a href="/settings#automation-settings">Change in Settings</a>).</p></div>'
        '<form method="post" action="/recurring/run"><button type="submit">Generate Due Jobs Now</button></form></div>'
        + notice
        + '<section class="panel"><h2>Active &amp; Paused Service Plans</h2>' + table + '</section>'
        + '<section class="panel"><h2>Create Recurring Service Plan</h2>'
        + '<form method="post" action="/recurring/save"><div class="fields">'
        + '<label>Plan Name<input name="plan_name" type="text" required placeholder="Monthly Fleet PM Service"></label>'
        + '<label>Customer Name<input name="customer" type="text" required placeholder="Lakeside Landscaping LLC"></label>'
        + '<label>Customer Email (optional)<input name="customer_email" type="email" placeholder="billing@example.com"></label>'
        + '<label>Customer Phone (optional)<input name="phone" type="tel" placeholder="(231) 555-0100"></label>'
        + '<label>Service / Equipment<input name="machine" type="text" placeholder="3 Commercial Zero-Turn Mowers"></label>'
        + '<label>Location (optional)<input name="location" type="text" placeholder="Shop / On-site address"></label>'
        + '<label>Frequency<select name="frequency">' + freq_opts + '</select></label>'
        + f'<label>Next Service Date<input name="next_run_date" type="date" required value="{date.today().isoformat()}"></label>'
        + '<label>Default Calendar Time (optional)<input name="appointment_time" type="time"></label>'
        + '<label>Labor Hours<input name="labor_hours" type="number" step="0.01" min="0" value="1.00"></label>'
        + '<label>Labor Rate ($/hr)<input name="labor_rate" type="number" step="0.01" min="0" value="95.00"></label>'
        + '<label>Parts / Materials ($)<input name="parts_charge" type="number" step="0.01" min="0" value="0.00"></label>'
        + '<label>Travel / Call-out ($)<input name="travel_charge" type="number" step="0.01" min="0" value="0.00"></label>'
        + '<label>Extra / Contract Fee ($)<input name="extra_charge" type="number" step="0.01" min="0" value="0.00"></label>'
        + '</div><label>Work Scope / Checklist<textarea name="problem" rows="2" placeholder="Oil & filter change, blade sharpening, safety check"></textarea></label>'
        + '<div class="footactions"><button type="submit">Save Recurring Plan</button></div></form></section>'
    )
    return shop_ui.page_shell(body)
