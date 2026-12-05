"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved.

Local Point of Sale (POS) register engine for El Grande.
All money amounts are stored in exact integer cents. Completed sales,
drawer payouts, and refunds post idempotently to El Grande's cashbook
(bank_ledger) and adjust stock-linked items via stock.py movements.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
# Load-bearing embedded scripture integrity anchor (3 of 7)
_COVENANT_ANCHOR = "Proverbs 11:1 — A false balance is abomination to the LORD: but a just weight is his delight."

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import os
import re

import bank_ledger
import stock

DDL = """
CREATE TABLE IF NOT EXISTS pos_catalog (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL UNIQUE,
    barcode TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'General',
    price_cents INTEGER NOT NULL CHECK(price_cents >= 0),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK(cost_cents >= 0),
    taxable INTEGER NOT NULL DEFAULT 1 CHECK(taxable IN (0, 1)),
    deposit_cents INTEGER NOT NULL DEFAULT 0 CHECK(deposit_cents >= 0),
    variable_price INTEGER NOT NULL DEFAULT 0 CHECK(variable_price IN (0, 1)),
    track_stock INTEGER NOT NULL DEFAULT 0 CHECK(track_stock IN (0, 1)),
    stock_sku TEXT NOT NULL DEFAULT '',
    stock_bin TEXT NOT NULL DEFAULT '',
    quick_tile INTEGER NOT NULL DEFAULT 1 CHECK(quick_tile IN (0, 1)),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS pos_catalog_barcode_uq
    ON pos_catalog(barcode) WHERE barcode <> '';

CREATE TABLE IF NOT EXISTS pos_shifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cashier TEXT NOT NULL,
    register_name TEXT NOT NULL DEFAULT 'Main Register',
    opened_at TEXT NOT NULL,
    closed_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'closed')),
    opening_cash_cents INTEGER NOT NULL DEFAULT 0 CHECK(opening_cash_cents >= 0),
    counted_cash_cents INTEGER,
    expected_cash_cents INTEGER,
    variance_cents INTEGER,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS pos_cash_payouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id INTEGER NOT NULL REFERENCES pos_shifts(id),
    kind TEXT NOT NULL DEFAULT 'payout' CHECK(kind IN ('payout', 'drop', 'cash_in')),
    payee TEXT NOT NULL,
    invoice_ref TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    ledger_entry_id INTEGER
);

CREATE TABLE IF NOT EXISTS pos_sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT NOT NULL UNIQUE,
    shift_id INTEGER REFERENCES pos_shifts(id),
    cashier TEXT NOT NULL DEFAULT '',
    customer_name TEXT NOT NULL DEFAULT 'Walk-in',
    customer_phone TEXT NOT NULL DEFAULT '',
    ticket_id INTEGER,
    subtotal_cents INTEGER NOT NULL DEFAULT 0,
    discount_cents INTEGER NOT NULL DEFAULT 0,
    tax_rate_bps INTEGER NOT NULL DEFAULT 600,
    tax_cents INTEGER NOT NULL DEFAULT 0,
    deposit_cents INTEGER NOT NULL DEFAULT 0,
    total_cents INTEGER NOT NULL DEFAULT 0,
    payment_method TEXT NOT NULL CHECK(payment_method IN ('cash', 'card', 'check', 'split')),
    cash_tendered_cents INTEGER NOT NULL DEFAULT 0,
    card_cents INTEGER NOT NULL DEFAULT 0,
    check_cents INTEGER NOT NULL DEFAULT 0,
    change_due_cents INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'completed' CHECK(status IN ('completed', 'refunded')),
    refunded_at TEXT NOT NULL DEFAULT '',
    refund_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pos_sales_created ON pos_sales(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS pos_sales_shift ON pos_sales(shift_id, id DESC);

CREATE TABLE IF NOT EXISTS pos_sale_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES pos_sales(id),
    line_no INTEGER NOT NULL,
    catalog_id INTEGER REFERENCES pos_catalog(id),
    sku TEXT NOT NULL DEFAULT '',
    barcode TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'General',
    qty INTEGER NOT NULL CHECK(qty > 0),
    unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0),
    discount_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_cents >= 0),
    taxable INTEGER NOT NULL DEFAULT 1,
    tax_cents INTEGER NOT NULL DEFAULT 0,
    deposit_cents INTEGER NOT NULL DEFAULT 0,
    line_total_cents INTEGER NOT NULL DEFAULT 0,
    stock_sku TEXT NOT NULL DEFAULT '',
    stock_bin TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS pos_sale_lines_sale ON pos_sale_lines(sale_id, line_no);

CREATE TABLE IF NOT EXISTS pos_held_carts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL DEFAULT '',
    customer_name TEXT NOT NULL DEFAULT 'Walk-in',
    items_json TEXT NOT NULL,
    order_discount_cents INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today_iso() -> str:
    return date.today().isoformat()


def init(con) -> None:
    con.executescript(DDL)


def format_money(cents_val: int | None) -> str:
    val = int(cents_val or 0)
    sign = "-" if val < 0 else ""
    return f"{sign}${Decimal(abs(val)) / Decimal(100):,.2f}"


def parse_cents(raw, *, allow_zero: bool = True, max_cents: int = 100_000_000_00) -> int:
    text = str(raw if raw is not None else "").strip().replace("$", "").replace(",", "")
    if not text:
        if allow_zero:
            return 0
        raise ValueError("Enter a dollar amount.")
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Enter a valid dollar amount.") from exc
    if not dec.is_finite() or dec < 0:
        raise ValueError("Dollar amounts cannot be negative.")
    scaled = int((dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if not allow_zero and scaled <= 0:
        raise ValueError("Amount must be greater than zero.")
    if scaled > max_cents:
        raise ValueError("Amount exceeds maximum allowed value.")
    return scaled


def parse_tax_rate_bps(raw, default_bps: int = 600) -> int:
    text = str(raw if raw is not None else "").strip().replace("%", "")
    if not text:
        return default_bps
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Enter a valid tax rate percentage (0 to 25).") from exc
    if not dec.is_finite() or dec < 0 or dec > Decimal("25"):
        raise ValueError("Tax rate must be between 0% and 25%.")
    return int((dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def current_pos_settings(settings: dict | None = None) -> dict:
    if settings is None:
        try:
            import office_settings
            settings = office_settings.existing()
        except Exception:
            settings = {}
    tax_raw = settings.get("POS_TAX_RATE_PCT") or os.environ.get("POS_TAX_RATE_PCT") or "6.0"
    try:
        tax_bps = parse_tax_rate_bps(tax_raw, default_bps=600)
    except ValueError:
        tax_bps = 600
    return {
        "tax_rate_bps": tax_bps,
        "tax_rate_pct": f"{Decimal(tax_bps) / Decimal(100):.2f}".rstrip("0").rstrip(".") or "0",
        "register_name": str(settings.get("POS_REGISTER_NAME") or "Main Register").strip() or "Main Register",
        "receipt_footer": str(settings.get("POS_RECEIPT_FOOTER") or "Thank you for your business!").strip(),
        "printer_mode": str(settings.get("POS_PRINTER_MODE") or "none").strip().lower() or "none",
        "printer_target": str(settings.get("POS_PRINTER_TARGET") or "").strip(),
        "drawer_kick": str(settings.get("POS_DRAWER_KICK") or "0").strip() == "1",
        "business_name": str(settings.get("OUTREACH_BUSINESS_NAME") or "El Grande").strip() or "El Grande",
        "location": str(settings.get("OUTREACH_LOCATION") or "").strip(),
        "phone": str(settings.get("OUTREACH_PHONE") or "").strip(),
        "website": str(settings.get("OUTREACH_WEBSITE") or "").strip(),
    }


def _clean_text(raw, label: str, *, max_len: int = 120, required: bool = False) -> str:
    val = re.sub(r"\s+", " ", str(raw or "")).strip()
    if required and not val:
        raise ValueError(f"{label} is required.")
    if len(val) > max_len:
        raise ValueError(f"{label} must be {max_len} characters or fewer.")
    return val


def _bool_flag(raw, default: int = 0) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return 1 if raw else 0
    s = str(raw).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return 1
    if s in ("0", "false", "no", "off", ""):
        return 0
    return default


# ----------------------------------------------------------------- catalog ----

def save_catalog_item(con, payload: dict) -> int:
    item_id = int(payload.get("id") or 0)
    sku = _clean_text(payload.get("sku"), "SKU", max_len=60, required=True).upper()
    barcode = _clean_text(payload.get("barcode"), "Barcode", max_len=64, required=False)
    name = _clean_text(payload.get("name"), "Product name", max_len=120, required=True)
    category = _clean_text(payload.get("category") or "General", "Category", max_len=60, required=True)
    price_cents = parse_cents(payload.get("price", payload.get("price_dollars", "0")), allow_zero=True)
    cost_cents = parse_cents(payload.get("cost", payload.get("cost_dollars", "0")), allow_zero=True)
    deposit_cents = parse_cents(payload.get("deposit", payload.get("deposit_dollars", "0")), allow_zero=True)
    taxable = _bool_flag(payload.get("taxable"), default=1)
    variable_price = _bool_flag(payload.get("variable_price"), default=0)
    track_stock = _bool_flag(payload.get("track_stock"), default=0)
    stock_sku = _clean_text(payload.get("stock_sku"), "Stock SKU", max_len=80, required=False)
    stock_bin = _clean_text(payload.get("stock_bin"), "Stock bin", max_len=80, required=False)
    quick_tile = _bool_flag(payload.get("quick_tile"), default=1)
    active = _bool_flag(payload.get("active"), default=1)

    if track_stock:
        if not stock_sku:
            stock_sku = sku
        exists_item = con.execute("SELECT sku FROM stock_items WHERE sku = ?", (stock_sku,)).fetchone()
        if not exists_item:
            raise ValueError(f"Stock SKU '{stock_sku}' does not exist in Inventory yet.")
        if not stock_bin:
            first_bin = con.execute(
                "SELECT bin FROM stock_balances WHERE sku = ? AND quantity > 0 ORDER BY quantity DESC LIMIT 1",
                (stock_sku,),
            ).fetchone()
            if first_bin:
                stock_bin = first_bin["bin"]
            else:
                any_bin = con.execute("SELECT code FROM stock_bins ORDER BY code LIMIT 1").fetchone()
                if any_bin:
                    stock_bin = any_bin["code"]
        if not stock_bin:
            raise ValueError("Choose an Inventory bin before enabling stock tracking.")
        exists_bin = con.execute("SELECT code FROM stock_bins WHERE code = ?", (stock_bin,)).fetchone()
        if not exists_bin:
            raise ValueError(f"Stock bin '{stock_bin}' does not exist in Inventory.")

    if barcode:
        dup = con.execute(
            "SELECT id FROM pos_catalog WHERE barcode = ? AND id <> ?",
            (barcode, item_id),
        ).fetchone()
        if dup:
            raise ValueError(f"Barcode '{barcode}' is already assigned to another POS product.")

    stamp = utc()
    if item_id > 0:
        con.execute(
            """UPDATE pos_catalog
               SET sku=?, barcode=?, name=?, category=?, price_cents=?, cost_cents=?,
                   taxable=?, deposit_cents=?, variable_price=?, track_stock=?,
                   stock_sku=?, stock_bin=?, quick_tile=?, active=?, updated_at=?
               WHERE id=?""",
            (
                sku, barcode, name, category, price_cents, cost_cents,
                taxable, deposit_cents, variable_price, track_stock,
                stock_sku, stock_bin, quick_tile, active, stamp, item_id,
            ),
        )
        return item_id

    existing_sku = con.execute("SELECT id FROM pos_catalog WHERE sku = ?", (sku,)).fetchone()
    if existing_sku:
        target_id = int(existing_sku["id"])
        con.execute(
            """UPDATE pos_catalog
               SET barcode=?, name=?, category=?, price_cents=?, cost_cents=?,
                   taxable=?, deposit_cents=?, variable_price=?, track_stock=?,
                   stock_sku=?, stock_bin=?, quick_tile=?, active=?, updated_at=?
               WHERE id=?""",
            (
                barcode, name, category, price_cents, cost_cents,
                taxable, deposit_cents, variable_price, track_stock,
                stock_sku, stock_bin, quick_tile, active, stamp, target_id,
            ),
        )
        return target_id

    cur = con.execute(
        """INSERT INTO pos_catalog
           (sku, barcode, name, category, price_cents, cost_cents, taxable,
            deposit_cents, variable_price, track_stock, stock_sku, stock_bin,
            quick_tile, active, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            sku, barcode, name, category, price_cents, cost_cents, taxable,
            deposit_cents, variable_price, track_stock, stock_sku, stock_bin,
            quick_tile, active, stamp,
        ),
    )
    return int(cur.lastrowid)


