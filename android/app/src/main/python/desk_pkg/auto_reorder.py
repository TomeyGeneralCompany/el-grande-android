"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved.

Low-stock reorder rules, vendor contact directory, automatic purchase order
generation, and vendor PO email delivery for El Grande.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import html
import os
import secrets
from urllib.parse import urlencode, urlsplit

import customer_comms
import shop_ui
import stock

esc = html.escape

DDL = """
CREATE TABLE IF NOT EXISTS stock_vendor_contacts (
    vendor_code TEXT PRIMARY KEY REFERENCES stock_vendors(code),
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    order_url TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_reorder_rules (
    sku TEXT PRIMARY KEY REFERENCES stock_items(sku),
    min_qty_scaled INTEGER NOT NULL DEFAULT 0 CHECK(min_qty_scaled >= 0),
    order_qty_scaled INTEGER NOT NULL DEFAULT 0 CHECK(order_qty_scaled > 0),
    vendor_code TEXT NOT NULL REFERENCES stock_vendors(code),
    unit_cost_cents INTEGER NOT NULL DEFAULT 0 CHECK(unit_cost_cents >= 0),
    auto_create_po INTEGER NOT NULL DEFAULT 1 CHECK(auto_create_po IN (0, 1)),
    auto_email_vendor INTEGER NOT NULL DEFAULT 0 CHECK(auto_email_vendor IN (0, 1)),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS purchase_order_emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES purchase_orders(id),
    vendor_email TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS po_emails_order ON purchase_order_emails(order_id, id DESC);
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(con) -> None:
    con.executescript(DDL)


def auto_order_enabled(settings: dict | None = None) -> bool:
    if settings is None:
        try:
            import office_settings
            settings = office_settings.existing()
        except Exception:
            settings = {}
    return str(settings.get("EL_GRANDE_AUTO_ORDER_ENABLED") or os.environ.get("EL_GRANDE_AUTO_ORDER_ENABLED") or "0").strip() == "1"


def _validate_optional_url(raw: str) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    parsed = urlsplit(val)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Vendor order URL must start with https:// or http://.")
    return val[:240]


def save_vendor_contact(con, data: dict) -> None:
    init(con)
    vendor_code = stock.text(data.get("vendor_code", ""), "vendor code")
    stock.lookup(con, "SELECT code FROM stock_vendors WHERE code=?", (vendor_code,), "Vendor")
    email_raw = str(data.get("email") or "").strip()
    email = customer_comms.validate_email(email_raw) if email_raw else ""
    phone = stock.text(data.get("phone", ""), "phone", limit=40, required=False)
    order_url = _validate_optional_url(data.get("order_url", ""))
    notes = stock.text(data.get("notes", ""), "notes", limit=200, required=False)
    con.execute(
        """INSERT INTO stock_vendor_contacts (vendor_code, email, phone, order_url, notes, updated_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(vendor_code) DO UPDATE SET
               email=excluded.email,
               phone=excluded.phone,
               order_url=excluded.order_url,
               notes=excluded.notes,
               updated_at=excluded.updated_at""",
        (vendor_code, email, phone, order_url, notes, utc()),
    )


def save_reorder_rule(con, data: dict) -> None:
    init(con)
    sku = stock.text(data.get("sku", ""), "SKU")
    stock.lookup(con, "SELECT sku FROM stock_items WHERE sku=?", (sku,), "Item")
    vendor_code = stock.text(data.get("vendor_code", ""), "vendor code")
    stock.lookup(con, "SELECT code FROM stock_vendors WHERE code=?", (vendor_code,), "Vendor")

    min_raw = str(data.get("min_qty", "0")).strip() or "0"
    min_scaled = stock.number(min_raw, stock.QTY_SCALE, stock.MAX_QTY, "minimum stock level")
    order_scaled = stock.qty(data.get("order_qty", ""))
    cost_raw = str(data.get("unit_cost", "0")).strip() or "0"
    cost_cents = stock.number(cost_raw, 100, 10_000_000_000, "unit cost")
    auto_po = 1 if str(data.get("auto_create_po", "1")).strip() in ("1", "true", "on", "yes") else 0
    auto_email = 1 if str(data.get("auto_email_vendor", "0")).strip() in ("1", "true", "on", "yes") else 0
    active = 1 if str(data.get("active", "1")).strip() in ("1", "true", "on", "yes") else 0

    con.execute(
        """INSERT INTO stock_reorder_rules
           (sku, min_qty_scaled, order_qty_scaled, vendor_code, unit_cost_cents,
            auto_create_po, auto_email_vendor, active, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(sku) DO UPDATE SET
               min_qty_scaled=excluded.min_qty_scaled,
               order_qty_scaled=excluded.order_qty_scaled,
               vendor_code=excluded.vendor_code,
               unit_cost_cents=excluded.unit_cost_cents,
               auto_create_po=excluded.auto_create_po,
               auto_email_vendor=excluded.auto_email_vendor,
               active=excluded.active,
               updated_at=excluded.updated_at""",
        (sku, min_scaled, order_scaled, vendor_code, cost_cents, auto_po, auto_email, active, utc()),
    )


def _sku_on_hand(con, sku: str) -> int:
    row = con.execute(
        "SELECT COALESCE(SUM(quantity), 0) AS q FROM stock_balances WHERE sku = ?",
        (sku,),
    ).fetchone()
    return int(row["q"] or 0)


def _sku_on_order(con, sku: str) -> int:
    row = con.execute(
        """SELECT COALESCE(SUM(l.ordered - l.received), 0) AS q
           FROM purchase_lines l
           JOIN purchase_orders o ON o.id = l.order_id
           WHERE l.sku = ? AND l.voided = 0 AND o.status IN ('draft', 'open')""",
        (sku,),
    ).fetchone()
    return max(0, int(row["q"] or 0))


def list_rules(con) -> list[dict]:
    init(con)
    rows = con.execute(
        """SELECT r.*, i.description, i.unit, v.name AS vendor_name,
                  COALESCE(c.email, '') AS vendor_email,
                  COALESCE(c.order_url, '') AS vendor_order_url
           FROM stock_reorder_rules r
           JOIN stock_items i ON i.sku = r.sku
           JOIN stock_vendors v ON v.code = r.vendor_code
           LEFT JOIN stock_vendor_contacts c ON c.vendor_code = r.vendor_code
           ORDER BY r.sku ASC"""
    ).fetchall()
    out: list[dict] = []
    for r in rows:
        item = dict(r)
        on_hand = _sku_on_hand(con, item["sku"])
        on_order = _sku_on_order(con, item["sku"])
        item["on_hand_scaled"] = on_hand
        item["on_order_scaled"] = on_order
        item["effective_scaled"] = on_hand + on_order
        item["is_low"] = bool(item["active"] and (on_hand + on_order) <= int(item["min_qty_scaled"]))
        out.append(item)
    return out


def low_stock_items(con) -> list[dict]:
    return [r for r in list_rules(con) if r["is_low"]]


def compose_po_email(con, order_id: int, settings: dict | None = None) -> tuple[str, str]:
    order = stock.lookup(
        con,
        """SELECT o.*, v.name AS vendor_name, COALESCE(c.email, '') AS vendor_email
           FROM purchase_orders o
           JOIN stock_vendors v ON v.code = o.vendor
           LEFT JOIN stock_vendor_contacts c ON c.vendor_code = o.vendor
           WHERE o.id = ?""",
        (int(order_id),),
        "Purchase order",
    )
    lines = con.execute(
        """SELECT l.*, i.description, i.unit
           FROM purchase_lines l
           JOIN stock_items i ON i.sku = l.sku
           WHERE l.order_id = ? AND l.voided = 0
           ORDER BY l.line_no ASC""",
        (int(order_id),),
    ).fetchall()
    if not lines:
        raise ValueError("Add at least one line item before emailing this purchase order.")

    info = customer_comms._sender_info(settings)
    po_ref = order["reference"] or f"PO-{int(order['id']):05d}"
    subject = f"Purchase Order {po_ref} from {info['business']}"

    body_lines = [
        f"Hello {order['vendor_name']},",
        "",
        f"Please process the following purchase order for {info['business']}:",
        f"  Purchase Order #: {po_ref}",
        f"  Date: {date.today().isoformat()}",
        "",
        "Items Requested:",
    ]
    est_total_cents = 0
    for ln in lines:
        qty_lbl = stock.quantity_label(ln["ordered"])
        unit_dec = Decimal(int(ln["unit_cost_cents"])) / Decimal(100)
        line_cents = int((Decimal(int(ln["ordered"])) / Decimal(stock.QTY_SCALE)) * Decimal(int(ln["unit_cost_cents"])))
        est_total_cents += line_cents
        body_lines.append(
            f"  - SKU {ln['sku']} ({ln['description']}): {qty_lbl} {ln['unit']} @ ${unit_dec:,.2f}"
        )
    body_lines.extend([
        "",
        f"Estimated Order Total: ${Decimal(est_total_cents) / Decimal(100):,.2f}",
        "",
        "Please reply to confirm availability, total cost, and expected delivery date.",
        "",
        customer_comms._contact_footer(info),
    ])
    return subject, "\n".join(body_lines)


def email_purchase_order(con, order_id: int, *, vendor_email: str | None = None,
                         settings: dict | None = None, send_fn=None) -> str:
    init(con)
    order = stock.lookup(
        con,
        """SELECT o.*, COALESCE(c.email, '') AS vendor_email
           FROM purchase_orders o
           LEFT JOIN stock_vendor_contacts c ON c.vendor_code = o.vendor
           WHERE o.id = ?""",
        (int(order_id),),
        "Purchase order",
    )
    recipient = customer_comms.validate_email(
        vendor_email if str(vendor_email or "").strip() else order["vendor_email"]
    )
    subject, body = compose_po_email(con, int(order_id), settings=settings)
    sender = send_fn or customer_comms.send_customer_email
    sender(recipient, subject, body, settings=settings)
    if order["status"] == "draft":
        stock.open_order(con, int(order_id))
    con.execute(
        """INSERT INTO purchase_order_emails (order_id, vendor_email, sent_at, status, detail)
           VALUES (?, ?, ?, 'sent', ?)""",
        (int(order_id), recipient, utc(), subject[:200]),
    )
    return recipient


def run_auto_reorder(con, *, settings: dict | None = None, send_fn=None) -> dict:
    """Create purchase orders for all low-stock SKUs with auto_create_po enabled."""
    init(con)
    low = [r for r in low_stock_items(con) if int(r["auto_create_po"]) == 1]
    if not low:
        return {"low_count": 0, "orders_created": [], "emailed_orders": [], "email_errors": []}

    by_vendor: dict[str, list[dict]] = {}
    for item in low:
        by_vendor.setdefault(item["vendor_code"], []).append(item)

    created_ids: list[int] = []
    emailed_ids: list[int] = []
    email_errors: list[str] = []

    for vendor_code, items in by_vendor.items():
        po_ref = f"AUTO-{date.today().strftime('%Y%m%d')}-{vendor_code[:12]}-{secrets.token_hex(2).upper()}"
        order_id = stock.create_order(
            con,
            {
                "vendor": vendor_code,
                "reference": po_ref,
                "request": secrets.token_hex(16),
            },
        )
        for item in items:
            qty_str = stock.quantity_label(int(item["order_qty_scaled"]))
            cost_str = f"{Decimal(int(item['unit_cost_cents'])) / Decimal(100):.2f}"
            stock.add_line(
                con,
                order_id,
                {
                    "sku": item["sku"],
                    "quantity": qty_str,
                    "cost": cost_str,
                    "request": secrets.token_hex(16),
                },
            )
        stock.open_order(con, order_id)
        created_ids.append(int(order_id))

        should_email = any(int(it["auto_email_vendor"]) == 1 for it in items)
        vendor_email = items[0].get("vendor_email") or ""
        if should_email and vendor_email:
            try:
                email_purchase_order(con, order_id, vendor_email=vendor_email, settings=settings, send_fn=send_fn)
                emailed_ids.append(int(order_id))
            except Exception as exc:
                email_errors.append(f"PO #{order_id} ({vendor_code}): {exc}")

    return {
        "low_count": len(low),
        "orders_created": created_ids,
        "emailed_orders": emailed_ids,
        "email_errors": email_errors,
    }


def render_reorder_page(con, status: str = "", settings: dict | None = None) -> str:
    init(con)
    rules = list_rules(con)
    low = [r for r in rules if r["is_low"]]
    skus = con.execute("SELECT sku, description FROM stock_items ORDER BY sku").fetchall()
    vendors = con.execute(
        """SELECT v.code, v.name, COALESCE(c.email,'') AS email,
                  COALESCE(c.phone,'') AS phone, COALESCE(c.order_url,'') AS order_url
           FROM stock_vendors v
           LEFT JOIN stock_vendor_contacts c ON c.vendor_code = v.code
           ORDER BY v.code"""
    ).fetchall()

    notice_map = {
        "rule-saved": "Reorder rule saved.",
        "vendor-saved": "Vendor contact details saved.",
        "ran-created": "Auto-reorder checked low stock and created purchase order(s).",
        "ran-none": "Stock check complete — no items needed automatic reordering right now.",
    }
    notice_txt = notice_map.get(status, "")
    notice_html = f'<div class="notice" style="margin-bottom:14px">{esc(notice_txt)}</div>' if notice_txt else ""

    nav = (
        '<div class="footactions"><a href="/inventory">Items</a> '
        '<a href="/inventory/vendors">Vendors</a> <a href="/inventory/bins">Bins</a> '
        '<a href="/inventory/reorder"><strong>Auto-Reorder</strong></a> '
        '<a href="/purchases">Purchase orders</a></div>'
    )

    enabled = auto_order_enabled(settings)
    low_rows = "".join(
        f'<tr><td><a href="/inventory/item?{urlencode({"sku": r["sku"]})}">{esc(r["sku"])}</a></td>'
        f'<td>{esc(r["description"])}</td>'
        f'<td><strong>{stock.quantity_label(r["on_hand_scaled"])}</strong></td>'
        f'<td>{stock.quantity_label(r["on_order_scaled"])}</td>'
        f'<td>{stock.quantity_label(r["min_qty_scaled"])}</td>'
        f'<td>{stock.quantity_label(r["order_qty_scaled"])} {esc(r["unit"])}</td>'
        f'<td>{esc(r["vendor_name"])} ({esc(r["vendor_email"] or "no email")})</td></tr>'
        for r in low
    ) or '<tr><td colspan="7" class="small">All tracked items are currently above their minimum reorder levels.</td></tr>'

    rule_rows = "".join(
        f'<tr><td>{esc(r["sku"])}</td><td>{esc(r["description"])}</td>'
        f'<td>{stock.quantity_label(r["on_hand_scaled"])} (+{stock.quantity_label(r["on_order_scaled"])} on order)</td>'
        f'<td>{stock.quantity_label(r["min_qty_scaled"])}</td>'
        f'<td>{stock.quantity_label(r["order_qty_scaled"])} @ ${Decimal(int(r["unit_cost_cents"]))/Decimal(100):,.2f}</td>'
        f'<td>{esc(r["vendor_code"])}</td>'
        f'<td>{"Auto PO" if r["auto_create_po"] else "Alert only"}'
        f'{" + Auto Email" if r["auto_email_vendor"] else ""}</td></tr>'
        for r in rules
    ) or '<tr><td colspan="7" class="small">No reorder rules configured yet.</td></tr>'

    sku_opts = "".join(
        f'<option value="{esc(s["sku"])}">{esc(s["sku"])} — {esc(s["description"])}</option>'
        for s in skus
    )
    vendor_opts = "".join(
        f'<option value="{esc(v["code"])}">{esc(v["code"])} — {esc(v["name"])}</option>'
        for v in vendors
    )
    vendor_rows = "".join(
        f'<tr><td>{esc(v["code"])}</td><td>{esc(v["name"])}</td>'
        f'<td>{esc(v["email"] or "-")}</td><td>{esc(v["phone"] or "-")}</td>'
        f'<td>{("<a href=" + chr(34) + esc(v["order_url"]) + chr(34) + " target=_blank rel=noopener>Portal</a>") if v["order_url"] else "-"}</td></tr>'
        for v in vendors
    ) or '<tr><td colspan="5" class="small">Add a vendor under Inventory -> Vendors first.</td></tr>'

    content = (
        '<div class="intro"><div><p class="eyebrow">INVENTORY AUTOMATION</p>'
        '<h1>Low-Stock Alerts &amp; Auto-Reorder</h1>'
        f'<p class="muted">Automatic PO trigger on POS sales &amp; stock changes: <strong>{"Enabled" if enabled else "Manual / Alert only"}</strong> '
        '(<a href="/settings#automation-settings">Change in Settings</a>).</p></div>'
        '<form method="post" action="/inventory/reorder/run"><button type="submit">Run Auto-Reorder Check Now</button></form></div>'
        + notice_html
        + '<section class="panel">' + nav
        + f'<h2>Low-Stock Items Needing Reorder ({len(low)})</h2>'
        '<table><thead><tr><th>SKU</th><th>Item</th><th>On Hand</th><th>On Order</th><th>Min Level</th><th>Reorder Qty</th><th>Vendor</th></tr></thead>'
        f'<tbody>{low_rows}</tbody></table></section>'
        '<section class="panel"><h2>Set Item Reorder Rule</h2>'
        + (
            '<form method="post" action="/inventory/reorder/save"><div class="fields">'
            f'<label>Item SKU<select name="sku" required>{sku_opts}</select></label>'
            f'<label>Preferred Vendor<select name="vendor_code" required>{vendor_opts}</select></label>'
            '<label>Reorder When On-Hand &lt;= <input name="min_qty" type="number" step="0.01" min="0" required value="5"></label>'
            '<label>Default Order Qty<input name="order_qty" type="number" step="0.01" min="0.01" required value="10"></label>'
            '<label>Estimated Unit Cost ($)<input name="unit_cost" type="number" step="0.01" min="0" value="0.00"></label>'
            '<label>Auto-Create PO<select name="auto_create_po"><option value="1" selected>Yes</option><option value="0">Alert only</option></select></label>'
            '<label>Auto-Email Vendor PO<select name="auto_email_vendor"><option value="0" selected>Draft/Open PO only</option><option value="1">Yes — email vendor automatically</option></select></label>'
            '</div><div class="footactions"><button type="submit">Save Reorder Rule</button></div></form>'
            if skus and vendors else
            '<p class="muted">Create at least one <a href="/inventory">Inventory Item</a> and one <a href="/inventory/vendors">Vendor</a> first.</p>'
        )
        + '<h3 style="margin-top:16px">Configured Reorder Rules</h3>'
        '<table><thead><tr><th>SKU</th><th>Item</th><th>Stock</th><th>Min</th><th>Order Qty</th><th>Vendor</th><th>Mode</th></tr></thead>'
        f'<tbody>{rule_rows}</tbody></table></section>'
        '<section class="panel"><h2>Vendor Ordering Contacts</h2>'
        + (
            '<form method="post" action="/inventory/vendors/contact"><div class="fields">'
            f'<label>Vendor<select name="vendor_code" required>{vendor_opts}</select></label>'
            '<label>Vendor Order Email<input name="email" type="email" placeholder="orders@supplier.com"></label>'
            '<label>Phone<input name="phone" type="text" placeholder="(231) 555-0100"></label>'
            '<label>Online Order Portal URL (optional)<input name="order_url" type="url" placeholder="https://supplier.com/orders"></label>'
            '</div><div class="footactions"><button type="submit">Save Vendor Contact</button></div></form>'
            if vendors else ''
        )
        + '<h3 style="margin-top:16px">Saved Vendors</h3>'
        '<table><thead><tr><th>Code</th><th>Vendor</th><th>Order Email</th><th>Phone</th><th>Order Portal</th></tr></thead>'
        f'<tbody>{vendor_rows}</tbody></table></section>'
    )
    return shop_ui.page_shell(content)
