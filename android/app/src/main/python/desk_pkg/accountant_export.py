"""Clean year-end accountant export (HTML summary, CSV, and CPA tax-pack ZIP).

Summarizes billed revenue, cash/card collections, recorded job costs, bank/operating
expenses, and optional parent revenue splits for a single calendar year.
"""
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import html
import io
import zipfile

import trade_config

CENT = Decimal("0.01")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _dec(value):
    try:
        d = Decimal(str(value or "0"))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")
    if not d.is_finite():
        return Decimal("0.00")
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def _money(value):
    d = _dec(value)
    if d < 0:
        return f"-${abs(d):,.2f}"
    return f"${d:,.2f}"


def csv_safe(value):
    """Neutralize leading spreadsheet formula characters in free-text CSV cells."""
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def parse_year(raw=None):
    current = datetime.now(timezone.utc).year
    s = str(raw or "").strip()
    if not s:
        return current
    if not s.isdecimal():
        raise ValueError("Year must be a 4-digit number")
    y = int(s)
    if y < 2000 or y > 2100:
        raise ValueError("Year must be between 2000 and 2100")
    return y


def _table_exists(con, name):
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def available_years(con):
    """Return sorted descending list of years present in jobs, payments, or bank ledger."""
    years = {datetime.now(timezone.utc).year}
    queries = [
        ("tickets", "SELECT substr(finalized_at, 1, 4) FROM tickets WHERE finalized_at IS NOT NULL AND finalized_at <> ''"),
        ("job_completions", "SELECT substr(completed_at, 1, 4) FROM job_completions WHERE completed_at <> ''"),
        ("customer_payments", "SELECT substr(paid_on, 1, 4) FROM customer_payments WHERE voided_at IS NULL AND paid_on <> ''"),
        ("money_entries", "SELECT substr(entry_date, 1, 4) FROM money_entries WHERE entry_date <> ''"),
    ]
    for tbl, sql in queries:
        if not _table_exists(con, tbl):
            continue
        for row in con.execute(sql).fetchall():
            val = str(row[0] or "").strip()
            if len(val) == 4 and val.isdecimal():
                y = int(val)
                if 2000 <= y <= 2100:
                    years.add(y)
    return sorted(years, reverse=True)