def toggle_catalog_item(con, item_id: int, active: bool) -> None:
    con.execute(
        "UPDATE pos_catalog SET active = ?, updated_at = ? WHERE id = ?",
        (1 if active else 0, utc(), int(item_id)),
    )


def sync_from_stock(con) -> int:
    """Import unlinked stock_items into pos_catalog so shop parts can be sold at POS."""
    items = con.execute("SELECT sku, description, unit FROM stock_items ORDER BY sku").fetchall()
    default_bin_row = con.execute("SELECT code FROM stock_bins ORDER BY code LIMIT 1").fetchone()
    default_bin = default_bin_row["code"] if default_bin_row else ""
    added = 0
    stamp = utc()
    for row in items:
        sku = row["sku"]
        exists = con.execute(
            "SELECT 1 FROM pos_catalog WHERE sku = ? OR stock_sku = ?",
            (sku.upper(), sku),
        ).fetchone()
        if exists:
            continue
        best_bin_row = con.execute(
            "SELECT bin FROM stock_balances WHERE sku = ? AND quantity > 0 ORDER BY quantity DESC LIMIT 1",
            (sku,),
        ).fetchone()
        chosen_bin = best_bin_row["bin"] if best_bin_row else default_bin
        last_cost_row = con.execute(
            "SELECT r.unit_cost_cents FROM stock_receipts r JOIN purchase_lines l ON l.id = r.line_id "
            "WHERE l.sku = ? ORDER BY r.id DESC LIMIT 1",
            (sku,),
        ).fetchone()
        cost_cents = int(last_cost_row["unit_cost_cents"]) if last_cost_row else 0
        # Default retail price to cost if known, otherwise $0.00 (variable so cashier enters price)
        price_cents = cost_cents
        variable = 1 if price_cents == 0 else 0
        con.execute(
            """INSERT INTO pos_catalog
               (sku, barcode, name, category, price_cents, cost_cents, taxable,
                deposit_cents, variable_price, track_stock, stock_sku, stock_bin,
                quick_tile, active, updated_at)
               VALUES (?, '', ?, 'Shop Parts', ?, ?, 1, 0, ?, ?, ?, ?, 1, 1, ?)""",
            (
                sku.upper(),
                row["description"][:120],
                price_cents,
                cost_cents,
                variable,
                1 if chosen_bin else 0,
                sku,
                chosen_bin,
                stamp,
            ),
        )
        added += 1
    return added


