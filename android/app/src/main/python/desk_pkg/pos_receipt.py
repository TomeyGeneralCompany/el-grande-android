"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved.

Thermal 80mm receipt formatting, printable HTML receipt view, and optional
raw ESC/POS receipt printing & cash drawer kick over network TCP:9100,
Linux USB printer device (/dev/usb/lp0), or python-escpos USB.
"""

from __future__ import annotations

from decimal import Decimal
import html
from pathlib import Path
import socket
import textwrap

import pos_store

ESC_INIT = b"\x1b@"
ESC_ALIGN_LEFT = b"\x1ba\x00"
ESC_ALIGN_CENTER = b"\x1ba\x01"
ESC_BOLD_ON = b"\x1bE\x01"
ESC_BOLD_OFF = b"\x1bE\x00"
GS_CUT_PARTIAL = b"\x1dV\x42\x00"
# Standard Epson/Star cash drawer pulse on pin 2 (m=0, t1=25, t2=250)
ESC_DRAWER_KICK = b"\x1bp\x00\x19\xfa"


def _fmt(cents: int | None) -> str:
    return pos_store.format_money(cents)


def _lr(left: str, right: str, width: int = 42) -> str:
    left_s = str(left or "")
    right_s = str(right or "")
    gap = width - len(left_s) - len(right_s)
    if gap >= 1:
        return left_s + (" " * gap) + right_s
    trim = max(1, width - len(right_s) - 1)
    return left_s[:trim] + " " + right_s


def render_receipt_text(sale: dict, lines: list[dict], settings: dict | None = None, width: int = 42) -> str:
    cfg = pos_store.current_pos_settings(settings)
    rule = "-" * width
    dbl = "=" * width
    out: list[str] = []

    out.append(cfg["business_name"].center(width))
    if cfg["location"]:
        out.append(cfg["location"][:width].center(width))
    if cfg["phone"]:
        out.append(cfg["phone"][:width].center(width))
    if cfg["website"]:
        out.append(cfg["website"][:width].center(width))
    out.append(dbl)
    out.append(_lr("Receipt:", sale["receipt_no"], width))
    out.append(_lr("Date:", str(sale["created_at"]).replace("T", " "), width))
    out.append(_lr("Cashier:", sale.get("cashier") or "Operator", width))
    if sale.get("customer_name") and sale["customer_name"] != "Walk-in":
        out.append(_lr("Customer:", sale["customer_name"], width))
    if sale.get("status") == "refunded":
        out.append("*** REFUNDED ***".center(width))
    out.append(rule)

    for ln in lines:
        title = ln["name"]
        qty = int(ln["qty"])
        unit_s = _fmt(ln["unit_price_cents"])
        line_net = int(ln["unit_price_cents"]) * qty - int(ln["discount_cents"])
        wrapped = textwrap.wrap(title, width=width) or [title]
        out.append(wrapped[0])
        for extra in wrapped[1:]:
            out.append("  " + extra[: width - 2])
        out.append(_lr(f"  {qty} x {unit_s}", _fmt(line_net), width))
        if int(ln.get("discount_cents") or 0) > 0:
            out.append(_lr("  Discount", "-" + _fmt(ln["discount_cents"]), width))
        if int(ln.get("deposit_cents") or 0) > 0:
            out.append(_lr("  Deposit", _fmt(ln["deposit_cents"]), width))

    out.append(rule)
    out.append(_lr("Subtotal", _fmt(sale["subtotal_cents"]), width))
    if int(sale.get("discount_cents") or 0) > 0:
        out.append(_lr("Discounts", "-" + _fmt(sale["discount_cents"]), width))
    tax_pct = f"{Decimal(int(sale.get('tax_rate_bps') or 0)) / Decimal(100):.2f}".rstrip("0").rstrip(".") or "0"
    out.append(_lr(f"Tax ({tax_pct}%)", _fmt(sale["tax_cents"]), width))
    if int(sale.get("deposit_cents") or 0) > 0:
        out.append(_lr("Deposits", _fmt(sale["deposit_cents"]), width))
    out.append(dbl)
    out.append(_lr("TOTAL", _fmt(sale["total_cents"]), width))
    out.append(rule)

    method = str(sale.get("payment_method") or "cash").upper()
    out.append(_lr("Payment", method, width))
    if int(sale.get("cash_tendered_cents") or 0) > 0:
        out.append(_lr("Cash Tendered", _fmt(sale["cash_tendered_cents"]), width))
    if int(sale.get("card_cents") or 0) > 0:
        out.append(_lr("Card", _fmt(sale["card_cents"]), width))
    if int(sale.get("check_cents") or 0) > 0:
        out.append(_lr("Check", _fmt(sale["check_cents"]), width))
    if int(sale.get("change_due_cents") or 0) > 0:
        out.append(_lr("Change Due", _fmt(sale["change_due_cents"]), width))

    out.append("")
    footer = cfg["receipt_footer"] or "Thank you for your business!"
    for line in textwrap.wrap(footer, width=width):
        out.append(line.center(width))
    out.append("")
    return "\n".join(out)


def build_escpos_bytes(
    sale: dict,
    lines: list[dict],
    settings: dict | None = None,
    *,
    open_drawer: bool = False,
) -> bytes:
    text = render_receipt_text(sale, lines, settings=settings, width=42)
    payload = bytearray(ESC_INIT + ESC_ALIGN_LEFT)
    payload.extend(text.encode("ascii", errors="replace"))
    payload.extend(b"\n\n\n")
    payload.extend(GS_CUT_PARTIAL)
    if open_drawer:
        payload.extend(ESC_DRAWER_KICK)
    return bytes(payload)


def _send_raw_bytes(raw: bytes, settings: dict | None = None) -> str:
    cfg = pos_store.current_pos_settings(settings)
    mode = cfg["printer_mode"]
    target = cfg["printer_target"]
    if mode in ("", "none"):
        raise ValueError("No thermal printer configured. Configure under Settings -> Point of Sale.")

    if mode == "network":
        if ":" in target:
            host, port_s = target.rsplit(":", 1)
            port = int(port_s)
        else:
            host, port = target, 9100
        if not host:
            raise ValueError("Enter a thermal printer IP address or hostname.")
        with socket.create_connection((host, port), timeout=5) as sock:
            sock.sendall(raw)
        return f"Sent to network thermal printer {host}:{port}."

    if mode == "usb_device":
        dev = Path(target or "/dev/usb/lp0")
        if not str(dev).startswith("/dev/"):
            raise ValueError("USB printer device path must start with /dev/ (for example /dev/usb/lp0).")
        with open(dev, "wb") as fh:
            fh.write(raw)
        return f"Sent to USB printer device {dev}."

    if mode == "usb_escpos":
        try:
            from escpos.printer import Usb  # type: ignore
        except ImportError as exc:
            raise ValueError("python-escpos is not installed. Use Network TCP:9100 or /dev/usb/lp0 mode, or install python-escpos.") from exc
        if ":" not in target:
            raise ValueError("USB ESC/POS target must be vendor_hex:product_hex (e.g. 0x04b8:0x0202).")
        vid_s, pid_s = target.split(":", 1)
        printer = Usb(int(vid_s, 0), int(pid_s, 0))
        try:
            printer._raw(raw)
        finally:
            try:
                printer.close()
            except Exception:
                pass
        return f"Sent to USB ESC/POS printer ({target})."

    raise ValueError(f"Unsupported printer mode: {mode}")


def print_escpos(sale: dict, lines: list[dict], settings: dict | None = None, *, open_drawer: bool | None = None) -> str:
    cfg = pos_store.current_pos_settings(settings)
    kick = cfg["drawer_kick"] if open_drawer is None else bool(open_drawer)
    raw = build_escpos_bytes(sale, lines, settings=settings, open_drawer=kick)
    return _send_raw_bytes(raw, settings=settings)


def kick_cash_drawer(settings: dict | None = None) -> str:
    return _send_raw_bytes(ESC_INIT + ESC_DRAWER_KICK, settings=settings)


def render_receipt_html(sale: dict, lines: list[dict], settings: dict | None = None, *, nonce: str = "") -> str:
    cfg = pos_store.current_pos_settings(settings)
    plain = render_receipt_text(sale, lines, settings=settings, width=42)
    esc = html.escape
    printer_ready = cfg["printer_mode"] not in ("", "none") and bool(cfg["printer_target"])
    script_attr = f' nonce="{esc(nonce)}"' if nonce else ""
    try:
        import payment_gateways
        gw_ready = payment_gateways.configured_providers(settings)["any_ready"]
    except Exception:
        gw_ready = False
    thermal_btn = (
        f'<button type="button" id="btn-thermal" data-sale="{int(sale["id"])}">Send to Thermal Printer</button>'
        if printer_ready
        else ""
    ) + (
        f' <button type="button" id="btn-paylink" data-sale="{int(sale["id"])}">Create Online Pay Link</button>'
        if gw_ready and sale.get("status") != "refunded"
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Receipt {esc(sale["receipt_no"])}</title>
<style>
  body {{ font-family: "Courier New", Courier, monospace; background: #f4f4f4; color: #111; margin: 0; padding: 20px; }}
  .toolbar {{ max-width: 340px; margin: 0 auto 14px; display: flex; gap: 8px; flex-wrap: wrap; font-family: system-ui, sans-serif; }}
  .toolbar a, .toolbar button {{
    background: #111; color: #fff; border: 0; border-radius: 6px; padding: 8px 12px;
    font-size: 13px; font-weight: 700; text-decoration: none; cursor: pointer;
  }}
  .toolbar a.back {{ background: #555; }}
  .paper {{
    max-width: 340px; margin: 0 auto; background: #fff; padding: 18px 14px;
    border: 1px solid #ddd; box-shadow: 0 2px 10px rgba(0,0,0,0.08);
  }}
  pre {{ margin: 0; font-size: 13px; line-height: 1.38; white-space: pre-wrap; }}
  #print-status {{ max-width: 340px; margin: 8px auto; font-family: system-ui, sans-serif; font-size: 13px; color: #111; }}
  @media print {{
    body {{ background: #fff; padding: 0; }}
    .toolbar, #print-status {{ display: none !important; }}
    .paper {{ border: 0; box-shadow: none; max-width: 80mm; padding: 4px; }}
  }}
</style>
</head>
<body>
  <div class="toolbar">
    <a class="back" href="/pos">&larr; Back to POS</a>
    <button type="button" id="btn-print">Print Receipt</button>
    {thermal_btn}
  </div>
  <div id="print-status"></div>
  <div class="paper"><pre>{esc(plain)}</pre></div>
  <script{script_attr}>
    document.getElementById("btn-print").addEventListener("click", function () {{ window.print(); }});
    var tb = document.getElementById("btn-thermal");
    if (tb) {{
      tb.addEventListener("click", function () {{
        var st = document.getElementById("print-status");
        st.textContent = "Sending to thermal printer...";
        fetch("/pos/api/print-receipt", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{sale_id: Number(tb.dataset.sale)}})
        }})
        .then(function (r) {{ return r.json().then(function (d) {{ return {{ok: r.ok, data: d}}; }}); }})
        .then(function (res) {{ st.textContent = res.ok ? (res.data.message || "Printed.") : (res.data.error || "Print failed."); }})
        .catch(function (e) {{ st.textContent = "Print error: " + e; }});
      }});
    }}
    var pb = document.getElementById("btn-paylink");
    if (pb) {{
      pb.addEventListener("click", function () {{
        var st = document.getElementById("print-status");
        st.textContent = "Creating online checkout link...";
        fetch("/pos/api/payment-link", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{sale_id: Number(pb.dataset.sale)}})
        }})
        .then(function (r) {{ return r.json().then(function (d) {{ return {{ok: r.ok, data: d}}; }}); }})
        .then(function (res) {{
          st.textContent = "";
          if (!res.ok) {{ st.textContent = res.data.error || "Could not create checkout link."; return; }}
          var a = document.createElement("a");
          a.href = res.data.checkout_url;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = "Open " + res.data.provider.toUpperCase() + " Checkout Link";
          st.appendChild(a);
        }})
        .catch(function (e) {{ st.textContent = "Gateway error: " + e; }});
      }});
    }}
  </script>
</body>
</html>"""