def build_summary(con, year, settings=None):
    """Collect all revenue, payments, job expenses, and bank expenses for a calendar year."""
    y = parse_year(year)
    prefix = f"{y}-"
    split = trade_config.revenue_split(settings)
    business = trade_config._lookup("OUTREACH_BUSINESS_NAME", settings) or "El Grande Operator"

    has_completions = _table_exists(con, "job_completions")
    has_payments = _table_exists(con, "customer_payments")
    has_ledger = _table_exists(con, "money_entries")

    # 1. Finalized / completed jobs in year
    jobs = []
    total_billed = Decimal("0.00")
    total_paid_on_jobs = Decimal("0.00")
    total_unpaid_on_jobs = Decimal("0.00")
    job_labor_cost = Decimal("0.00")
    job_parts_cost = Decimal("0.00")
    job_other_cost = Decimal("0.00")
    parent_split_total = Decimal("0.00")

    if _table_exists(con, "tickets"):
        if has_completions:
            rows = con.execute(
                """
                SELECT t.*, jc.work_performed, jc.completed_at,
                       jc.actual_hours, jc.actual_labor_cost, jc.actual_parts_cost,
                       jc.actual_other_cost, jc.actual_invoice
                FROM tickets t
                LEFT JOIN job_completions jc ON jc.ticket_id = t.id
                WHERE t.finalized_at IS NOT NULL AND t.finalized_at <> ''
                  AND (substr(COALESCE(NULLIF(jc.completed_at, ''), t.finalized_at), 1, 5) = ?)
                ORDER BY COALESCE(NULLIF(jc.completed_at, ''), t.finalized_at) ASC, t.id ASC
                """,
                (prefix,),
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT * FROM tickets
                WHERE finalized_at IS NOT NULL AND finalized_at <> ''
                  AND substr(finalized_at, 1, 5) = ?
                ORDER BY finalized_at ASC, id ASC
                """,
                (prefix,),
            ).fetchall()

        for row in rows:
            tid = int(row["id"])
            inv_num = f"ABD-{tid:06d}"
            date_str = str((row["completed_at"] if has_completions and row["completed_at"] else row["finalized_at"]) or "")[:10]
            billed = _dec(row["bill_total"] or (row["actual_invoice"] if has_completions else "0"))
            paid = Decimal("0.00")
            if has_payments:
                prows = con.execute(
                    "SELECT applied FROM customer_payments WHERE ticket_id=? AND voided_at IS NULL",
                    (tid,),
                ).fetchall()
                paid = sum((_dec(r["applied"]) for r in prows), Decimal("0.00"))
            due = max(Decimal("0.00"), billed - paid)
            l_cost = _dec(row["actual_labor_cost"]) if has_completions else Decimal("0.00")
            p_cost = _dec(row["actual_parts_cost"] if (has_completions and row["actual_parts_cost"] not in ("", None)) else row["parts_cost"])
            o_cost = _dec(row["actual_other_cost"]) if has_completions else Decimal("0.00")
            cost_sum = l_cost + p_cost + o_cost
            parent_amt = (
                (billed * split["parent_pct"] / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
                if split["enabled"]
                else Decimal("0.00")
            )
            net_job = billed - parent_amt - cost_sum

            total_billed += billed
            total_paid_on_jobs += paid
            total_unpaid_on_jobs += due
            job_labor_cost += l_cost
            job_parts_cost += p_cost
            job_other_cost += o_cost
            parent_split_total += parent_amt

            jobs.append(
                {
                    "id": tid,
                    "invoice": inv_num,
                    "date": date_str,
                    "customer": str(row["customer"] or ""),
                    "item": str(row["machine"] or ""),
                    "service": str(row["service"] or ""),
                    "work_performed": str((row["work_performed"] if has_completions else "") or ""),
                    "billed": billed,
                    "paid": paid,
                    "due": due,
                    "labor_cost": l_cost,
                    "parts_cost": p_cost,
                    "other_cost": o_cost,
                    "total_cost": cost_sum,
                    "parent_split": parent_amt,
                    "net": net_job,
                }
            )

    # 2. Customer payments received in year (cash-basis collections)
    payments = []
    payments_by_method = {}
    cash_basis_collected = Decimal("0.00")
    if has_payments:
        prows = con.execute(
            """
            SELECT p.*, t.customer
            FROM customer_payments p
            LEFT JOIN tickets t ON t.id = p.ticket_id
            WHERE p.voided_at IS NULL AND substr(p.paid_on, 1, 5) = ?
            ORDER BY p.paid_on ASC, p.id ASC
            """,
            (prefix,),
        ).fetchall()
        for r in prows:
            amt = _dec(r["applied"])
            method = str(r["method"] or "other")
            cash_basis_collected += amt
            payments_by_method[method] = payments_by_method.get(method, Decimal("0.00")) + amt
            payments.append(
                {
                    "date": str(r["paid_on"] or ""),
                    "invoice": f"ABD-{int(r['ticket_id']):06d}",
                    "customer": str(r["customer"] or ""),
                    "method": method,
                    "applied": amt,
                    "reference": str(r["reference"] or ""),
                    "notes": str(r["notes"] or ""),
                }
            )

    # 3. Bank & cash ledger entries in year (excluding internal transfers & reversed pairs)
    ledger_entries = []
    bank_expenses_by_cat = {}
    bank_inflows = Decimal("0.00")
    bank_expenses_total = Decimal("0.00")
    if has_ledger:
        lrows = con.execute(
            """
            SELECT e.*, a.name AS account_name
            FROM money_entries e
            LEFT JOIN money_accounts a ON a.id = e.account_id
            WHERE substr(e.entry_date, 1, 5) = ?
            ORDER BY e.entry_date ASC, e.id ASC
            """,
            (prefix,),
        ).fetchall()
        for r in lrows:
            cat = str(r["category"] or "uncategorized").strip()
            cents_val = int(r["amount_cents"] or 0)
            amt = (Decimal(cents_val) / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)
            direction = "inflow" if amt >= 0 else "expense"
            is_transfer = cat.lower() in ("transfer", "transfer_in", "transfer_out")
            if not is_transfer:
                if amt >= 0:
                    bank_inflows += amt
                else:
                    exp = abs(amt)
                    bank_expenses_total += exp
                    bank_expenses_by_cat[cat] = bank_expenses_by_cat.get(cat, Decimal("0.00")) + exp
            ledger_entries.append(
                {
                    "date": str(r["entry_date"] or ""),
                    "account": str(r["account_name"] or ""),
                    "direction": "transfer" if is_transfer else direction,
                    "category": cat,
                    "amount": amt,
                    "memo": str(r["memo"] or ""),
                    "reference": str(r["reference"] or ""),
                }
            )

    job_total_cost = job_labor_cost + job_parts_cost + job_other_cost
    net_after_job_costs = total_billed - job_total_cost - parent_split_total

    return {
        "year": y,
        "business": business,
        "split": split,
        "jobs": jobs,
        "job_count": len(jobs),
        "total_billed": total_billed,
        "total_paid_on_jobs": total_paid_on_jobs,
        "total_unpaid_on_jobs": total_unpaid_on_jobs,
        "job_labor_cost": job_labor_cost,
        "job_parts_cost": job_parts_cost,
        "job_other_cost": job_other_cost,
        "job_total_cost": job_total_cost,
        "parent_split_total": parent_split_total,
        "net_after_job_costs": net_after_job_costs,
        "payments": payments,
        "payments_by_method": payments_by_method,
        "cash_basis_collected": cash_basis_collected,
        "ledger_entries": ledger_entries,
        "bank_inflows": bank_inflows,
        "bank_expenses_total": bank_expenses_total,
        "bank_expenses_by_cat": bank_expenses_by_cat,
    }


def summary_text(data):
    """Plain-English year-end summary text for an accountant or tax preparer."""
    y = data["year"]
    split = data["split"]
    lines = [
        f"{data['business']} — {y} Year-End Bookkeeping Summary",
        f"Generated (UTC): {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "=" * 64,
        "",
        "1. REVENUE & RECEIVABLES",
        f"  Completed / Finalized Jobs:      {data['job_count']}",
        f"  Total Invoiced (Accrual):        {_money(data['total_billed'])}",
        f"  Customer Payments Collected:     {_money(data['cash_basis_collected'])}  (cash basis in {y})",
        f"  Unpaid Invoices ({y} jobs):      {_money(data['total_unpaid_on_jobs'])}",
        "",
        "2. RECORDED JOB COSTS",
        f"  Parts Cost:                      {_money(data['job_parts_cost'])}",
        f"  Direct Labor Cost:               {_money(data['job_labor_cost'])}",
        f"  Other Job Expenses:              {_money(data['job_other_cost'])}",
        f"  Total Recorded Job Costs:        {_money(data['job_total_cost'])}",
    ]
    if split["enabled"]:
        lines.extend([
            "",
            f"3. PARENT COMPANY REVENUE SPLIT ({split['parent_name']} {split['parent_pct_label']}%)",
            f"  Parent Split Total:              {_money(data['parent_split_total'])}",
        ])
    lines.extend([
        "",
        "OPERATING SUMMARY (BEFORE INCOME TAX)",
        f"  Invoiced Net After Job Costs:    {_money(data['net_after_job_costs'])}",
        f"  Bank/Cash Ledger Expenses:       {_money(data['bank_expenses_total'])}",
    ])
    if data["payments_by_method"]:
        lines.extend(["", "PAYMENTS RECEIVED BY METHOD"])
        for method, amt in sorted(data["payments_by_method"].items()):
            lines.append(f"  {method.replace('_', ' ').title():24s} {_money(amt)}")
    if data["bank_expenses_by_cat"]:
        lines.extend(["", "BANK / LEDGER EXPENSES BY CATEGORY"])
        for cat, amt in sorted(data["bank_expenses_by_cat"].items()):
            lines.append(f"  {cat.replace('_', ' ').title():24s} {_money(amt)}")
    lines.extend([
        "",
        "NOTE FOR ACCOUNTANT / TAX PREPARER:",
        "This export summarizes local bookkeeping records from El Grande.",
        "Verify whether job parts/expenses also appear in bank ledger categories",
        "so expenses are not double-counted when preparing tax returns.",
        "",
    ])
    return "\n".join(lines)


def jobs_csv(data):
    """Build year-end jobs & revenue CSV (safe against spreadsheet formula injection)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    split_enabled = data["split"]["enabled"]
    header = [
        "Invoice", "Date", "Customer", "Item", "Service",
        "Billed", "Paid", "Balance Due",
        "Labor Cost", "Parts Cost", "Other Cost", "Total Job Cost",
    ]
    if split_enabled:
        header.append(f"{data['split']['parent_name']} Split ({data['split']['parent_pct_label']}%)")
    header.append("Net After Job Costs")
    writer.writerow(header)

    for j in data["jobs"]:
        row = [
            j["invoice"],
            j["date"],
            csv_safe(j["customer"]),
            csv_safe(j["item"]),
            csv_safe(j["service"]),
            f"{j['billed']:.2f}",
            f"{j['paid']:.2f}",
            f"{j['due']:.2f}",
            f"{j['labor_cost']:.2f}",
            f"{j['parts_cost']:.2f}",
            f"{j['other_cost']:.2f}",
            f"{j['total_cost']:.2f}",
        ]
        if split_enabled:
            row.append(f"{j['parent_split']:.2f}")
        row.append(f"{j['net']:.2f}")
        writer.writerow(row)

    totals = [
        "TOTAL",
        str(data["year"]),
        f"{data['job_count']} jobs",
        "",
        "",
        f"{data['total_billed']:.2f}",
        f"{data['total_paid_on_jobs']:.2f}",
        f"{data['total_unpaid_on_jobs']:.2f}",
        f"{data['job_labor_cost']:.2f}",
        f"{data['job_parts_cost']:.2f}",
        f"{data['job_other_cost']:.2f}",
        f"{data['job_total_cost']:.2f}",
    ]
    if split_enabled:
        totals.append(f"{data['parent_split_total']:.2f}")
    totals.append(f"{data['net_after_job_costs']:.2f}")
    writer.writerow(totals)
    return buf.getvalue()


def payments_csv(data):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Invoice", "Customer", "Method", "Amount", "Reference", "Notes"])
    for p in data["payments"]:
        writer.writerow([
            p["date"],
            p["invoice"],
            csv_safe(p["customer"]),
            csv_safe(p["method"]),
            f"{p['applied']:.2f}",
            csv_safe(p["reference"]),
            csv_safe(p["notes"]),
        ])
    writer.writerow(["TOTAL", str(data["year"]), "", "", f"{data['cash_basis_collected']:.2f}", "", ""])
    return buf.getvalue()


def ledger_csv(data):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Account", "Direction", "Category", "Amount", "Memo", "Reference"])
    for e in data["ledger_entries"]:
        writer.writerow([
            e["date"],
            csv_safe(e["account"]),
            e["direction"],
            csv_safe(e["category"]),
            f"{e['amount']:.2f}",
            csv_safe(e["memo"]),
            csv_safe(e["reference"]),
        ])
    return buf.getvalue()




def _iif_clean(value):
    txt = str(value or "").replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()
    if txt and txt[0] in ("=", "+", "-", "@"):
        txt = "'" + txt
    return txt[:120]


def _qb_date(iso_date):
    try:
        d = datetime.strptime(str(iso_date or "")[:10], "%Y-%m-%d")
        return d.strftime("%m/%d/%Y")
    except ValueError:
        return str(iso_date or "")[:10]


def quickbooks_csv(data):
    """QuickBooks Online 4-column bank/transaction import CSV (Date, Description, Credit, Debit)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Description", "Credit", "Debit"])
    for p in data["payments"]:
        desc = f"Payment {p['invoice']} - {p['customer'] or 'Customer'} ({p['method']})"
        if p.get("reference"):
            desc += f" Ref:{p['reference']}"
        w.writerow([_qb_date(p["date"]), csv_safe(desc), f"{p['applied']:.2f}", ""])
    for e in data["ledger_entries"]:
        if e["direction"] == "out":
            desc = f"Expense ({e['category']}): {e['memo'] or e['account']}"
            w.writerow([_qb_date(e["date"]), csv_safe(desc), "", f"{e['amount']:.2f}"])
        elif e["category"] not in ("customer_payment", "pos_sale"):
            desc = f"Deposit ({e['category']}): {e['memo'] or e['account']}"
            w.writerow([_qb_date(e["date"]), csv_safe(desc), f"{e['amount']:.2f}", ""])
    return buf.getvalue()


def quickbooks_iif(data):
    """QuickBooks Desktop standard IIF double-entry journal export (!TRNS / !SPL / !ENDTRNS)."""
    lines = [
        "!TRNS\tTRNSTYPE\tDATE\tACCNT\tNAME\tAMOUNT\tDOCNUM\tMEMO",
        "!SPL\tTRNSTYPE\tDATE\tACCNT\tNAME\tAMOUNT\tDOCNUM\tMEMO",
        "!ENDTRNS",
    ]
    for p in data["payments"]:
        dt = _qb_date(p["date"])
        amt = f"{p['applied']:.2f}"
        neg = f"-{p['applied']:.2f}"
        acct = "Undeposited Funds" if p["method"] == "cash" else "Checking"
        name = _iif_clean(p["customer"] or "Customer")
        doc = _iif_clean(p["invoice"])
        memo = _iif_clean(f"{p['method']} payment {p.get('reference') or ''}".strip())
        lines.append(f"TRNS\tDEPOSIT\t{dt}\t{acct}\t{name}\t{amt}\t{doc}\t{memo}")
        lines.append(f"SPL\tDEPOSIT\t{dt}\tService Income\t{name}\t{neg}\t{doc}\t{memo}")
        lines.append("ENDTRNS")
    for e in data["ledger_entries"]:
        if e["direction"] != "out":
            continue
        dt = _qb_date(e["date"])
        amt = f"{e['amount']:.2f}"
        neg = f"-{e['amount']:.2f}"
        bank_acct = _iif_clean(e["account"] or "Checking")
        exp_acct = _iif_clean(e["category"].replace("_", " ").title() or "Shop Expense")
        memo = _iif_clean(e["memo"] or exp_acct)
        doc = _iif_clean(e["reference"] or "")
        lines.append(f"TRNS\tCHECK\t{dt}\t{bank_acct}\t\t{neg}\t{doc}\t{memo}")
        lines.append(f"SPL\tCHECK\t{dt}\t{exp_acct}\t\t{amt}\t{doc}\t{memo}")
        lines.append("ENDTRNS")
    return "\r\n".join(lines) + "\r\n"


def build_tax_pack_zip(con, year, settings=None):
    """Build a single-click ZIP package ready to hand to an accountant."""
    data = build_summary(con, year, settings=settings)
    y = data["year"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"summary-{y}.txt", summary_text(data).encode("utf-8"))
        zf.writestr(f"jobs-and-revenue-{y}.csv", jobs_csv(data).encode("utf-8"))
        zf.writestr(f"customer-payments-{y}.csv", payments_csv(data).encode("utf-8"))
        zf.writestr(f"bank-and-expenses-{y}.csv", ledger_csv(data).encode("utf-8"))
        zf.writestr(f"quickbooks-online-{y}.csv", quickbooks_csv(data).encode("utf-8"))
        zf.writestr(f"quickbooks-desktop-{y}.iif", quickbooks_iif(data).encode("utf-8"))
    return buf.getvalue()


def render_page(con, year=None, settings=None):
    """Render the inner HTML content for /reports/accountant."""
    years = available_years(con)
    selected = parse_year(year) if year else years[0]
    if selected not in years:
        years = sorted(set(years) | {selected}, reverse=True)
    data = build_summary(con, selected, settings=settings)
    esc = html.escape
    split = data["split"]

    year_links = "".join(
        f'<a class="action {"" if y == selected else "secondary"}" href="/reports/accountant?year={y}">{y}</a>'
        for y in years
    )

    method_rows = "".join(
        f"<tr><td>{esc(m.replace('_', ' ').title())}</td><td>{esc(_money(a))}</td></tr>"
        for m, a in sorted(data["payments_by_method"].items())
    ) or '<tr><td colspan="2" class="muted">No customer payments recorded in this year.</td></tr>'

    exp_rows = "".join(
        f"<tr><td>{esc(c.replace('_', ' ').title())}</td><td>{esc(_money(a))}</td></tr>"
        for c, a in sorted(data["bank_expenses_by_cat"].items())
    ) or '<tr><td colspan="2" class="muted">No bank/cash ledger expenses recorded in this year.</td></tr>'

    job_rows = "".join(
        f"<tr>"
        f"<td><a href='/ticket/{j['id']}'>{esc(j['invoice'])}</a></td>"
        f"<td>{esc(j['date'])}</td>"
        f"<td>{esc(j['customer'] or 'Customer')}</td>"
        f"<td>{esc(j['service'] or j['item'])}</td>"
        f"<td>{esc(_money(j['billed']))}</td>"
        f"<td>{esc(_money(j['total_cost']))}</td>"
        f"<td>{esc(_money(j['net']))}</td>"
        f"</tr>"
        for j in data["jobs"]
    ) or '<tr><td colspan="7" class="muted">No completed jobs recorded in this year yet.</td></tr>'

    split_card = ""
    if split["enabled"]:
        split_card = (
            f'<div class="metric"><label>{esc(split["parent_name"])} ({esc(split["parent_pct_label"])}%)</label>'
            f'<strong>{esc(_money(data["parent_split_total"]))}</strong></div>'
        )

    return (
        '<section class="panel" id="accountant-export">'
        f'<div class="panelhead"><h2>Year-End Accountant Export ({selected})</h2>'
        f'<div class="links">{year_links}</div></div>'
        '<p class="muted">One-click revenue, parts/expenses, and profit summary ready for your CPA or tax software.</p>'
        '<div class="footactions" style="margin-bottom:16px">'
        f'<a class="action" href="/reports/accountant.zip?year={selected}">Download Accountant Tax Pack (.zip)</a>'
        f'<a class="action secondary" href="/reports/year-end.csv?year={selected}">Download {selected} Jobs &amp; Revenue (.csv)</a>'
        f'<a class="action secondary" href="/reports/quickbooks.csv?year={selected}">QuickBooks Online (.csv)</a>'
        f'<a class="action secondary" href="/reports/quickbooks.iif?year={selected}">QuickBooks Desktop (.iif)</a>'
        '<a class="action secondary" href="/payments.csv">All Payments (.csv)</a>'
        '</div>'
        '<div class="cards">'
        f'<div class="metric"><label>Total Invoiced ({selected})</label><strong>{esc(_money(data["total_billed"]))}</strong></div>'
        f'<div class="metric"><label>Payments Collected ({selected})</label><strong>{esc(_money(data["cash_basis_collected"]))}</strong></div>'
        f'<div class="metric"><label>Job Parts &amp; Costs</label><strong>{esc(_money(data["job_total_cost"]))}</strong></div>'
        f'<div class="metric"><label>Bank Ledger Expenses</label><strong>{esc(_money(data["bank_expenses_total"]))}</strong></div>'
        f'{split_card}'
        f'<div class="metric"><label>Net After Job Costs</label><strong>{esc(_money(data["net_after_job_costs"]))}</strong></div>'
        '</div>'
        '</section>'
        '<div class="overview-grid">'
        '<section class="panel"><h3>Payments Collected by Method</h3>'
        '<table style="width:100%;border-collapse:collapse"><thead><tr><th style="text-align:left">Method</th><th style="text-align:left">Collected</th></tr></thead>'
        f'<tbody>{method_rows}</tbody></table></section>'
        '<section class="panel"><h3>Bank / Cash Expenses by Category</h3>'
        '<table style="width:100%;border-collapse:collapse"><thead><tr><th style="text-align:left">Category</th><th style="text-align:left">Amount</th></tr></thead>'
        f'<tbody>{exp_rows}</tbody></table></section>'
        '</div>'
        f'<section class="panel"><h3>Completed Jobs in {selected} ({data["job_count"]})</h3>'
        '<table style="width:100%;border-collapse:collapse"><thead><tr>'
        '<th style="text-align:left">Invoice</th><th style="text-align:left">Date</th>'
        '<th style="text-align:left">Customer</th><th style="text-align:left">Service</th>'
        '<th style="text-align:left">Billed</th><th style="text-align:left">Job Costs</th><th style="text-align:left">Net</th>'
        f'</tr></thead><tbody>{job_rows}</tbody></table></section>'
    )