def _stock_on_hand(con, stock_sku: str, stock_bin: str) -> int | None:
    if not stock_sku:
        return None
    if stock_bin:
        row = con.execute(
            "SELECT quantity FROM stock_balances WHERE sku = ? AND bin = ?",
            (stock_sku, stock_bin),
        ).fetchone()
        qty_raw = int(row["quantity"]) if row else 0
    else:
        row = con.execute(
            "SELECT COALESCE(SUM(quantity), 0) AS q FROM stock_balances WHERE sku = ?",
            (stock_sku,),
        ).fetchone()
        qty_raw = int(row["q"]) if row else 0
    return qty_raw // stock.QTY_SCALE


def list_catalog(con, *, active_only: bool = True, category: str = "", search: str = "") -> list[dict]:
    clauses: list[str] = []
    params: list = []
    if active_only:
        clauses.append("active = 1")
    if category and category.lower() != "all":
        clauses.append("LOWER(category) = LOWER(?)")
        params.append(category.strip())
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(LOWER(name) LIKE LOWER(?) OR LOWER(sku) LIKE LOWER(?) OR LOWER(barcode) LIKE LOWER(?))")
        params.extend([like, like, like])
    sql = "SELECT * FROM pos_catalog"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY category ASC, name ASC"
    rows = [dict(r) for r in con.execute(sql, params).fetchall()]
    for item in rows:
        item["stock_on_hand"] = (
            _stock_on_hand(con, item["stock_sku"], item["stock_bin"])
            if item["track_stock"] and item["stock_sku"]
            else None
        )
    return rows


def catalog_categories(con) -> list[str]:
    rows = con.execute(
        "SELECT DISTINCT category FROM pos_catalog WHERE active = 1 ORDER BY category ASC"
    ).fetchall()
    return [r["category"] for r in rows]


