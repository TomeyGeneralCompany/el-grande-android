"""Proprietary Tomey General Company, LLC customer quote approval & e-signature links."""
from __future__ import annotations

import html
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlsplit

import customer_comms

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,96}$")
DEFAULT_EXPIRY_DAYS = 30

DDL = """
CREATE TABLE IF NOT EXISTS quote_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    token TEXT NOT NULL UNIQUE,
    quoted_total TEXT NOT NULL DEFAULT '0.00',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','declined','superseded')),
    customer_name TEXT NOT NULL DEFAULT '',
    signed_name TEXT NOT NULL DEFAULT '',
    signed_ip TEXT NOT NULL DEFAULT '',
    customer_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_quote_approvals_ticket ON quote_approvals(ticket_id, id DESC);
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(con) -> None:
    con.executescript(DDL)


def _base_url(settings: dict | None = None, request_base_url: str | None = None) -> str:
    cfg = settings or {}
    raw = str(
        cfg.get("EL_GRANDE_PUBLIC_BASE_URL")
        or os.environ.get("EL_GRANDE_PUBLIC_BASE_URL")
        or request_base_url
        or "http://127.0.0.1:8765"
    ).strip().rstrip("/")
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return "http://127.0.0.1:8765"
    return f"{parsed.scheme}://{parsed.netloc}"


def approval_url(token: str, *, settings: dict | None = None, request_base_url: str | None = None) -> str:
    return f"{_base_url(settings, request_base_url)}/approve/{token}"


def _calc_quote_amounts(ticket) -> dict:
    def dec(val) -> Decimal:
        try:
            return Decimal(str(val or "0").strip() or "0")
        except Exception:
            return Decimal("0")
    hours = dec(ticket["labor_hours"])
    rate = dec(ticket["labor_rate"])
    labor = (hours * rate).quantize(Decimal("0.01"))
    parts = dec(ticket["parts_charge"]).quantize(Decimal("0.01"))
    travel = dec(ticket["travel_charge"]).quantize(Decimal("0.01"))
    extra = dec(ticket["extra_charge"]).quantize(Decimal("0.01"))
    total = (labor + parts + travel + extra).quantize(Decimal("0.01"))
    return {
        "labor_hours": hours,
        "labor_rate": rate,
        "labor": labor,
        "parts": parts,
        "travel": travel,
        "extra": extra,
        "total": total,
    }


def latest_for_ticket(con, ticket_id: int) -> dict | None:
    init(con)
    row = con.execute(
        "SELECT * FROM quote_approvals WHERE ticket_id = ? ORDER BY id DESC LIMIT 1",
        (int(ticket_id),),
    ).fetchone()
    return dict(row) if row else None


def get_or_create_approval(
    con,
    ticket_id: int,
    *,
    settings: dict | None = None,
    request_base_url: str | None = None,
    force_new: bool = False,
) -> dict:
    """Create (or reuse an active matching) cryptographically random quote approval link."""
    init(con)
    ticket = con.execute("SELECT * FROM tickets WHERE id = ?", (int(ticket_id),)).fetchone()
    if not ticket:
        raise LookupError("Ticket not found.")
    if ticket["finalized_at"]:
        raise ValueError("This job is already finalized.")
    amts = _calc_quote_amounts(ticket)
    total_str = f"{amts['total']:.2f}"
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")

    if not force_new:
        existing = latest_for_ticket(con, int(ticket_id))
        if (
            existing
            and existing["status"] == "pending"
            and existing["quoted_total"] == total_str
            and existing["expires_at"] > now
        ):
            existing["url"] = approval_url(existing["token"], settings=settings, request_base_url=request_base_url)
            return existing

    # Supersede older pending tokens for this ticket so only the latest estimate amount is signable
    con.execute(
        "UPDATE quote_approvals SET status = 'superseded' WHERE ticket_id = ? AND status = 'pending'",
        (int(ticket_id),),
    )
    token = secrets.token_urlsafe(32)
    expires = (now_dt + timedelta(days=DEFAULT_EXPIRY_DAYS)).isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO quote_approvals (
               ticket_id, token, quoted_total, status, customer_name, created_at, expires_at
           ) VALUES (?, ?, ?, 'pending', ?, ?, ?)""",
        (int(ticket_id), token, total_str, str(ticket["customer"] or ""), now, expires),
    )
    row = dict(con.execute("SELECT * FROM quote_approvals WHERE id = ?", (cur.lastrowid,)).fetchone())
    row["url"] = approval_url(token, settings=settings, request_base_url=request_base_url)
    return row


