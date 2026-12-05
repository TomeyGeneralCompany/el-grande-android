"""Live El Grande dashboard panels; all figures originate in local shop records."""
import html
import os
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from zoneinfo import ZoneInfo

import bank_ledger
import job_calendar
import trade_config


def e(x):return html.escape(str(x if x is not None else ""),quote=True)
def money(value):return "$"+format(Decimal(value),",.2f")
def local_day(value):
    try:
        dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        if dt.tzinfo:
            try:
                dt=dt.astimezone(ZoneInfo("America/Detroit"))
            except Exception:
                dt=dt.astimezone()
        return dt.date()
    except (ValueError,TypeError):return None
def pair_rows(rows):
    return '<div class="overview-rows overview-money-grid">'+''.join(
       '<strong>'+e(a)+'</strong><span class="overview-money">'+e(b)+'</span>'
       for a,b in rows)+'</div>'


def _attention_html(con, today, unpaid_rows):
    """Build the 'Needs Attention Today' action checklist."""
    cols={r[1] for r in con.execute("PRAGMA table_info(tickets)").fetchall()}
    has_email="customer_email" in cols
    has_quote_ts="quote_sent_at" in cols
    email_col="customer_email" if has_email else "'' AS customer_email"
    quote_col="quote_sent_at" if has_quote_ts else "'' AS quote_sent_at"

    new_tickets=con.execute(f"""SELECT id,customer,service,problem,received_at
        FROM tickets WHERE COALESCE(finalized_at,'')='' AND status='new'
        ORDER BY id DESC LIMIT 6""").fetchall()

    quoted_tickets=con.execute(f"""SELECT id,customer,service,problem,received_at,updated_at,{quote_col}
        FROM tickets WHERE COALESCE(finalized_at,'')='' AND status='quoted'
        ORDER BY id ASC LIMIT 20""").fetchall()
    cutoff=today - timedelta(days=3)
    stale_quotes=[]
    for row in quoted_tickets:
        ref_day=local_day(row["quote_sent_at"] or row["updated_at"] or row["received_at"])
        if ref_day and ref_day <= cutoff:
            stale_quotes.append((row, (today - ref_day).days))

    groups=[]
    if new_tickets:
        items=[]
        for row in new_tickets:
            summary=row["service"] or row["problem"] or "New request"
            items.append(
                '<li style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">'
                f'<span><strong>{e(row["customer"] or "Customer")}</strong> — {e(summary[:80])}</span>'
                f'<a class="action secondary" href="/ticket/{int(row["id"])}">Review &amp; quote</a></li>'
            )
        groups.append('<div class="minisection"><h3>New incoming requests ('+str(len(new_tickets))+')</h3><ul class="dashboard-activity">'+''.join(items)+'</ul></div>')

    if stale_quotes:
        items=[]
        for row, days in stale_quotes[:6]:
            summary=row["service"] or row["problem"] or "Quote"
            items.append(
                '<li style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">'
                f'<span><strong>{e(row["customer"] or "Customer")}</strong> — {e(summary[:70])} ({days}d awaiting reply)</span>'
                f'<a class="action secondary" href="/ticket/{int(row["id"])}">Follow up</a></li>'
            )
        groups.append('<div class="minisection"><h3>Quotes awaiting reply 3+ days ('+str(len(stale_quotes))+')</h3><ul class="dashboard-activity">'+''.join(items)+'</ul></div>')

    if unpaid_rows:
        items=[]
        for row in unpaid_rows[:6]:
            tid=int(row["id"])
            btns=(
                f'<form method="post" action="/ticket/{tid}/pay-in-full" style="display:inline">'
                '<input type="hidden" name="next" value="/">'
                '<button type="submit" class="action">Mark Paid</button></form>'
            )
            if str(row.get("customer_email") or "").strip():
                btns+=(
                    f' <form method="post" action="/ticket/{tid}/email-reminder" style="display:inline">'
                    '<input type="hidden" name="next" value="/">'
                    '<button type="submit" class="action secondary">Send Reminder</button></form>'
                )
            btns+=f' <a class="action secondary" href="/ticket/{tid}">Open</a>'
            items.append(
                '<li style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">'
                f'<span><strong>{e(row["customer"] or "Customer")}</strong> — {e(money(row["due"]))} owed (ABD-{tid:06d})</span>'
                f'<span>{btns}</span></li>'
            )
        groups.append('<div class="minisection"><h3>Unpaid invoices ('+str(len(unpaid_rows))+')</h3><ul class="dashboard-activity">'+''.join(items)+'</ul></div>')

    if not groups:
        return '<section class="panel overview-wide" id="needs-attention"><h2>Needs Attention Today</h2><p class="muted">All caught up — no new requests, stale quotes, or unpaid invoices.</p></section>'
    return '<section class="panel overview-wide" id="needs-attention"><h2>Needs Attention Today</h2>'+''.join(groups)+'</section>'