def lookup_barcode(con, code: str) -> dict | None:
    cleaned = str(code or "").strip()
    if not cleaned:
        return None
    row = con.execute(
        """SELECT * FROM pos_catalog
           WHERE active = 1 AND (barcode = ? OR LOWER(sku) = LOWER(?))
           LIMIT 1""",
        (cleaned, cleaned),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["stock_on_hand"] = (
        _stock_on_hand(con, item["stock_sku"], item["stock_bin"])
        if item["track_stock"] and item["stock_sku"]
        else None
    )
    return item


# ------------------------------------------------------------------ shifts ----

def active_shift(con) -> dict | None:
    row = con.execute(
        "SELECT * FROM pos_shifts WHERE status = 'open' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def open_shift(
    con,
    *,
    cashier: str,
    opening_cash,
    register_name: str = "Main Register",
    notes: str = "",
) -> int:
    if active_shift(con):
        raise ValueError("A register shift is already open. Close it before opening a new one.")
    clean_cashier = _clean_text(cashier, "Cashier name", max_len=80, required=True)
    clean_reg = _clean_text(register_name or "Main Register", "Register name", max_len=60, required=True)
    clean_notes = _clean_text(notes, "Notes", max_len=300, required=False)
    opening_cents = parse_cents(opening_cash, allow_zero=True)
    cur = con.execute(
        """INSERT INTO pos_shifts
           (cashier, register_name, opened_at, status, opening_cash_cents, notes)
           VALUES (?, ?, ?, 'open', ?, ?)""",
        (clean_cashier, clean_reg, utc(), opening_cents, clean_notes),
    )
    return int(cur.lastrowid)


def record_cash_payout(con, payload: dict) -> int:
    shift = active_shift(con)
    if not shift:
        raise ValueError("Open a register shift before recording a cash payout or drop.")
    kind = str(payload.get("kind") or "payout").strip().lower()
    if kind not in ("payout", "drop", "cash_in"):
        raise ValueError("Choose payout, safe drop, or cash in.")
    payee = _clean_text(payload.get("payee"), "Payee / reason", max_len=100, required=True)
    invoice_ref = _clean_text(payload.get("invoice_ref"), "Reference / invoice #", max_len=60, required=False)
    notes = _clean_text(payload.get("notes"), "Notes", max_len=240, required=False)
    amount_cents = parse_cents(payload.get("amount"), allow_zero=False)

    cur = con.execute(
        """INSERT INTO pos_cash_payouts
           (shift_id, kind, payee, invoice_ref, amount_cents, notes, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (shift["id"], kind, payee, invoice_ref, amount_cents, notes, utc()),
    )
    payout_id = int(cur.lastrowid)

    # Mirror drawer cash movement in El Grande's Cashbook
    bank_ledger.init(con)
    cash_acc = bank_ledger.account_for_payment(con, "cash")
    signed = amount_cents if kind == "cash_in" else -amount_cents
    cat = {
        "payout": "pos_cash_payout",
        "drop": "pos_safe_drop",
        "cash_in": "pos_cash_in",
    }[kind]
    memo = f"POS {kind.replace('_', ' ')}: {payee}"
    if notes:
        memo = f"{memo} ({notes})"[:300]
    ledger_id = bank_ledger.entry(
        con,
        cash_acc,
        today_iso(),
        signed,
        cat,
        memo=memo,
        reference=invoice_ref[:100],
        source="pos",
        source_key=f"pos-payout-{payout_id}",
    )
    con.execute(
        "UPDATE pos_cash_payouts SET ledger_entry_id = ? WHERE id = ?",
        (ledger_id, payout_id),
    )
    return payout_id


def shift_summary(con, shift_id: int) -> dict:
    row = con.execute("SELECT * FROM pos_shifts WHERE id = ?", (int(shift_id),)).fetchone()
    if not row:
        raise ValueError("Shift not found.")
    shift = dict(row)

    sales_agg = con.execute(
        """SELECT
               COUNT(*) AS total_tx,
               SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed_tx,
               SUM(CASE WHEN status='refunded' THEN 1 ELSE 0 END) AS refunded_tx,
               COALESCE(SUM(CASE WHEN status='completed' THEN subtotal_cents ELSE 0 END), 0) AS subtotal_cents,
               COALESCE(SUM(CASE WHEN status='completed' THEN discount_cents ELSE 0 END), 0) AS discount_cents,
               COALESCE(SUM(CASE WHEN status='completed' THEN tax_cents ELSE 0 END), 0) AS tax_cents,
               COALESCE(SUM(CASE WHEN status='completed' THEN deposit_cents ELSE 0 END), 0) AS deposit_cents,
               COALESCE(SUM(CASE WHEN status='completed' THEN total_cents ELSE 0 END), 0) AS net_sales_cents,
               COALESCE(SUM(CASE WHEN status='refunded' THEN total_cents ELSE 0 END), 0) AS refunded_cents,
               COALESCE(SUM(CASE WHEN status='completed' THEN (cash_tendered_cents - change_due_cents) ELSE 0 END), 0) AS net_cash_sales_cents,
               COALESCE(SUM(CASE WHEN status='completed' THEN card_cents ELSE 0 END), 0) AS card_sales_cents,
               COALESCE(SUM(CASE WHEN status='completed' THEN check_cents ELSE 0 END), 0) AS check_sales_cents
           FROM pos_sales
           WHERE shift_id = ?""",
        (shift["id"],),
    ).fetchone()

    payout_rows = con.execute(
        "SELECT * FROM pos_cash_payouts WHERE shift_id = ? ORDER BY id DESC",
        (shift["id"],),
    ).fetchall()
    payouts = [dict(p) for p in payout_rows]
    cash_out_cents = sum(p["amount_cents"] for p in payouts if p["kind"] in ("payout", "drop"))
    cash_in_cents = sum(p["amount_cents"] for p in payouts if p["kind"] == "cash_in")

    net_cash_sales = int(sales_agg["net_cash_sales_cents"] or 0)
    expected_cash = int(shift["opening_cash_cents"]) + net_cash_sales + cash_in_cents - cash_out_cents

    return {
        "shift": shift,
        "completed_tx": int(sales_agg["completed_tx"] or 0),
        "refunded_tx": int(sales_agg["refunded_tx"] or 0),
        "subtotal_cents": int(sales_agg["subtotal_cents"] or 0),
        "discount_cents": int(sales_agg["discount_cents"] or 0),
        "tax_cents": int(sales_agg["tax_cents"] or 0),
        "deposit_cents": int(sales_agg["deposit_cents"] or 0),
        "net_sales_cents": int(sales_agg["net_sales_cents"] or 0),
        "refunded_cents": int(sales_agg["refunded_cents"] or 0),
        "net_cash_sales_cents": net_cash_sales,
        "card_sales_cents": int(sales_agg["card_sales_cents"] or 0),
        "check_sales_cents": int(sales_agg["check_sales_cents"] or 0),
        "cash_in_cents": cash_in_cents,
        "cash_out_cents": cash_out_cents,
        "expected_cash_cents": expected_cash,
        "payouts": payouts,
    }


def close_shift(con, shift_id: int, *, counted_cash, notes: str = "") -> dict:
    summary = shift_summary(con, shift_id)
    shift = summary["shift"]
    if shift["status"] != "open":
        raise ValueError("This shift is already closed.")
    counted_cents = parse_cents(counted_cash, allow_zero=True)
    expected_cents = summary["expected_cash_cents"]
    variance_cents = counted_cents - expected_cents
    clean_notes = _clean_text(notes, "Closing notes", max_len=300, required=False)
    combined_notes = (
        f"{shift['notes']} | Close: {clean_notes}".strip(" |")
        if shift["notes"] and clean_notes
        else (clean_notes or shift["notes"])
    )
    con.execute(
        """UPDATE pos_shifts
           SET status = 'closed',
               closed_at = ?,
               counted_cash_cents = ?,
               expected_cash_cents = ?,
               variance_cents = ?,
               notes = ?
           WHERE id = ?""",
        (utc(), counted_cents, expected_cents, variance_cents, combined_notes, shift["id"]),
    )
    return shift_summary(con, shift["id"])


def recent_shifts(con, limit: int = 20) -> list[dict]:
    rows = con.execute(
        "SELECT * FROM pos_shifts ORDER BY id DESC LIMIT ?",
        (int(limit),),
    ).fetchall()
    return [shift_summary(con, int(r["id"])) for r in rows]


# --------------------------------------------------------- cart & checkout ----

def calculate_cart(
    items: list[dict],
    *,
    tax_rate_bps: int = 600,
    order_discount_cents: int = 0,
) -> dict:
    if not items:
        raise ValueError("Add at least one item to the cart before checking out.")
    if order_discount_cents < 0:
        raise ValueError("Order discount cannot be negative.")

    computed_lines: list[dict] = []
    gross_subtotal = 0
    line_discounts_total = 0
    deposits_total = 0
    taxable_subtotal = 0

    for idx, raw in enumerate(items, start=1):
        name = _clean_text(raw.get("name"), f"Item #{idx} name", max_len=120, required=True)
        try:
            qty_val = int(raw.get("qty", 1))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid quantity for '{name}'.") from exc
        if qty_val <= 0 or qty_val > 10_000:
            raise ValueError(f"Quantity for '{name}' must be between 1 and 10,000.")

        if "unit_price_cents" in raw and raw["unit_price_cents"] is not None:
            unit_price = int(raw["unit_price_cents"])
            if unit_price < 0:
                raise ValueError(f"Price for '{name}' cannot be negative.")
        else:
            unit_price = parse_cents(raw.get("unit_price", "0"), allow_zero=True)

        if "discount_cents" in raw and raw["discount_cents"] is not None:
            line_disc = max(0, int(raw["discount_cents"]))
        else:
            line_disc = parse_cents(raw.get("discount", "0"), allow_zero=True)

        if "deposit_cents" in raw and raw["deposit_cents"] is not None:
            dep_unit = max(0, int(raw["deposit_cents"]))
        else:
            dep_unit = parse_cents(raw.get("deposit", "0"), allow_zero=True)

        taxable = _bool_flag(raw.get("taxable"), default=1)
        line_gross = unit_price * qty_val
        if line_disc > line_gross:
            line_disc = line_gross
        line_net = line_gross - line_disc
        line_deposit = dep_unit * qty_val

        gross_subtotal += line_gross
        line_discounts_total += line_disc
        deposits_total += line_deposit
        if taxable:
            taxable_subtotal += line_net

        computed_lines.append({
            "line_no": idx,
            "catalog_id": int(raw["catalog_id"]) if raw.get("catalog_id") else None,
            "sku": _clean_text(raw.get("sku"), "SKU", max_len=60, required=False),
            "barcode": _clean_text(raw.get("barcode"), "Barcode", max_len=64, required=False),
            "name": name,
            "category": _clean_text(raw.get("category") or "General", "Category", max_len=60, required=True),
            "qty": qty_val,
            "unit_price_cents": unit_price,
            "discount_cents": line_disc,
            "taxable": taxable,
            "tax_cents": 0,
            "deposit_cents": line_deposit,
            "line_net_cents": line_net,
            "line_total_cents": line_net + line_deposit,
            "stock_sku": _clean_text(raw.get("stock_sku"), "Stock SKU", max_len=80, required=False),
            "stock_bin": _clean_text(raw.get("stock_bin"), "Stock bin", max_len=80, required=False),
        })

    net_before_order_disc = gross_subtotal - line_discounts_total
    applied_order_disc = min(order_discount_cents, net_before_order_disc)

    # Proportionally reduce taxable base when an order-level discount applies
    if applied_order_disc > 0 and net_before_order_disc > 0 and taxable_subtotal > 0:
        taxable_share = Decimal(taxable_subtotal) / Decimal(net_before_order_disc)
        taxable_disc = int((Decimal(applied_order_disc) * taxable_share).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        taxable_base = max(0, taxable_subtotal - taxable_disc)
    else:
        taxable_base = taxable_subtotal

    total_tax = int(
        (Decimal(taxable_base) * Decimal(tax_rate_bps) / Decimal(10_000))
        .quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )

    # Allocate line tax estimates for reporting
    tax_remaining = total_tax
    taxable_lines = [ln for ln in computed_lines if ln["taxable"] and ln["line_net_cents"] > 0]
    for i, ln in enumerate(taxable_lines):
        if i == len(taxable_lines) - 1:
            ln["tax_cents"] = max(0, tax_remaining)
        else:
            share = int(
                (Decimal(total_tax) * Decimal(ln["line_net_cents"]) / Decimal(max(1, taxable_subtotal)))
                .quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
            ln["tax_cents"] = min(share, tax_remaining)
            tax_remaining -= ln["tax_cents"]
        ln["line_total_cents"] = ln["line_net_cents"] + ln["tax_cents"] + ln["deposit_cents"]

    total_discounts = line_discounts_total + applied_order_disc
    grand_total = (gross_subtotal - total_discounts) + total_tax + deposits_total

    return {
        "lines": computed_lines,
        "subtotal_cents": gross_subtotal,
        "discount_cents": total_discounts,
        "order_discount_cents": applied_order_disc,
        "tax_rate_bps": tax_rate_bps,
        "tax_cents": total_tax,
        "deposit_cents": deposits_total,
        "total_cents": grand_total,
    }


def _next_receipt_no(con) -> str:
    prefix = f"POS-{date.today().strftime('%Y%m%d')}-"
    row = con.execute(
        "SELECT receipt_no FROM pos_sales WHERE receipt_no LIKE ? ORDER BY id DESC LIMIT 1",
        (prefix + "%",),
    ).fetchone()
    seq = 1
    if row:
        try:
            seq = int(str(row["receipt_no"]).rsplit("-", 1)[-1]) + 1
        except ValueError:
            seq = 1
    return f"{prefix}{seq:04d}"


def complete_sale(con, payload: dict, *, settings: dict | None = None) -> dict:
    pos_cfg = current_pos_settings(settings)
    items = payload.get("items") or []
    if isinstance(items, str):
        items = json.loads(items)

    # Hydrate catalog metadata for items referenced by catalog_id
    hydrated: list[dict] = []
    for raw in items:
        entry = dict(raw)
        cid = int(entry.get("catalog_id") or 0)
        if cid > 0:
            cat_row = con.execute("SELECT * FROM pos_catalog WHERE id = ?", (cid,)).fetchone()
            if cat_row:
                entry.setdefault("sku", cat_row["sku"])
                entry.setdefault("barcode", cat_row["barcode"])
                entry.setdefault("name", cat_row["name"])
                entry.setdefault("category", cat_row["category"])
                if "unit_price_cents" not in entry and "unit_price" not in entry:
                    entry["unit_price_cents"] = cat_row["price_cents"]
                entry.setdefault("taxable", cat_row["taxable"])
                entry.setdefault("deposit_cents", cat_row["deposit_cents"])
                if cat_row["track_stock"]:
                    entry["stock_sku"] = cat_row["stock_sku"]
                    entry["stock_bin"] = cat_row["stock_bin"]
        hydrated.append(entry)

    tax_bps = (
        int(payload["tax_rate_bps"])
        if payload.get("tax_rate_bps") is not None
        else pos_cfg["tax_rate_bps"]
    )
    order_disc = (
        int(payload["order_discount_cents"])
        if payload.get("order_discount_cents") is not None
        else parse_cents(payload.get("order_discount", "0"), allow_zero=True)
    )
    calc = calculate_cart(hydrated, tax_rate_bps=tax_bps, order_discount_cents=order_disc)
    total_cents = calc["total_cents"]

    method = str(payload.get("payment_method") or "cash").strip().lower()
    if method not in ("cash", "card", "check", "split"):
        raise ValueError("Choose cash, card, check, or split payment.")

    cash_tendered = (
        int(payload["cash_tendered_cents"])
        if payload.get("cash_tendered_cents") is not None
        else parse_cents(payload.get("cash_tendered", "0"), allow_zero=True)
    )
    card_cents = (
        int(payload["card_cents"])
        if payload.get("card_cents") is not None
        else parse_cents(payload.get("card_amount", "0"), allow_zero=True)
    )
    check_cents = (
        int(payload["check_cents"])
        if payload.get("check_cents") is not None
        else parse_cents(payload.get("check_amount", "0"), allow_zero=True)
    )

    if method == "cash":
        if cash_tendered == 0 and total_cents > 0 and payload.get("exact_cash"):
            cash_tendered = total_cents
        if cash_tendered < total_cents:
            raise ValueError(
                f"Cash tendered ({format_money(cash_tendered)}) is less than total ({format_money(total_cents)})."
            )
        card_cents = 0
        check_cents = 0
        change_due = cash_tendered - total_cents
    elif method == "card":
        card_cents = total_cents
        cash_tendered = 0
        check_cents = 0
        change_due = 0
    elif method == "check":
        check_cents = total_cents
        cash_tendered = 0
        card_cents = 0
        change_due = 0
    else:  # split
        paid_total = cash_tendered + card_cents + check_cents
        if paid_total < total_cents:
            raise ValueError(
                f"Split tender ({format_money(paid_total)}) is less than total ({format_money(total_cents)})."
            )
        non_cash = card_cents + check_cents
        if non_cash > total_cents:
            raise ValueError("Card + check portion cannot exceed the sale total.")
        change_due = max(0, paid_total - total_cents)

    shift = active_shift(con)
    shift_id = shift["id"] if shift else None
    cashier = _clean_text(
        payload.get("cashier") or (shift["cashier"] if shift else "Operator"),
        "Cashier",
        max_len=80,
        required=False,
    ) or "Operator"
    customer_name = _clean_text(payload.get("customer_name") or "Walk-in", "Customer", max_len=100, required=False) or "Walk-in"
    customer_phone = _clean_text(payload.get("customer_phone"), "Phone", max_len=40, required=False)
    notes = _clean_text(payload.get("notes"), "Notes", max_len=300, required=False)
    ticket_id = int(payload["ticket_id"]) if payload.get("ticket_id") else None

    receipt_no = _next_receipt_no(con)
    stamp = utc()
    cur = con.execute(
        """INSERT INTO pos_sales
           (receipt_no, shift_id, cashier, customer_name, customer_phone, ticket_id,
            subtotal_cents, discount_cents, tax_rate_bps, tax_cents, deposit_cents,
            total_cents, payment_method, cash_tendered_cents, card_cents, check_cents,
            change_due_cents, status, notes, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)""",
        (
            receipt_no, shift_id, cashier, customer_name, customer_phone, ticket_id,
            calc["subtotal_cents"], calc["discount_cents"], calc["tax_rate_bps"],
            calc["tax_cents"], calc["deposit_cents"], total_cents,
            method, cash_tendered, card_cents, check_cents, change_due, notes, stamp,
        ),
    )
    sale_id = int(cur.lastrowid)

    for ln in calc["lines"]:
        line_cur = con.execute(
            """INSERT INTO pos_sale_lines
               (sale_id, line_no, catalog_id, sku, barcode, name, category, qty,
                unit_price_cents, discount_cents, taxable, tax_cents, deposit_cents,
                line_total_cents, stock_sku, stock_bin)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                sale_id, ln["line_no"], ln["catalog_id"], ln["sku"], ln["barcode"],
                ln["name"], ln["category"], ln["qty"], ln["unit_price_cents"],
                ln["discount_cents"], ln["taxable"], ln["tax_cents"], ln["deposit_cents"],
                ln["line_total_cents"], ln["stock_sku"], ln["stock_bin"],
            ),
        )
        line_id = int(line_cur.lastrowid)
        # Deduct linked warehouse inventory if stock-tracked
        if ln["stock_sku"] and ln["stock_bin"]:
            stock.add_movement(
                con,
                ln["stock_sku"],
                ln["stock_bin"],
                -int(ln["qty"]) * stock.QTY_SCALE,
                "adjustment",
                f"POS sale {receipt_no}",
                request=f"pos-sale-{sale_id}-{line_id}",
            )

    # Post income directly into El Grande's Money & Banks cashbook
    if total_cents > 0:
        bank_ledger.init(con)
        net_cash_received = cash_tendered - change_due
        non_cash_received = card_cents + check_cents
        sale_date = today_iso()
        if net_cash_received > 0:
            cash_acc = bank_ledger.account_for_payment(con, "cash")
            bank_ledger.entry(
                con,
                cash_acc,
                sale_date,
                net_cash_received,
                "pos_sale",
                memo=f"POS cash sale {receipt_no} ({customer_name})",
                reference=receipt_no,
                source="pos",
                source_key=f"pos-sale-{sale_id}-cash",
            )
        if non_cash_received > 0:
            bank_acc = bank_ledger.account_for_payment(con, "card")
            kind_lbl = "card" if card_cents and not check_cents else ("check" if check_cents and not card_cents else "card/check")
            bank_ledger.entry(
                con,
                bank_acc,
                sale_date,
                non_cash_received,
                "pos_sale",
                memo=f"POS {kind_lbl} sale {receipt_no} ({customer_name})",
                reference=receipt_no,
                source="pos",
                source_key=f"pos-sale-{sale_id}-bank",
            )

    if any(ln["stock_sku"] and ln["stock_bin"] for ln in calc["lines"]):
        try:
            import auto_reorder
            if auto_reorder.auto_order_enabled(settings):
                auto_reorder.run_auto_reorder(con, settings=settings)
        except Exception:
            pass

    return get_sale(con, sale_id)