def lookup_token(con, token: str) -> tuple[dict, dict] | None:
    init(con)
    tok = str(token or "").strip()
    if not TOKEN_RE.fullmatch(tok):
        return None
    app_row = con.execute("SELECT * FROM quote_approvals WHERE token = ?", (tok,)).fetchone()
    if not app_row:
        return None
    ticket = con.execute("SELECT * FROM tickets WHERE id = ?", (int(app_row["ticket_id"]),)).fetchone()
    if not ticket:
        return None
    return dict(app_row), dict(ticket)


def record_decision(
    con,
    token: str,
    *,
    decision: str,
    signed_name: str,
    customer_notes: str = "",
    remote_ip: str = "",
) -> dict:
    """Atomically record a customer's approval or decline and update the ticket status."""
    init(con)
    found = lookup_token(con, token)
    if not found:
        raise LookupError("Quote approval link not found.")
    app_row, ticket = found
    now = utc()
    if app_row["status"] != "pending":
        raise ValueError(f"This quote has already been {app_row['status']}.")
    if app_row["expires_at"] <= now:
        raise ValueError("This quote approval link has expired. Please contact the shop for an updated estimate.")
    if ticket.get("finalized_at"):
        raise ValueError("This job has already been finalized.")

    dec_clean = str(decision or "").strip().lower()
    if dec_clean not in ("approve", "decline"):
        raise ValueError("Choose Approve or Decline.")

    signer = str(signed_name or "").strip()[:100]
    if dec_clean == "approve" and len(signer) < 2:
        raise ValueError("Please type your full name to electronically sign and approve this estimate.")
    notes = str(customer_notes or "").strip()[:400]
    new_status = "approved" if dec_clean == "approve" else "declined"

    con.execute(
        """UPDATE quote_approvals
           SET status = ?, signed_name = ?, signed_ip = ?, customer_notes = ?, decided_at = ?
           WHERE id = ? AND status = 'pending'""",
        (new_status, signer, str(remote_ip or "")[:64], notes, now, int(app_row["id"])),
    )

    tid = int(ticket["id"])
    if new_status == "approved":
        con.execute(
            "UPDATE tickets SET status = 'approved', updated_at = ? WHERE id = ? AND finalized_at IS NULL",
            (now, tid),
        )
        detail = f"Approved by {signer}" + (f" ({notes})" if notes else "")
        con.execute(
            "INSERT INTO events (ticket_id, timestamp, event, detail) VALUES (?, ?, 'quote_approved', ?)",
            (tid, now, detail[:300]),
        )
    else:
        detail = f"Declined by {signer or 'customer'}" + (f": {notes}" if notes else "")
        con.execute(
            "INSERT INTO events (ticket_id, timestamp, event, detail) VALUES (?, ?, 'quote_declined', ?)",
            (tid, now, detail[:300]),
        )

    try:
        import staff_auth
        staff_auth.log_audit(
            con,
            actor={"username": f"customer:{signer or 'guest'}", "role": "customer"},
            action=f"quote_{new_status}",
            target=f"ticket#{tid}",
            detail=detail,
            remote_ip=remote_ip,
        )
    except Exception:
        pass

    updated = con.execute("SELECT * FROM quote_approvals WHERE id = ?", (int(app_row["id"]),)).fetchone()
    return dict(updated)


