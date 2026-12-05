"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved.

Native Stripe, Square, and PayPal REST API checkout & payment-sync engine
for El Grande (stdlib-only, zero extra Python packages required).

Security guarantees:
- Only connects to fixed official HTTPS gateway hosts (no user-supplied URLs).
- Gateway secrets stay strictly in server-side settings/environment and are
  never rendered into HTML, receipts, logs, or backups.
- Payment status synchronization records customer_payments idempotently so
  repeated polls can never double-credit an invoice or cashbook entry.
"""

from __future__ import annotations

import base64
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import os
import secrets
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import customer_payments

DDL = """
CREATE TABLE IF NOT EXISTS gateway_checkouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL CHECK(provider IN ('stripe', 'square', 'paypal')),
    external_id TEXT NOT NULL,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('ticket', 'pos_sale')),
    target_id INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
    currency TEXT NOT NULL DEFAULT 'USD',
    checkout_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'paid', 'expired', 'failed')),
    paid_at TEXT NOT NULL DEFAULT '',
    payment_ref TEXT NOT NULL DEFAULT '',
    customer_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(provider, external_id)
);
CREATE INDEX IF NOT EXISTS gateway_checkouts_target
    ON gateway_checkouts(target_kind, target_id, id DESC);
CREATE INDEX IF NOT EXISTS gateway_checkouts_status
    ON gateway_checkouts(status, id DESC);