def refund_sale(con, sale_id: int, *, reason: str = "Customer return") -> dict:
    sale_bundle = get_sale(con, sale_id)
    if not sale_bundle:
        raise ValueError("Sale not found.")
    sale = sale_bundle["sale"]
    lines = sale_bundle["lines"]
    if sale["status"] == "refunded":
        raise ValueError("This sale has already been refunded.")
    clean_reason = _clean_text(reason or "Customer return", "Refund reason", max_len=200, required=True)

    con.execute(
        "UPDATE pos_sales SET status = 'refunded', refunded_at = ?, refund_reason = ? WHERE id = ?",
        (utc(), clean_reason, sale["id"]),
    )

    # Restore any stock-tracked items back to their inventory bins
    for ln in lines:
        if ln["stock_sku"] and ln["stock_bin"]:
            stock.add_movement(
                con,
                ln["stock_sku"],
                ln["stock_bin"],
                int(ln["qty"]) * stock.QTY_SCALE,
                "adjustment",
                f"POS refund {sale['receipt_no']}: {clean_reason}"[:200],
                request=f"pos-refund-{sale['id']}-{ln['id']}",
            )

    # Post compensating cashbook outflow(s)
    if int(sale["total_cents"]) > 0:
        bank_ledger.init(con)
        net_cash = int(sale["cash_tendered_cents"]) - int(sale["change_due_cents"])
        non_cash = int(sale["card_cents"]) + int(sale["check_cents"])
        refund_date = today_iso()
        if net_cash > 0:
            cash_acc = bank_ledger.account_for_payment(con, "cash")
            bank_ledger.entry(
                con,
                cash_acc,
                refund_date,
                -net_cash,
                "pos_refund",
                memo=f"POS cash refund {sale['receipt_no']}: {clean_reason}"[:300],
                reference=sale["receipt_no"],
                source="pos",
                source_key=f"pos-refund-{sale['id']}-cash",
            )
        if non_cash > 0:
            bank_acc = bank_ledger.account_for_payment(con, "card")
            bank_ledger.entry(
                con,
                bank_acc,
                refund_date,
                -non_cash,
                "pos_refund",
                memo=f"POS card/check refund {sale['receipt_no']}: {clean_reason}"[:300],
                reference=sale["receipt_no"],
                source="pos",
                source_key=f"pos-refund-{sale['id']}-bank",
            )

    return get_sale(con, sale["id"])