def render_public_page(con, token: str, *, error: str = "", settings: dict | None = None) -> tuple[int, str]:
    """Render the clean, standalone customer-facing quote approval & e-signature page."""
    esc = html.escape
    found = lookup_token(con, token)
    if not found:
        return 404, (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Quote Not Found</title>"
            "<style>body{font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;padding:40px;text-align:center}</style>"
            "</head><body><h1>Quote Link Not Found</h1><p>This estimate link is invalid. Please contact the shop for a fresh link.</p></body></html>"
        )
    app_row, ticket = found
    info = customer_comms._sender_info(settings)
    amts = _calc_quote_amounts(ticket)
    num = f"ABD-{int(ticket['id']):06d}"
    expired = app_row["status"] == "pending" and app_row["expires_at"] <= utc()

    err_box = f'<div class="err">{esc(error)}</div>' if error else ""

    if app_row["status"] == "approved":
        action_box = (
            f'<div class="ok"><h2>Estimate Approved</h2>'
            f'<p>Signed electronically by <strong>{esc(app_row["signed_name"])}</strong> on {esc(app_row["decided_at"])}.</p>'
            f'<p>Thank you! Our team has been notified and will proceed with your job.</p></div>'
        )
    elif app_row["status"] == "declined":
        action_box = (
            f'<div class="warn"><h2>Estimate Declined / Changes Requested</h2>'
            f'<p>Recorded on {esc(app_row["decided_at"])}.</p>'
            f'<p>Thank you for letting us know. Please reach out if you would like a revised estimate.</p></div>'
        )
    elif app_row["status"] == "superseded" or expired:
        action_box = (
            '<div class="warn"><h2>Estimate Link Expired or Updated</h2>'
            '<p>A newer estimate was issued or this link expired. Please contact the shop for your latest estimate link.</p></div>'
        )
    else:
        action_box = (
            f'<form method="post" action="/approve/{esc(token)}">'
            f'<label>Type your full name to electronically sign'
            f'<input name="signed_name" type="text" required placeholder="{esc(ticket.get("customer") or "Your full name")}" maxlength="100"></label>'
            f'<label>Notes or questions (optional)'
            f'<textarea name="customer_notes" rows="2" maxlength="400" placeholder="Preferred drop-off time, questions, or requested changes"></textarea></label>'
            f'<p class="small">By clicking Approve Estimate, you authorize {esc(info["business"])} to perform the work described above for the estimated total of <strong>${amts["total"]:,.2f}</strong>.</p>'
            f'<div class="btns">'
            f'<button type="submit" name="decision" value="approve" class="btn-ok">Approve &amp; Sign Estimate (${amts["total"]:,.2f})</button>'
            f'<button type="submit" name="decision" value="decline" class="btn-no" formnovalidate>Decline / Request Changes</button>'
            f'</div></form>'
        )

    contact_bits = [b for b in (info["phone"], info["contact_email"]) if b]
    contact_line = " &middot; ".join(esc(b) for b in contact_bits)

    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Estimate {esc(num)} — {esc(info['business'])}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#f1f5f9;color:#0f172a;margin:0;padding:24px}"
        ".wrap{max-width:640px;margin:0 auto;background:#fff;border-radius:14px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.1)}"
        "h1{margin:0 0 4px;font-size:24px}.sub{color:#475569;margin:0 0 20px;font-size:14px}"
        ".grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:14px;margin-bottom:18px}"
        ".grid span{display:block;font-size:12px;color:#64748b}.grid strong{font-size:15px}"
        "table{width:100%;border-collapse:collapse;margin:14px 0 20px}th,td{padding:9px 6px;border-bottom:1px solid #e2e8f0;text-align:left}"
        "td.amt{text-align:right;font-variant-numeric:tabular-nums}tr.tot td{font-weight:700;font-size:17px;border-top:2px solid #0f172a;border-bottom:0}"
        "label{display:block;font-size:13px;font-weight:600;margin-bottom:12px}"
        "input,textarea{width:100%;box-sizing:border-box;padding:10px 12px;margin-top:4px;border:1px solid #cbd5e1;border-radius:8px;font-size:15px;font-family:inherit}"
        ".btns{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}"
        ".btn-ok{background:#0f766e;color:#fff;border:0;padding:12px 18px;border-radius:8px;font-weight:700;font-size:15px;cursor:pointer}"
        ".btn-no{background:#e2e8f0;color:#334155;border:0;padding:12px 16px;border-radius:8px;font-weight:600;font-size:14px;cursor:pointer}"
        ".ok{background:#ecfdf5;border:1px solid #10b981;color:#065f46;border-radius:10px;padding:16px}"
        ".warn{background:#fffbeb;border:1px solid #f59e0b;color:#92400e;border-radius:10px;padding:16px}"
        ".err{background:#fef2f2;border:1px solid #ef4444;color:#991b1b;border-radius:8px;padding:12px;margin-bottom:14px}"
        ".small{font-size:12px;color:#64748b;line-height:1.5}"
        "</style></head><body><div class='wrap'>"
        f"<h1>{esc(info['business'])}</h1>"
        f"<p class='sub'>Estimate {esc(num)}" + (f" &middot; {contact_line}" if contact_line else "") + "</p>"
        + err_box
        + "<div class='grid'>"
        f"<div><span>Customer</span><strong>{esc(ticket.get('customer') or '-')}</strong></div>"
        f"<div><span>Vehicle / Equipment</span><strong>{esc(ticket.get('machine') or ticket.get('service') or '-')}</strong></div>"
        f"<div style='grid-column:1/-1'><span>Scope of Work</span><strong>{esc(ticket.get('problem') or '-')}</strong></div>"
        "</div>"
        "<table><tbody>"
        f"<tr><td>Labor ({amts['labor_hours']} hrs @ ${amts['labor_rate']:,.2f}/hr)</td><td class='amt'>${amts['labor']:,.2f}</td></tr>"
        f"<tr><td>Parts</td><td class='amt'>${amts['parts']:,.2f}</td></tr>"
        f"<tr><td>Travel / Call-out</td><td class='amt'>${amts['travel']:,.2f}</td></tr>"
        f"<tr><td>Additional / Shop fees</td><td class='amt'>${amts['extra']:,.2f}</td></tr>"
        f"<tr class='tot'><td>Estimated Total</td><td class='amt'>${amts['total']:,.2f}</td></tr>"
        "</tbody></table>"
        + action_box
        + "</div></body></html>"
    )
    return 200, page