def render(con, amounts, calendar_month="", edit_appointment=""):
    today=job_calendar.today()
    trade=trade_config.current_trade()
    split=trade_config.revenue_split()
    cols={r[1] for r in con.execute("PRAGMA table_info(tickets)").fetchall()}
    email_sel="t.customer_email" if "customer_email" in cols else "'' AS customer_email"

    counts=con.execute("""SELECT COUNT(*) AS total,
        COUNT(*) FILTER (WHERE COALESCE(finalized_at,'')='' AND status!='cancelled') AS open,
        COUNT(*) FILTER (WHERE COALESCE(finalized_at,'')='' AND status NOT IN ('cancelled','paid')) AS pending,
        COUNT(*) FILTER (WHERE COALESCE(finalized_at,'')!='') AS completed,
        COUNT(*) FILTER (WHERE status IN ('in_progress','approved')) AS active_work,
        COUNT(*) FILTER (WHERE status='new') AS new
        FROM tickets""").fetchone()
    active=con.execute("""SELECT id,customer,machine,service,problem,status,received_at
        FROM tickets WHERE COALESCE(finalized_at,'')='' AND status!='cancelled'
        ORDER BY (status IN ('in_progress','approved')) DESC,id DESC LIMIT 1""").fetchone()
    payments=con.execute("""SELECT applied,method FROM customer_payments
        WHERE paid_on=? AND voided_at IS NULL""",(today.isoformat(),))
    paid=daily_cash=Decimal("0")
    for payment in payments:
        value=Decimal(payment["applied"])
        paid+=value
        if payment["method"]=="cash":
            daily_cash+=value
    # Decimal strings remain exact, including historical records. Stream each
    # ticket's payment rows via one query and clamp overpayments per invoice.
    ledger=con.execute(f"""SELECT t.id,t.customer,{email_sel},t.finalized_at,t.bill_total,t.labor_hours,t.labor_rate,
        t.parts_charge,t.travel_charge,t.extra_charge,t.parts_cost,p.applied
        FROM tickets t LEFT JOIN customer_payments p
        ON p.ticket_id=t.id AND p.voided_at IS NULL
        WHERE COALESCE(t.finalized_at,'')!='' ORDER BY t.id""")
    outstanding=billed=parent=Decimal("0")
    unpaid_rows=[]
    for _, entries in groupby(ledger, key=lambda row: row["id"]):
        first=next(entries)
        received=Decimal(first["applied"] or "0")
        received+=sum((Decimal(entry["applied"]) for entry in entries),Decimal("0"))
        due=max(Decimal("0"),Decimal(first["bill_total"] or "0")-received)
        outstanding+=due
        if due > 0:
            unpaid_rows.append({
                "id": first["id"],
                "customer": first["customer"],
                "customer_email": first["customer_email"],
                "due": due,
            })
        if local_day(first["finalized_at"])==today:
            value=amounts(first)
            billed+=value["basis"]
            parent+=value["parent"]
    accounts=bank_ledger.accounts(con)
    cash=sum(int(x["balance_cents"]) for x in accounts if x["kind"]=="cash")
    bank=sum(int(x["balance_cents"]) for x in accounts if x["kind"]=="bank")
    activity=con.execute("""SELECT e.timestamp,e.event,e.detail,t.customer
        FROM events e LEFT JOIN tickets t ON t.id=e.ticket_id
        ORDER BY e.id DESC LIMIT 5""").fetchall()
    recent_counts=bank_ledger.recent_cash_counts(con,1)
    metrics=[("Open jobs",counts["pending"]),("New requests",counts["new"]),
             ("Active work",counts["active_work"]),("Completed jobs",counts["completed"]),
             ("Cash received today",money(daily_cash))]
    item_label=("Vehicle" if trade["preset"]=="auto_repair" and not os.environ.get("EL_GRANDE_ITEM_LABEL","").strip()
                else trade["item_short"])
    if active:
        fields=[("Customer",active["customer"] or "Not entered"),
                (item_label,active["machine"] or "Not entered"),
                ("Service",active["service"] or active["problem"] or "Not entered"),
                ("Status",active["status"].replace("_"," ").title()),
                ("Received",local_day(active["received_at"]) or "—")]
        current='<div class="overview-rows">'+''.join(
                '<strong>'+e(k)+'</strong><span>'+e(v)+'</span>' for k,v in fields
                )+'</div><p><a href="/ticket/'+str(active["id"])+'">View job</a></p>'
    else:current='<p>No active jobs. New customer requests appear here.</p>'

    glance_rows=[
        ("Jobs (total)",counts["total"]),
        ("Jobs (open)",counts["open"]),
        ("Jobs (completed)",counts["completed"]),
        ("Invoiced today",money(billed)),
        ("Paid today",money(paid)),
    ]
    if split["enabled"]:
        glance_rows.extend([
            (f"{split['parent_name']} ({split['parent_pct_label']}%)",money(parent)),
            (f"Operator ({split['operator_pct_label']}%)",money(billed-parent)),
        ])
    glance=pair_rows(glance_rows)
    financial=pair_rows([("Cash (safe)",money(Decimal(cash)/100)),
       ("Bank (recorded)",money(Decimal(bank)/100)),
       ("Total recorded funds",money(Decimal(cash+bank)/100)),
       ("Unpaid customer invoices",money(outstanding))])
    actions=[]
    for event in activity:
        name=str(event["event"] or "").replace("_"," ").capitalize()
        description=str(event["detail"] or "")[:140]
        customer=str(event["customer"] or "")
        actions.append((local_day(event["timestamp"]) or date.min,
              e(name)+(" — "+e(customer) if customer else "")+
                      (" — "+e(description) if description else "")))
    if recent_counts:
        latest=recent_counts[0]
        delta=Decimal(latest["variance_cents"])/100
        actions.append((local_day(latest["recorded_at"]) or date.min,
                        "Safe count recorded — "+money(Decimal(latest["counted_cents"])/100)+
                        " (difference "+format(delta,"+,.2f")+")"))
    actions.sort(key=lambda row:row[0],reverse=True)
    recent='<ul class="dashboard-activity">'+''.join('<li>'+text+'</li>' for _,text in actions[:6])+'</ul>' if actions else '<p>No recent activity.</p>'
    attention=_attention_html(con, today, unpaid_rows)
    return ('<div id="dashboard" class="dashboard-overview">'
        +attention+
        '<section class="panel"><h2>Current Job</h2>'+current+'</section>'
        '<section class="panel"><h2>Today at a Glance</h2>'+glance+'</section>'
        +job_calendar.render(con,calendar_month,edit_appointment)+
        '<section class="panel"><h2>Financial Summary</h2>'+financial+'</section>'
        '<section class="panel"><h2>Recent Activity</h2>'+recent+'</section>'
        '</div>'), metrics