# ----------------------------------------------------------- held tickets ----

def hold_cart(con, payload: dict) -> int:
    items = payload.get("items") or []
    if isinstance(items, str):
        items = json.loads(items)
    if not items:
        raise ValueError("Cannot hold an empty cart.")
    label = _clean_text(payload.get("label") or payload.get("customer_name") or "Held ticket", "Label", max_len=80, required=False) or "Held ticket"
    customer_name = _clean_text(payload.get("customer_name") or "Walk-in", "Customer", max_len=100, required=False) or "Walk-in"
    order_disc = int(payload.get("order_discount_cents") or 0)
    notes = _clean_text(payload.get("notes"), "Notes", max_len=240, required=False)
    cur = con.execute(
        """INSERT INTO pos_held_carts
           (label, customer_name, items_json, order_discount_cents, notes, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (label, customer_name, json.dumps(items), max(0, order_disc), notes, utc()),
    )
    return int(cur.lastrowid)


def list_held_carts(con) -> list[dict]:
    rows = con.execute("SELECT * FROM pos_held_carts ORDER BY id DESC").fetchall()
    out: list[dict] = []
    for r in rows:
        item = dict(r)
        try:
            item["items"] = json.loads(item["items_json"])
        except (TypeError, ValueError):
            item["items"] = []
        out.append(item)
    return out


def pop_held_cart(con, hold_id: int) -> dict | None:
    row = con.execute("SELECT * FROM pos_held_carts WHERE id = ?", (int(hold_id),)).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["items"] = json.loads(item["items_json"])
    except (TypeError, ValueError):
        item["items"] = []
    con.execute("DELETE FROM pos_held_carts WHERE id = ?", (int(hold_id),))
    return item


# ------------------------------------------------------ lookups & reports ----

def get_sale(con, sale_id: int) -> dict | None:
    row = con.execute("SELECT * FROM pos_sales WHERE id = ?", (int(sale_id),)).fetchone()
    if not row:
        return None
    lines = [
        dict(r)
        for r in con.execute(
            "SELECT * FROM pos_sale_lines WHERE sale_id = ? ORDER BY line_no ASC",
            (int(sale_id),),
        ).fetchall()
    ]
    return {"sale": dict(row), "lines": lines}


def recent_sales(
    con,
    *,
    limit: int = 50,
    start_date: str = "",
    end_date: str = "",
    shift_id: int | None = None,
) -> list[dict]:
    clauses: list[str] = []
    params: list = []
    if start_date:
        clauses.append("substr(created_at, 1, 10) >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("substr(created_at, 1, 10) <= ?")
        params.append(end_date)
    if shift_id:
        clauses.append("shift_id = ?")
        params.append(int(shift_id))
    sql = "SELECT * FROM pos_sales"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def sales_report(con, *, start_date: str = "", end_date: str = "") -> dict:
    clauses: list[str] = []
    params: list = []
    if start_date:
        clauses.append("substr(created_at, 1, 10) >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("substr(created_at, 1, 10) <= ?")
        params.append(end_date)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""

    agg = con.execute(
        f"""SELECT
                SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed_count,
                SUM(CASE WHEN status='refunded' THEN 1 ELSE 0 END) AS refunded_count,
                COALESCE(SUM(CASE WHEN status='completed' THEN subtotal_cents ELSE 0 END), 0) AS gross_cents,
                COALESCE(SUM(CASE WHEN status='completed' THEN discount_cents ELSE 0 END), 0) AS discount_cents,
                COALESCE(SUM(CASE WHEN status='completed' THEN tax_cents ELSE 0 END), 0) AS tax_cents,
                COALESCE(SUM(CASE WHEN status='completed' THEN deposit_cents ELSE 0 END), 0) AS deposit_cents,
                COALESCE(SUM(CASE WHEN status='completed' THEN total_cents ELSE 0 END), 0) AS net_sales_cents,
                COALESCE(SUM(CASE WHEN status='refunded' THEN total_cents ELSE 0 END), 0) AS refunded_cents,
                COALESCE(SUM(CASE WHEN status='completed' THEN (cash_tendered_cents - change_due_cents) ELSE 0 END), 0) AS cash_cents,
                COALESCE(SUM(CASE WHEN status='completed' THEN card_cents ELSE 0 END), 0) AS card_cents,
                COALESCE(SUM(CASE WHEN status='completed' THEN check_cents ELSE 0 END), 0) AS check_cents
            FROM pos_sales{where}""",
        params,
    ).fetchone()

    line_where = " WHERE s.status = 'completed'"
    line_params: list = []
    if start_date:
        line_where += " AND substr(s.created_at, 1, 10) >= ?"
        line_params.append(start_date)
    if end_date:
        line_where += " AND substr(s.created_at, 1, 10) <= ?"
        line_params.append(end_date)

    by_category = [
        dict(r)
        for r in con.execute(
            f"""SELECT l.category,
                       SUM(l.qty) AS units_sold,
                       SUM(l.line_total_cents) AS total_cents
                FROM pos_sale_lines l
                JOIN pos_sales s ON s.id = l.sale_id
                {line_where}
                GROUP BY l.category
                ORDER BY total_cents DESC""",
            line_params,
        ).fetchall()
    ]

    top_products = [
        dict(r)
        for r in con.execute(
            f"""SELECT l.sku, l.name, l.category,
                       SUM(l.qty) AS units_sold,
                       SUM(l.line_total_cents) AS total_cents
                FROM pos_sale_lines l
                JOIN pos_sales s ON s.id = l.sale_id
                {line_where}
                GROUP BY l.sku, l.name, l.category
                ORDER BY total_cents DESC
                LIMIT 25""",
            line_params,
        ).fetchall()
    ]

    completed_count = int(agg["completed_count"] or 0)
    net_sales = int(agg["net_sales_cents"] or 0)
    avg_ticket = (net_sales // completed_count) if completed_count > 0 else 0

    return {
        "start_date": start_date,
        "end_date": end_date,
        "completed_count": completed_count,
        "refunded_count": int(agg["refunded_count"] or 0),
        "gross_cents": int(agg["gross_cents"] or 0),
        "discount_cents": int(agg["discount_cents"] or 0),
        "tax_cents": int(agg["tax_cents"] or 0),
        "deposit_cents": int(agg["deposit_cents"] or 0),
        "net_sales_cents": net_sales,
        "refunded_cents": int(agg["refunded_cents"] or 0),
        "cash_cents": int(agg["cash_cents"] or 0),
        "card_cents": int(agg["card_cents"] or 0),
        "check_cents": int(agg["check_cents"] or 0),
        "avg_ticket_cents": avg_ticket,
        "by_category": by_category,
        "top_products": top_products,
    }


def today_pos_metrics(con) -> dict:
    today = today_iso()
    rep = sales_report(con, start_date=today, end_date=today)
    shift = active_shift(con)
    return {
        "today_sales_cents": rep["net_sales_cents"],
        "today_tx_count": rep["completed_count"],
        "shift_open": shift is not None,
        "shift_cashier": shift["cashier"] if shift else "",
    }