"""

PROVIDERS = ("stripe", "square", "paypal")
PROVIDER_LABELS = {
    "stripe": "Stripe",
    "square": "Square",
    "paypal": "PayPal",
}

STRIPE_API = "https://api.stripe.com/v1"
SQUARE_API = {
    "production": "https://connect.squareup.com/v2",
    "sandbox": "https://connect.squareupsandbox.com/v2",
}
PAYPAL_API = {
    "production": "https://api-m.paypal.com",
    "sandbox": "https://api-m.sandbox.paypal.com",
}


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(con) -> None:
    con.executescript(DDL)


def _cfg(settings: dict | None = None) -> dict:
    if settings is None:
        try:
            import office_settings
            settings = office_settings.existing()
        except Exception:
            settings = {}

    def pick(key: str, default: str = "") -> str:
        v = str(settings.get(key) or os.environ.get(key) or "").strip()
        return v or default

    return {
        "default_provider": pick("PAYMENT_GATEWAY_DEFAULT").lower(),
        "return_url": pick("PAYMENT_RETURN_URL", "https://example.com/payment-complete"),
        "stripe_key": pick("STRIPE_SECRET_KEY"),
        "square_token": pick("SQUARE_ACCESS_TOKEN"),
        "square_location": pick("SQUARE_LOCATION_ID"),
        "square_env": "sandbox" if pick("SQUARE_ENV", "production").lower() == "sandbox" else "production",
        "paypal_client_id": pick("PAYPAL_CLIENT_ID"),
        "paypal_secret": pick("PAYPAL_CLIENT_SECRET"),
        "paypal_env": "sandbox" if pick("PAYPAL_ENV", "production").lower() == "sandbox" else "production",
        "business_name": pick("OUTREACH_BUSINESS_NAME", "El Grande"),
    }


def _safe_https_url(raw: str) -> str:
    url = str(raw or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Gateway did not return a valid HTTPS checkout link.")
    return url


def configured_providers(settings: dict | None = None) -> dict:
    cfg = _cfg(settings)
    ready = {
        "stripe": bool(cfg["stripe_key"]),
        "square": bool(cfg["square_token"] and cfg["square_location"]),
        "paypal": bool(cfg["paypal_client_id"] and cfg["paypal_secret"]),
    }
    enabled = [p for p in PROVIDERS if ready[p]]
    chosen = cfg["default_provider"] if cfg["default_provider"] in enabled else (enabled[0] if enabled else "")
    return {
        "ready": ready,
        "enabled": enabled,
        "default": chosen,
        "any_ready": bool(enabled),
    }


def _default_http(method: str, url: str, headers: dict, body: bytes | None = None, timeout: int = 15) -> tuple[int, dict]:
    parsed = urlsplit(url)
    allowed_hosts = {
        "api.stripe.com",
        "connect.squareup.com",
        "connect.squareupsandbox.com",
        "api-m.paypal.com",
        "api-m.sandbox.paypal.com",
    }
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise ValueError("Refused outbound request to non-gateway host.")
    req = Request(url, data=body, headers=headers, method=method.upper())
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(err_body)
        except ValueError:
            err_json = {"message": err_body[:240]}
        detail = (
            (err_json.get("error") or {}).get("message")
            if isinstance(err_json.get("error"), dict)
            else err_json.get("message") or err_json.get("error_description") or str(exc)
        )
        raise ValueError(f"Payment gateway HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise ValueError(f"Could not reach payment gateway: {exc.reason}") from exc


# --------------------------------------------------------------- Stripe API ----

def _stripe_create_checkout(cfg: dict, *, title: str, amount_cents: int, reference: str,
                            customer_email: str, http_fn) -> tuple[str, str]:
    ret = cfg["return_url"]
    if not ret.startswith("https://"):
        ret = "https://example.com/payment-complete"
    form_fields = {
        "mode": "payment",
        "success_url": ret,
        "cancel_url": ret,
        "client_reference_id": reference,
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": str(int(amount_cents)),
        "line_items[0][price_data][product_data][name]": title[:120],
        "metadata[el_grande_ref]": reference,
    }
    if customer_email:
        form_fields["customer_email"] = customer_email
    headers = {
        "Authorization": f"Bearer {cfg['stripe_key']}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    _, data = http_fn("POST", f"{STRIPE_API}/checkout/sessions", headers, urlencode(form_fields).encode("utf-8"))
    session_id = str(data.get("id") or "").strip()
    url = _safe_https_url(data.get("url") or "")
    if not session_id:
        raise ValueError("Stripe did not return a checkout session ID.")
    return session_id, url


def _stripe_check_status(cfg: dict, external_id: str, http_fn) -> tuple[str, str]:
    headers = {"Authorization": f"Bearer {cfg['stripe_key']}"}
    _, data = http_fn("GET", f"{STRIPE_API}/checkout/sessions/{external_id}", headers, None)
    pay_status = str(data.get("payment_status") or "").lower()
    sess_status = str(data.get("status") or "").lower()
    if pay_status == "paid":
        ref = str(data.get("payment_intent") or external_id)
        return "paid", ref
    if sess_status == "expired":
        return "expired", ""
    return "pending", ""


# --------------------------------------------------------------- Square API ----

def _square_create_checkout(cfg: dict, *, title: str, amount_cents: int, reference: str,
                            customer_email: str, http_fn) -> tuple[str, str]:
    base_url = SQUARE_API[cfg["square_env"]]
    payload = {
        "idempotency_key": f"elg-{reference}-{secrets.token_hex(6)}",
        "quick_pay": {
            "name": title[:200],
            "price_money": {
                "amount": int(amount_cents),
                "currency": "USD",
            },
            "location_id": cfg["square_location"],
        },
        "checkout_options": {
            "ask_for_shipping_address": False,
        },
    }
    if customer_email:
        payload["pre_populated_data"] = {"buyer_email": customer_email}
    headers = {
        "Authorization": f"Bearer {cfg['square_token']}",
        "Square-Version": "2024-05-15",
        "Content-Type": "application/json",
    }
    _, data = http_fn("POST", f"{base_url}/online-checkout/payment-links", headers, json.dumps(payload).encode("utf-8"))
    link_obj = data.get("payment_link") or {}
    order_id = str(link_obj.get("order_id") or link_obj.get("id") or "").strip()
    url = _safe_https_url(link_obj.get("long_url") or link_obj.get("url") or "")
    if not order_id:
        raise ValueError("Square did not return a payment link order ID.")
    return order_id, url


def _square_check_status(cfg: dict, external_id: str, http_fn) -> tuple[str, str]:
    base_url = SQUARE_API[cfg["square_env"]]
    headers = {
        "Authorization": f"Bearer {cfg['square_token']}",
        "Square-Version": "2024-05-15",
    }
    _, data = http_fn("GET", f"{base_url}/orders/{external_id}", headers, None)
    order = data.get("order") or {}
    state = str(order.get("state") or "").upper()
    tenders = order.get("tenders") or []
    if state == "COMPLETED" or any(str(t.get("type") or "") for t in tenders):
        ref = str((tenders[0].get("payment_id") or tenders[0].get("id")) if tenders else external_id)
        return "paid", ref
    if state == "CANCELED":
        return "expired", ""
    return "pending", ""


# --------------------------------------------------------------- PayPal API ----

def _paypal_access_token(cfg: dict, http_fn) -> str:
    base_url = PAYPAL_API[cfg["paypal_env"]]
    raw_auth = f"{cfg['paypal_client_id']}:{cfg['paypal_secret']}".encode("utf-8")
    headers = {
        "Authorization": "Basic " + base64.b64encode(raw_auth).decode("ascii"),
        "Content-Type": "application/x-www-form-urlencoded",
    }
    _, data = http_fn("POST", f"{base_url}/v1/oauth2/token", headers, b"grant_type=client_credentials")
    token = str(data.get("access_token") or "").strip()
    if not token:
        raise ValueError("PayPal authentication did not return an access token.")
    return token


def _paypal_create_checkout(cfg: dict, *, title: str, amount_cents: int, reference: str,
                            customer_email: str, http_fn) -> tuple[str, str]:
    base_url = PAYPAL_API[cfg["paypal_env"]]
    token = _paypal_access_token(cfg, http_fn)
    amount_str = f"{Decimal(int(amount_cents)) / Decimal(100):.2f}"
    ret = cfg["return_url"] if cfg["return_url"].startswith("https://") else "https://example.com/payment-complete"
    payload = {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "reference_id": reference[:127],
                "description": title[:127],
                "amount": {"currency_code": "USD", "value": amount_str},
            }
        ],
        "application_context": {
            "brand_name": cfg["business_name"][:127],
            "return_url": ret,
            "cancel_url": ret,
            "user_action": "PAY_NOW",
        },
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    _, data = http_fn("POST", f"{base_url}/v2/checkout/orders", headers, json.dumps(payload).encode("utf-8"))
    order_id = str(data.get("id") or "").strip()
    approve = next((ln.get("href") for ln in (data.get("links") or []) if ln.get("rel") in ("approve", "payer-action")), "")
    url = _safe_https_url(approve)
    if not order_id:
        raise ValueError("PayPal did not return an order ID.")
    return order_id, url


def _paypal_check_status(cfg: dict, external_id: str, http_fn) -> tuple[str, str]:
    base_url = PAYPAL_API[cfg["paypal_env"]]
    token = _paypal_access_token(cfg, http_fn)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    _, data = http_fn("GET", f"{base_url}/v2/checkout/orders/{external_id}", headers, None)
    status = str(data.get("status") or "").upper()
    if status == "APPROVED":
        # Customer approved on PayPal; capture funds now
        _, cap = http_fn("POST", f"{base_url}/v2/checkout/orders/{external_id}/capture", headers, b"{}")
        status = str(cap.get("status") or "").upper()
        data = cap
    if status == "COMPLETED":
        return "paid", external_id
    if status in ("VOIDED", "EXPIRED"):
        return "expired", ""
    return "pending", ""


# -------------------------------------------------------- High-level flows ----

def _resolve_provider(requested: str | None, settings: dict | None) -> str:
    state = configured_providers(settings)
    chosen = str(requested or state["default"] or "").strip().lower()
    if chosen not in PROVIDERS:
        raise ValueError("Connect Stripe, Square, or PayPal under Settings -> Online Payment Gateways first.")
    if not state["ready"].get(chosen):
        raise ValueError(f"{PROVIDER_LABELS[chosen]} is not configured yet under Settings -> Online Payment Gateways.")
    return chosen


def latest_checkout(con, target_kind: str, target_id: int) -> dict | None:
    init(con)
    row = con.execute(
        """SELECT * FROM gateway_checkouts
           WHERE target_kind = ? AND target_id = ?
           ORDER BY id DESC LIMIT 1""",
        (target_kind, int(target_id)),
    ).fetchone()
    return dict(row) if row else None


def create_ticket_checkout(con, ticket_id: int, *, provider: str | None = None,
                           settings: dict | None = None, http_fn=None) -> dict:
    """Create (or reuse matching pending) live Stripe/Square/PayPal link for a finalized ticket."""
    init(con)
    ticket = con.execute("SELECT * FROM tickets WHERE id = ?", (int(ticket_id),)).fetchone()
    if ticket is None:
        raise LookupError("Ticket not found.")
    if not ticket["finalized_at"]:
        raise ValueError("Finish the job first before creating an online checkout link.")
    bal = customer_payments.balance(con, int(ticket_id))
    due_dec = Decimal(str(bal["due"]))
    if due_dec <= 0:
        raise ValueError("This invoice is already paid in full.")
    amount_cents = int((due_dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    chosen = _resolve_provider(provider, settings)
    existing = con.execute(
        """SELECT * FROM gateway_checkouts
           WHERE target_kind = 'ticket' AND target_id = ?
             AND provider = ? AND amount_cents = ? AND status = 'pending'
           ORDER BY id DESC LIMIT 1""",
        (int(ticket_id), chosen, amount_cents),
    ).fetchone()
    if existing:
        return dict(existing)

    cfg = _cfg(settings)
    client = http_fn or _default_http
    inv_num = f"ABD-{int(ticket_id):06d}"
    title = f"Invoice {inv_num} — {cfg['business_name']}"
    customer_email = str(ticket["customer_email"] or "").strip() if "customer_email" in ticket.keys() else ""
    ref = f"ticket-{int(ticket_id)}-{amount_cents}"

    if chosen == "stripe":
        ext_id, url = _stripe_create_checkout(cfg, title=title, amount_cents=amount_cents,
                                              reference=ref, customer_email=customer_email, http_fn=client)
    elif chosen == "square":
        ext_id, url = _square_create_checkout(cfg, title=title, amount_cents=amount_cents,
                                              reference=ref, customer_email=customer_email, http_fn=client)
    else:
        ext_id, url = _paypal_create_checkout(cfg, title=title, amount_cents=amount_cents,
                                              reference=ref, customer_email=customer_email, http_fn=client)

    stamp = utc()
    cur = con.execute(
        """INSERT INTO gateway_checkouts
           (provider, external_id, target_kind, target_id, amount_cents, currency,
            checkout_url, status, customer_email, created_at, updated_at)
           VALUES (?, ?, 'ticket', ?, ?, 'USD', ?, 'pending', ?, ?, ?)""",
        (chosen, ext_id, int(ticket_id), amount_cents, url, customer_email, stamp, stamp),
    )
    row = con.execute("SELECT * FROM gateway_checkouts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def create_pos_checkout(con, sale_id: int, *, provider: str | None = None,
                        settings: dict | None = None, http_fn=None) -> dict:
    """Create a live Stripe/Square/PayPal checkout link for a POS receipt."""
    init(con)
    sale = con.execute("SELECT * FROM pos_sales WHERE id = ?", (int(sale_id),)).fetchone()
    if sale is None:
        raise LookupError("POS sale not found.")
    amount_cents = int(sale["total_cents"] or 0)
    if amount_cents <= 0:
        raise ValueError("POS sale total must be greater than zero.")

    chosen = _resolve_provider(provider, settings)
    existing = con.execute(
        """SELECT * FROM gateway_checkouts
           WHERE target_kind = 'pos_sale' AND target_id = ?
             AND provider = ? AND amount_cents = ? AND status = 'pending'
           ORDER BY id DESC LIMIT 1""",
        (int(sale_id), chosen, amount_cents),
    ).fetchone()
    if existing:
        return dict(existing)

    cfg = _cfg(settings)
    client = http_fn or _default_http
    title = f"POS Receipt {sale['receipt_no']} — {cfg['business_name']}"
    ref = f"pos-{int(sale_id)}-{amount_cents}"

    if chosen == "stripe":
        ext_id, url = _stripe_create_checkout(cfg, title=title, amount_cents=amount_cents,
                                              reference=ref, customer_email="", http_fn=client)
    elif chosen == "square":
        ext_id, url = _square_create_checkout(cfg, title=title, amount_cents=amount_cents,
                                              reference=ref, customer_email="", http_fn=client)
    else:
        ext_id, url = _paypal_create_checkout(cfg, title=title, amount_cents=amount_cents,
                                              reference=ref, customer_email="", http_fn=client)

    stamp = utc()
    cur = con.execute(
        """INSERT INTO gateway_checkouts
           (provider, external_id, target_kind, target_id, amount_cents, currency,
            checkout_url, status, customer_email, created_at, updated_at)
           VALUES (?, ?, 'pos_sale', ?, ?, 'USD', ?, 'pending', '', ?, ?)""",
        (chosen, ext_id, int(sale_id), amount_cents, url, stamp, stamp),
    )
    row = con.execute("SELECT * FROM gateway_checkouts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def sync_pending_checkouts(con, *, ticket_id: int | None = None,
                           settings: dict | None = None, http_fn=None) -> dict:
    """Poll Stripe/Square/PayPal for pending checkouts and auto-record paid invoices."""
    init(con)
    cfg = _cfg(settings)
    ready = configured_providers(settings)["ready"]
    client = http_fn or _default_http

    if ticket_id is not None:
        rows = con.execute(
            """SELECT * FROM gateway_checkouts
               WHERE status = 'pending' AND target_kind = 'ticket' AND target_id = ?
               ORDER BY id ASC""",
            (int(ticket_id),),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT * FROM gateway_checkouts WHERE status = 'pending' ORDER BY id ASC LIMIT 50"
        ).fetchall()

    checked = 0
    paid_count = 0
    expired_count = 0
    errors: list[str] = []

    for row in rows:
        prov = row["provider"]
        if not ready.get(prov):
            continue
        checked += 1
        try:
            if prov == "stripe":
                new_status, ref = _stripe_check_status(cfg, row["external_id"], client)
            elif prov == "square":
                new_status, ref = _square_check_status(cfg, row["external_id"], client)
            else:
                new_status, ref = _paypal_check_status(cfg, row["external_id"], client)
        except Exception as exc:
            errors.append(f"{prov} #{row['id']}: {exc}")
            continue

        now = utc()
        if new_status == "paid":
            pay_ref = f"{prov}:{ref or row['external_id']}"[:100]
            con.execute(
                """UPDATE gateway_checkouts
                   SET status = 'paid', paid_at = ?, payment_ref = ?, updated_at = ?
                   WHERE id = ?""",
                (now, pay_ref, now, row["id"]),
            )
            if row["target_kind"] == "ticket":
                # Idempotency guard: never double-record the same gateway payment ref
                already = con.execute(
                    """SELECT 1 FROM customer_payments
                       WHERE ticket_id = ? AND reference = ? AND voided_at IS NULL""",
                    (row["target_id"], pay_ref),
                ).fetchone()
                if not already:
                    bal = customer_payments.balance(con, int(row["target_id"]))
                    if bal["due"] > 0:
                        amt_dollars = f"{Decimal(int(row['amount_cents'])) / Decimal(100):.2f}"
                        customer_payments.record(
                            con,
                            int(row["target_id"]),
                            {
                                "amount_received": amt_dollars,
                                "method": "card",
                                "paid_on": date.today().isoformat(),
                                "reference": pay_ref,
                            },
                        )
            paid_count += 1
        elif new_status == "expired":
            con.execute(
                "UPDATE gateway_checkouts SET status = 'expired', updated_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            expired_count += 1

    return {
        "checked": checked,
        "paid": paid_count,
        "expired": expired_count,
        "errors": errors,
    }
