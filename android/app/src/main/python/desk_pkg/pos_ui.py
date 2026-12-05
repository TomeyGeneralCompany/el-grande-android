"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved.

Native browser Point of Sale (POS) interface for El Grande.
Renders inside El Grande's existing shop_ui shell without altering theme colors
or loading external network assets.
"""

from __future__ import annotations

from datetime import date, timedelta
import html
import json

import pos_store
import shop_ui

esc = html.escape

POS_CSS = """
.pos-tabs{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}
.pos-tab{display:inline-block;padding:9px 14px;border-radius:8px;font-weight:700;text-decoration:none;border:1px solid rgba(255,255,255,.75)}
.pos-tab.active{text-decoration:underline;border-width:2px}
.pos-shift-bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-radius:10px;border:1px solid rgba(255,255,255,.55);margin-bottom:16px}
.pos-grid{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(320px,1fr);gap:16px;align-items:start}
@media(max-width:960px){.pos-grid{grid-template-columns:1fr}}
.pos-cats{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 12px}
.pos-cat-btn{padding:6px 11px;font-size:13px;cursor:pointer}
.pos-tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;max-height:430px;overflow:auto;padding:2px}
.pos-tile{display:flex;flex-direction:column;align-items:flex-start;justify-content:space-between;text-align:left;padding:12px;min-height:84px;cursor:pointer}
.pos-tile .t-name{font-weight:700;font-size:14px;line-height:1.25}
.pos-tile .t-meta{font-size:12px;opacity:.92;margin-top:4px}
.pos-tile .t-price{font-size:16px;font-weight:800;margin-top:6px}
.pos-cart-list{max-height:300px;overflow:auto;margin:8px 0 12px}
.pos-cart-row{display:grid;grid-template-columns:minmax(0,1fr) auto auto auto;gap:8px;align-items:center;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.45)}
.pos-qty-ctl{display:inline-flex;align-items:center;gap:4px}
.pos-qty-ctl button{padding:3px 9px;min-width:28px}
.pos-totals{border-top:2px solid rgba(255,255,255,.65);padding-top:10px;margin-top:8px}
.pos-totals .trow{display:flex;justify-content:space-between;padding:3px 0;font-size:14px}
.pos-totals .trow.grand{font-size:21px;font-weight:800;padding-top:6px;margin-top:4px;border-top:1px solid rgba(255,255,255,.55)}
.pos-pay-row{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.pos-pay-row button{padding:7px 11px;font-size:13px}
.pos-pay-row button.selected{outline:2px solid #fff;outline-offset:1px}
.pos-status-msg{padding:10px 12px;border-radius:8px;border:1px solid rgba(255,255,255,.65);margin:10px 0;font-weight:600}
.pos-hidden{display:none!important}
.pos-inline{display:flex;flex-wrap:wrap;gap:8px;align-items:end}
.pos-inline > label{flex:1;min-width:130px;margin:0}
.pos-held-strip{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.pos-mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
"""


def _money(cents: int | None) -> str:
    return pos_store.format_money(cents)


def _notice_text(code: str) -> str:
    messages = {
        "shift-opened": "Register shift opened.",
        "shift-closed": "Register shift closed and drawer reconciled.",
        "payout-saved": "Cash payout / drawer movement recorded and posted to the cashbook.",
        "item-saved": "POS product saved.",
        "item-toggled": "Product status updated.",
        "stock-synced": "Shop inventory items synced into POS catalog.",
        "refund-done": "Sale refunded, stock restored (if tracked), and cashbook updated.",
    }
    return messages.get(code, "")


def _tabs_html(active_tab: str, cfg: dict) -> str:
    tabs = (
        ("register", "Register", "/pos"),
        ("catalog", "Products & Barcodes", "/pos?tab=catalog"),
        ("shifts", "Shifts & Drawer", "/pos?tab=shifts"),
        ("reports", "Sales & Reports", "/pos?tab=reports"),
    )
    links = "".join(
        f'<a class="pos-tab{" active" if key == active_tab else ""}" href="{href}">{esc(lbl)}</a>'
        for key, lbl, href in tabs
    )
    drawer_btn = ""
    if cfg["printer_mode"] not in ("", "none") and cfg["printer_target"]:
        drawer_btn = '<button type="button" id="pos-kick-drawer">Open Cash Drawer</button>'
    return (
        '<div class="intro"><div><p class="eyebrow">POINT OF SALE</p>'
        f'<h1>{esc(cfg["register_name"])}</h1>'
        f'<p class="muted">Local register synced live with Shop Inventory and Money &amp; Banks (Sales tax: {esc(cfg["tax_rate_pct"])}%).</p>'
        '</div><div class="footactions" style="margin-top:0">'
        + drawer_btn
        + '<a class="action secondary" href="/settings#pos-settings">POS &amp; Printer Settings</a>'
        '</div></div>'
        f'<div class="pos-tabs">{links}</div>'
    )


def _shift_ribbon(con, cfg: dict) -> str:
    shift = pos_store.active_shift(con)
    if shift:
        summary = pos_store.shift_summary(con, int(shift["id"]))
        return (
            '<div class="pos-shift-bar">'
            '<div>'
            f'<strong>Shift #{int(shift["id"])} Open</strong> &middot; Cashier: <b>{esc(shift["cashier"])}</b> '
            f'&middot; Opened: {esc(shift["opened_at"].replace("T", " "))}<br>'
            f'<span class="small">Opening Float: <b>{_money(shift["opening_cash_cents"])}</b> '
            f'&middot; Sales: <b>{summary["completed_tx"]}</b> ({_money(summary["net_sales_cents"])}) '
            f'&middot; Expected Drawer Cash: <b>{_money(summary["expected_cash_cents"])}</b></span>'
            '</div>'
            '<div class="footactions" style="margin-top:0">'
            '<a class="action secondary" href="/pos?tab=shifts">Cash Payout / Close Shift</a>'
            '</div></div>'
        )
    return (
        '<div class="pos-shift-bar">'
        '<div><strong>No shift currently open.</strong> '
        '<span class="small">Open a register shift to track drawer float and end-of-day variance (or ring quick walk-in sales directly).</span></div>'
        '<form method="post" action="/pos/shift/open" class="pos-inline">'
        '<label>Cashier<input name="cashier" required placeholder="Cashier name" value="Operator"></label>'
        '<label>Opening cash ($)<input name="opening_cash" type="number" step="0.01" min="0" value="100.00"></label>'
        f'<input type="hidden" name="register_name" value="{esc(cfg["register_name"])}">'
        '<button type="submit">Open Shift</button>'
        '</form></div>'
    )


def _render_register_tab(con, cfg: dict, nonce: str) -> str:
    catalog = pos_store.list_catalog(con, active_only=True)
    categories = pos_store.catalog_categories(con)
    held = pos_store.list_held_carts(con)

    # Embed compact catalog + config as safe JSON inside a non-executable JSON script tag
    boot_data = {
        "tax_rate_bps": cfg["tax_rate_bps"],
        "tax_rate_pct": cfg["tax_rate_pct"],
        "catalog": [
            {
                "id": int(it["id"]),
                "sku": it["sku"],
                "barcode": it["barcode"],
                "name": it["name"],
                "category": it["category"],
                "price_cents": int(it["price_cents"]),
                "taxable": int(it["taxable"]),
                "deposit_cents": int(it["deposit_cents"]),
                "variable_price": int(it["variable_price"]),
                "track_stock": int(it["track_stock"]),
                "stock_on_hand": it["stock_on_hand"],
            }
            for it in catalog
        ],
        "held": [
            {
                "id": int(h["id"]),
                "label": h["label"],
                "customer_name": h["customer_name"],
                "item_count": sum(int(x.get("qty", 1)) for x in h["items"]),
                "created_at": h["created_at"],
            }
            for h in held
        ],
    }
    safe_json = json.dumps(boot_data).replace("<", "\u003c")

    cat_buttons = '<button type="button" class="pos-cat-btn" data-cat="all">All</button>' + "".join(
        f'<button type="button" class="pos-cat-btn" data-cat="{esc(c)}">{esc(c)}</button>'
        for c in categories
    )

    empty_hint = ""
    if not catalog:
        empty_hint = (
            '<div class="empty">No POS products added yet. '
            '<a href="/pos?tab=catalog">Add products &amp; barcodes</a> or sync from Shop Inventory, '
            'or use <b>Quick Misc Item</b> below.</div>'
        )

    register_html = f"""
<div class="pos-grid">
  <section class="panel" style="margin:0">
    <div class="panelhead" style="margin-bottom:8px">
      <h2>Catalog &amp; Barcode Scan</h2>
      <a class="small" href="/pos?tab=catalog">+ Manage products</a>
    </div>
    <div class="pos-inline">
      <label style="flex:2">Scan barcode or search SKU / product name (press Enter)
        <input id="pos-scan" type="text" autocomplete="off" autofocus placeholder="Scan barcode or type SKU / name...">
      </label>
      <button type="button" id="pos-scan-add">Add</button>
    </div>
    <div id="pos-var-box" class="pos-status-msg pos-hidden">
      <div id="pos-var-label" style="margin-bottom:6px"></div>
      <div class="pos-inline">
        <label>Price ($)<input id="pos-var-price" type="number" step="0.01" min="0" placeholder="0.00"></label>
        <button type="button" id="pos-var-confirm">Add to Cart</button>
        <button type="button" id="pos-var-cancel" class="secondary">Cancel</button>
      </div>
    </div>
    <div class="pos-cats" id="pos-cats">{cat_buttons}</div>
    {empty_hint}
    <div class="pos-tiles" id="pos-tiles"></div>

    <details class="inner" style="margin-top:14px">
      <summary>+ Quick Misc / Counter Service Item</summary>
      <div class="pos-inline" style="margin-top:8px">
        <label style="flex:2">Item / Service description
          <input id="misc-name" type="text" placeholder="e.g. Shop supplies, labor, counter fee">
        </label>
        <label>Price ($)<input id="misc-price" type="number" step="0.01" min="0" placeholder="0.00"></label>
        <label>Qty<input id="misc-qty" type="number" min="1" value="1"></label>
        <label>Taxable<select id="misc-tax"><option value="1" selected>Yes</option><option value="0">No</option></select></label>
        <button type="button" id="misc-add">Add Misc</button>
      </div>
    </details>
  </section>

  <section class="panel" style="margin:0">
    <div class="panelhead" style="margin-bottom:8px">
      <h2>Current Sale</h2>
      <div style="display:flex;gap:6px">
        <button type="button" id="pos-hold-btn" class="secondary">Hold</button>
        <button type="button" id="pos-clear-btn" class="danger">Clear</button>
      </div>
    </div>

    <div class="pos-inline" style="margin-bottom:8px">
      <label>Customer<input id="pos-customer" type="text" value="Walk-in" placeholder="Walk-in"></label>
      <label>Phone (optional)<input id="pos-phone" type="text" placeholder="(231) ..."></label>
    </div>

    <div id="pos-cart-empty" class="empty" style="padding:16px">Cart is empty. Scan a barcode or tap an item.</div>
    <div id="pos-cart-list" class="pos-cart-list"></div>

    <div class="pos-inline" style="margin-top:6px">
      <label>Order Discount ($)<input id="pos-order-disc" type="number" step="0.01" min="0" value="0.00"></label>
      <label>Receipt Note (optional)<input id="pos-notes" type="text" placeholder="Optional note"></label>
    </div>

    <div class="pos-totals">
      <div class="trow"><span>Subtotal</span><strong id="t-subtotal">$0.00</strong></div>
      <div class="trow"><span>Discounts</span><strong id="t-discount">-$0.00</strong></div>
      <div class="trow"><span>Sales Tax ({esc(cfg["tax_rate_pct"])}%)</span><strong id="t-tax">$0.00</strong></div>
      <div class="trow" id="t-dep-row"><span>Deposits</span><strong id="t-deposit">$0.00</strong></div>
      <div class="trow grand"><span>TOTAL</span><strong id="t-total">$0.00</strong></div>
    </div>

    <label style="margin-top:10px">Payment Method</label>
    <div class="pos-pay-row" id="pos-pay-methods">
      <button type="button" data-method="cash" class="selected">Cash</button>
      <button type="button" data-method="card">Card</button>
      <button type="button" data-method="check">Check</button>
      <button type="button" data-method="split">Split (Cash + Card)</button>
    </div>

    <div id="pos-cash-box">
      <div class="pos-pay-row" id="pos-quick-cash">
        <button type="button" data-cash="exact">Exact</button>
        <button type="button" data-cash="5">$5</button>
        <button type="button" data-cash="10">$10</button>
        <button type="button" data-cash="20">$20</button>
        <button type="button" data-cash="50">$50</button>
        <button type="button" data-cash="100">$100</button>
      </div>
      <div class="pos-inline">
        <label>Cash Tendered ($)<input id="pos-cash-in" type="number" step="0.01" min="0" value="0.00"></label>
        <label id="pos-card-wrap" class="pos-hidden">Card Amount ($)<input id="pos-card-in" type="number" step="0.01" min="0" value="0.00"></label>
      </div>
      <div class="pos-totals" style="border-top:0;margin-top:4px;padding-top:4px">
        <div class="trow"><span>Change Due</span><strong id="t-change" style="font-size:20px">$0.00</strong></div>
      </div>
    </div>

    <div id="pos-feedback" class="pos-status-msg pos-hidden"></div>

    <div class="footactions" style="margin-top:12px">
      <button type="button" id="pos-checkout-btn" style="flex:1;padding:13px 16px;font-size:16px">Complete Sale</button>
    </div>

    <div id="pos-receipt-banner" class="pos-status-msg pos-hidden"></div>

    <div id="pos-held-section" style="margin-top:12px">
      <div class="small" style="font-weight:700">Held Tickets</div>
      <div id="pos-held-strip" class="pos-held-strip"></div>
    </div>
  </section>
</div>

<script id="pos-boot" type="application/json">{safe_json}</script>
<script nonce="{esc(nonce)}">
(function () {{
  var boot = JSON.parse(document.getElementById("pos-boot").textContent);
  var catalog = boot.catalog || [];
  var held = boot.held || [];
  var taxBps = Number(boot.tax_rate_bps || 0);
  var cart = [];
  var activeCat = "all";
  var payMethod = "cash";
  var pendingVarItem = null;

  var elScan = document.getElementById("pos-scan");
  var elTiles = document.getElementById("pos-tiles");
  var elCartList = document.getElementById("pos-cart-list");
  var elCartEmpty = document.getElementById("pos-cart-empty");
  var elOrderDisc = document.getElementById("pos-order-disc");
  var elCashIn = document.getElementById("pos-cash-in");
  var elCardIn = document.getElementById("pos-card-in");
  var elCardWrap = document.getElementById("pos-card-wrap");
  var elCashBox = document.getElementById("pos-cash-box");
  var elFeedback = document.getElementById("pos-feedback");
  var elReceiptBanner = document.getElementById("pos-receipt-banner");
  var elHeldStrip = document.getElementById("pos-held-strip");
  var elHeldSection = document.getElementById("pos-held-section");
  var elVarBox = document.getElementById("pos-var-box");
  var elVarLabel = document.getElementById("pos-var-label");
  var elVarPrice = document.getElementById("pos-var-price");

  function fmtMoney(cents) {{
    var sign = cents < 0 ? "-" : "";
    return sign + "$" + (Math.abs(cents) / 100).toFixed(2);
  }}
  function parseCents(raw) {{
    var n = parseFloat(String(raw || "0").replace(/[^0-9.]/g, ""));
    return isNaN(n) || n < 0 ? 0 : Math.round(n * 100);
  }}
  function showMsg(msg) {{
    elFeedback.textContent = msg;
    elFeedback.classList.toggle("pos-hidden", !msg);
  }}

  function calcTotals() {{
    var gross = 0, lineDisc = 0, deposits = 0, taxable = 0;
    for (var i = 0; i < cart.length; i++) {{
      var it = cart[i];
      var lg = it.unit_price_cents * it.qty;
      var ld = Math.min(it.discount_cents || 0, lg);
      var ln = lg - ld;
      gross += lg;
      lineDisc += ld;
      deposits += (it.deposit_cents || 0) * it.qty;
      if (it.taxable) taxable += ln;
    }}
    var netBefore = gross - lineDisc;
    var orderDisc = Math.min(parseCents(elOrderDisc.value), netBefore);
    var taxBase = taxable;
    if (orderDisc > 0 && netBefore > 0 && taxable > 0) {{
      taxBase = Math.max(0, taxable - Math.round(orderDisc * (taxable / netBefore)));
    }}
    var tax = Math.round((taxBase * taxBps) / 10000);
    var totalDisc = lineDisc + orderDisc;
    var total = (gross - totalDisc) + tax + deposits;
    return {{ gross: gross, discount: totalDisc, orderDisc: orderDisc, tax: tax, deposits: deposits, total: total }};
  }}

  function renderTiles() {{
    var q = (elScan.value || "").trim().toLowerCase();
    elTiles.textContent = "";
    var matches = catalog.filter(function (it) {{
      if (activeCat !== "all" && it.category.toLowerCase() !== activeCat.toLowerCase()) return false;
      if (!q) return true;
      return (
        it.name.toLowerCase().indexOf(q) !== -1 ||
        it.sku.toLowerCase().indexOf(q) !== -1 ||
        (it.barcode || "").toLowerCase().indexOf(q) !== -1
      );
    }});
    matches.forEach(function (it) {{
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pos-tile";
      var nm = document.createElement("span");
      nm.className = "t-name";
      nm.textContent = it.name;
      var meta = document.createElement("span");
      meta.className = "t-meta";
      var stockTxt = it.track_stock && it.stock_on_hand !== null ? " · Stock: " + it.stock_on_hand : "";
      meta.textContent = it.sku + stockTxt;
      var pr = document.createElement("span");
      pr.className = "t-price";
      pr.textContent = it.variable_price ? "Variable $" : fmtMoney(it.price_cents);
      btn.appendChild(nm);
      btn.appendChild(meta);
      btn.appendChild(pr);
      btn.addEventListener("click", function () {{ addCatalogItem(it); }});
      elTiles.appendChild(btn);
    }});
  }}

  function addCatalogItem(it, overridePriceCents) {{
    showMsg("");
    if (it.variable_price && overridePriceCents === undefined) {{
      pendingVarItem = it;
      elVarLabel.textContent = "Enter price for: " + it.name + " (" + it.sku + ")";
      elVarPrice.value = it.price_cents > 0 ? (it.price_cents / 100).toFixed(2) : "";
      elVarBox.classList.remove("pos-hidden");
      elVarPrice.focus();
      return;
    }}
    var price = overridePriceCents !== undefined ? overridePriceCents : it.price_cents;
    if (!it.variable_price) {{
      for (var i = 0; i < cart.length; i++) {{
        if (cart[i].catalog_id === it.id && cart[i].unit_price_cents === price) {{
          cart[i].qty += 1;
          renderCart();
          return;
        }}
      }}
    }}
    cart.push({{
      catalog_id: it.id,
      sku: it.sku,
      barcode: it.barcode || "",
      name: it.name,
      category: it.category || "General",
      qty: 1,
      unit_price_cents: price,
      discount_cents: 0,
      taxable: it.taxable ? 1 : 0,
      deposit_cents: it.deposit_cents || 0
    }});
    renderCart();
  }}

  function renderCart() {{
    elCartList.textContent = "";
    elCartEmpty.classList.toggle("pos-hidden", cart.length > 0);
    cart.forEach(function (it, idx) {{
      var row = document.createElement("div");
      row.className = "pos-cart-row";

      var info = document.createElement("div");
      var strong = document.createElement("strong");
      strong.textContent = it.name;
      var sub = document.createElement("div");
      sub.className = "small";
      sub.textContent = fmtMoney(it.unit_price_cents) + " ea" + (it.taxable ? "" : " (Non-tax)");
      info.appendChild(strong);
      info.appendChild(sub);

      var qtyCtl = document.createElement("div");
      qtyCtl.className = "pos-qty-ctl";
      var btnMinus = document.createElement("button");
      btnMinus.type = "button";
      btnMinus.textContent = "-";
      btnMinus.addEventListener("click", function () {{
        if (it.qty > 1) {{ it.qty -= 1; }} else {{ cart.splice(idx, 1); }}
        renderCart();
      }});
      var qtySpan = document.createElement("span");
      qtySpan.textContent = String(it.qty);
      qtySpan.style.minWidth = "22px";
      qtySpan.style.textAlign = "center";
      var btnPlus = document.createElement("button");
      btnPlus.type = "button";
      btnPlus.textContent = "+";
      btnPlus.addEventListener("click", function () {{
        it.qty += 1;
        renderCart();
      }});
      qtyCtl.appendChild(btnMinus);
      qtyCtl.appendChild(qtySpan);
      qtyCtl.appendChild(btnPlus);

      var amt = document.createElement("strong");
      amt.textContent = fmtMoney(it.unit_price_cents * it.qty - (it.discount_cents || 0));

      var btnDel = document.createElement("button");
      btnDel.type = "button";
      btnDel.textContent = "x";
      btnDel.addEventListener("click", function () {{
        cart.splice(idx, 1);
        renderCart();
      }});

      row.appendChild(info);
      row.appendChild(qtyCtl);
      row.appendChild(amt);
      row.appendChild(btnDel);
      elCartList.appendChild(row);
    }});

    var t = calcTotals();
    document.getElementById("t-subtotal").textContent = fmtMoney(t.gross);
    document.getElementById("t-discount").textContent = "-" + fmtMoney(t.discount);
    document.getElementById("t-tax").textContent = fmtMoney(t.tax);
    document.getElementById("t-deposit").textContent = fmtMoney(t.deposits);
    document.getElementById("t-dep-row").classList.toggle("pos-hidden", t.deposits <= 0);
    document.getElementById("t-total").textContent = fmtMoney(t.total);
    updateChange();
  }}

  function updateChange() {{
    var t = calcTotals();
    var cash = parseCents(elCashIn.value);
    var card = payMethod === "split" ? parseCents(elCardIn.value) : 0;
    var change = 0;
    if (payMethod === "cash") {{
      change = Math.max(0, cash - t.total);
    }} else if (payMethod === "split") {{
      change = Math.max(0, (cash + card) - t.total);
    }}
    document.getElementById("t-change").textContent = fmtMoney(change);
  }}

  function renderHeld() {{
    elHeldStrip.textContent = "";
    elHeldSection.classList.toggle("pos-hidden", held.length === 0);
    held.forEach(function (h) {{
      var b = document.createElement("button");
      b.type = "button";
      b.className = "secondary";
      b.textContent = "Recall: " + h.label + " (" + h.item_count + " items)";
      b.addEventListener("click", function () {{ recallHeld(h.id); }});
      elHeldStrip.appendChild(b);
    }});
  }}

  function scanSubmit() {{
    var code = (elScan.value || "").trim();
    if (!code) return;
    var exact = catalog.find(function (it) {{
      return (it.barcode && it.barcode === code) || it.sku.toLowerCase() === code.toLowerCase();
    }});
    if (exact) {{
      addCatalogItem(exact);
      elScan.value = "";
      renderTiles();
      return;
    }}
    var partial = catalog.filter(function (it) {{
      return it.name.toLowerCase().indexOf(code.toLowerCase()) !== -1;
    }});
    if (partial.length === 1) {{
      addCatalogItem(partial[0]);
      elScan.value = "";
      renderTiles();
    }} else {{
      showMsg("No exact barcode/SKU match for '" + code + "'.");
    }}
  }}

  elScan.addEventListener("input", renderTiles);
  elScan.addEventListener("keydown", function (ev) {{
    if (ev.key === "Enter") {{
      ev.preventDefault();
      scanSubmit();
    }}
  }});
  document.getElementById("pos-scan-add").addEventListener("click", scanSubmit);

  document.getElementById("pos-var-confirm").addEventListener("click", function () {{
    if (!pendingVarItem) return;
    var pc = parseCents(elVarPrice.value);
    var item = pendingVarItem;
    pendingVarItem = null;
    elVarBox.classList.add("pos-hidden");
    addCatalogItem(item, pc);
    elScan.focus();
  }});
  document.getElementById("pos-var-cancel").addEventListener("click", function () {{
    pendingVarItem = null;
    elVarBox.classList.add("pos-hidden");
    elScan.focus();
  }});

  document.getElementById("pos-cats").addEventListener("click", function (ev) {{
    var btn = ev.target.closest("button[data-cat]");
    if (!btn) return;
    activeCat = btn.dataset.cat;
    renderTiles();
  }});

  document.getElementById("misc-add").addEventListener("click", function () {{
    var name = (document.getElementById("misc-name").value || "").trim();
    var price = parseCents(document.getElementById("misc-price").value);
    var qty = Math.max(1, parseInt(document.getElementById("misc-qty").value || "1", 10) || 1);
    var taxable = document.getElementById("misc-tax").value === "1" ? 1 : 0;
    if (!name) {{ showMsg("Enter a description for the misc item."); return; }}
    cart.push({{
      catalog_id: null, sku: "MISC", barcode: "", name: name, category: "Misc",
      qty: qty, unit_price_cents: price, discount_cents: 0, taxable: taxable, deposit_cents: 0
    }});
    document.getElementById("misc-name").value = "";
    document.getElementById("misc-price").value = "";
    document.getElementById("misc-qty").value = "1";
    showMsg("");
    renderCart();
  }});

  document.getElementById("pos-pay-methods").addEventListener("click", function (ev) {{
    var btn = ev.target.closest("button[data-method]");
    if (!btn) return;
    payMethod = btn.dataset.method;
    document.querySelectorAll("#pos-pay-methods button").forEach(function (b) {{
      b.classList.toggle("selected", b === btn);
    }});
    elCashBox.classList.toggle("pos-hidden", payMethod === "card" || payMethod === "check");
    elCardWrap.classList.toggle("pos-hidden", payMethod !== "split");
    if (payMethod === "cash") {{
      var t = calcTotals();
      if (parseCents(elCashIn.value) === 0 && t.total > 0) {{
        elCashIn.value = (t.total / 100).toFixed(2);
      }}
    }}
    updateChange();
  }});

  document.getElementById("pos-quick-cash").addEventListener("click", function (ev) {{
    var btn = ev.target.closest("button[data-cash]");
    if (!btn) return;
    var t = calcTotals();
    if (btn.dataset.cash === "exact") {{
      elCashIn.value = (t.total / 100).toFixed(2);
    }} else {{
      elCashIn.value = Number(btn.dataset.cash).toFixed(2);
    }}
    updateChange();
  }});

  elOrderDisc.addEventListener("input", renderCart);
  elCashIn.addEventListener("input", updateChange);
  elCardIn.addEventListener("input", updateChange);

  document.getElementById("pos-clear-btn").addEventListener("click", function () {{
    cart = [];
    elOrderDisc.value = "0.00";
    elCashIn.value = "0.00";
    elCardIn.value = "0.00";
    showMsg("");
    renderCart();
  }});

  document.getElementById("pos-hold-btn").addEventListener("click", function () {{
    if (!cart.length) {{ showMsg("Add items before holding a ticket."); return; }}
    fetch("/pos/api/hold", {{
      method: "POST",
      headers: {{"Content-Type": "application/json"}},
      body: JSON.stringify({{
        label: (document.getElementById("pos-customer").value || "Walk-in").trim(),
        customer_name: (document.getElementById("pos-customer").value || "Walk-in").trim(),
        order_discount_cents: parseCents(elOrderDisc.value),
        notes: (document.getElementById("pos-notes").value || "").trim(),
        items: cart
      }})
    }})
    .then(function (r) {{ return r.json().then(function (d) {{ return {{ok: r.ok, data: d}}; }}); }})
    .then(function (res) {{
      if (!res.ok) {{ showMsg(res.data.error || "Could not hold ticket."); return; }}
      held = res.data.held || held;
      cart = [];
      elOrderDisc.value = "0.00";
      showMsg("Ticket held.");
      renderCart();
      renderHeld();
    }})
    .catch(function (e) {{ showMsg("Error holding ticket: " + e); }});
  }});

  function recallHeld(holdId) {{
    fetch("/pos/api/recall", {{
      method: "POST",
      headers: {{"Content-Type": "application/json"}},
      body: JSON.stringify({{hold_id: holdId}})
    }})
    .then(function (r) {{ return r.json().then(function (d) {{ return {{ok: r.ok, data: d}}; }}); }})
    .then(function (res) {{
      if (!res.ok) {{ showMsg(res.data.error || "Could not recall ticket."); return; }}
      var h = res.data.ticket;
      cart = h.items || [];
      document.getElementById("pos-customer").value = h.customer_name || "Walk-in";
      elOrderDisc.value = ((h.order_discount_cents || 0) / 100).toFixed(2);
      document.getElementById("pos-notes").value = h.notes || "";
      held = res.data.held || [];
      showMsg("Recalled held ticket: " + (h.label || ""));
      renderCart();
      renderHeld();
    }})
    .catch(function (e) {{ showMsg("Error recalling ticket: " + e); }});
  }}

  document.getElementById("pos-checkout-btn").addEventListener("click", function () {{
    if (!cart.length) {{ showMsg("Add at least one item before completing the sale."); return; }}
    var t = calcTotals();
    var cashCents = parseCents(elCashIn.value);
    if (payMethod === "cash" && cashCents === 0 && t.total > 0) {{
      cashCents = t.total;
      elCashIn.value = (t.total / 100).toFixed(2);
    }}
    var btn = document.getElementById("pos-checkout-btn");
    btn.disabled = true;
    showMsg("Recording sale...");
    fetch("/pos/api/checkout", {{
      method: "POST",
      headers: {{"Content-Type": "application/json"}},
      body: JSON.stringify({{
        items: cart,
        customer_name: (document.getElementById("pos-customer").value || "Walk-in").trim(),
        customer_phone: (document.getElementById("pos-phone").value || "").trim(),
        order_discount_cents: parseCents(elOrderDisc.value),
        notes: (document.getElementById("pos-notes").value || "").trim(),
        payment_method: payMethod,
        cash_tendered_cents: cashCents,
        card_cents: payMethod === "split" ? parseCents(elCardIn.value) : 0,
        exact_cash: payMethod === "cash" && cashCents === t.total
      }})
    }})
    .then(function (r) {{ return r.json().then(function (d) {{ return {{ok: r.ok, data: d}}; }}); }})
    .then(function (res) {{
      btn.disabled = false;
      if (!res.ok) {{ showMsg(res.data.error || "Sale could not be completed."); return; }}
      var sale = res.data.sale;
      cart = [];
      elOrderDisc.value = "0.00";
      elCashIn.value = "0.00";
      elCardIn.value = "0.00";
      document.getElementById("pos-customer").value = "Walk-in";
      document.getElementById("pos-phone").value = "";
      document.getElementById("pos-notes").value = "";
      showMsg("");
      renderCart();

      elReceiptBanner.textContent = "";
      var info = document.createElement("span");
      info.textContent = "Sale " + sale.receipt_no + " completed (" + fmtMoney(sale.total_cents) +
        (sale.change_due_cents > 0 ? " · Change Due: " + fmtMoney(sale.change_due_cents) : "") + ") ";
      var link = document.createElement("a");
      link.href = "/pos/receipt/" + sale.id;
      link.className = "action";
      link.textContent = "View / Print Receipt";
      elReceiptBanner.appendChild(info);
      elReceiptBanner.appendChild(link);
      elReceiptBanner.classList.remove("pos-hidden");
      elScan.focus();
    }})
    .catch(function (e) {{
      btn.disabled = false;
      showMsg("Checkout error: " + e);
    }});
  }});

  var kickBtn = document.getElementById("pos-kick-drawer");
  if (kickBtn) {{
    kickBtn.addEventListener("click", function () {{
      fetch("/pos/api/open-drawer", {{ method: "POST", headers: {{"Content-Type": "application/json"}}, body: "{{}}" }})
      .then(function (r) {{ return r.json().then(function (d) {{ return {{ok: r.ok, data: d}}; }}); }})
      .then(function (res) {{ showMsg(res.ok ? (res.data.message || "Drawer opened.") : (res.data.error || "Drawer failed.")); }})
      .catch(function (e) {{ showMsg("Drawer error: " + e); }});
    }});
  }}

  renderTiles();
  renderCart();
  renderHeld();
}})();
</script>
"""
    return register_html


def _render_catalog_tab(con, edit_id: int = 0) -> str:
    items = pos_store.list_catalog(con, active_only=False)
    stock_skus = [r["sku"] for r in con.execute("SELECT sku FROM stock_items ORDER BY sku").fetchall()]
    stock_bins = [r["code"] for r in con.execute("SELECT code FROM stock_bins ORDER BY code").fetchall()]

    editing = next((it for it in items if int(it["id"]) == edit_id), None) if edit_id else None
    val = lambda k, default="": (editing[k] if editing and editing.get(k) is not None else default)
    money_in = lambda k: f"{int(val(k, 0)) / 100:.2f}"

    sku_opts = '<option value="">-- Not linked --</option>' + "".join(
        f'<option value="{esc(s)}"{" selected" if val("stock_sku") == s else ""}>{esc(s)}</option>'
        for s in stock_skus
    )
    bin_opts = '<option value="">-- Auto / None --</option>' + "".join(
        f'<option value="{esc(b)}"{" selected" if val("stock_bin") == b else ""}>{esc(b)}</option>'
        for b in stock_bins
    )

    rows_html = ""
    for it in items:
        stock_txt = (
            f'{esc(it["stock_sku"])} @ {esc(it["stock_bin"])} ({it["stock_on_hand"]} on hand)'
            if it["track_stock"]
            else "Not tracked"
        )
        status_lbl = "Active" if it["active"] else "Archived"
        toggle_val = "0" if it["active"] else "1"
        toggle_lbl = "Archive" if it["active"] else "Restore"
        rows_html += (
            f'<tr>'
            f'<td class="pos-mono">{esc(it["sku"])}</td>'
            f'<td class="pos-mono">{esc(it["barcode"] or "-")}</td>'
            f'<td><strong>{esc(it["name"])}</strong><div class="small">{esc(it["category"])}</div></td>'
            f'<td>{"Variable" if it["variable_price"] else _money(it["price_cents"])}'
            f'{"<div class=small>+ " + _money(it["deposit_cents"]) + " dep</div>" if it["deposit_cents"] else ""}</td>'
            f'<td>{"Taxable" if it["taxable"] else "Exempt"}</td>'
            f'<td class="small">{stock_txt}</td>'
            f'<td>{status_lbl}</td>'
            f'<td style="white-space:nowrap">'
            f'<a class="action secondary" href="/pos?tab=catalog&edit={int(it["id"])}">Edit</a> '
            f'<form method="post" action="/pos/catalog/toggle" style="display:inline">'
            f'<input type="hidden" name="id" value="{int(it["id"])}">'
            f'<input type="hidden" name="active" value="{toggle_val}">'
            f'<button type="submit">{toggle_lbl}</button></form>'
            f'</td></tr>'
        )
    if not rows_html:
        rows_html = '<tr><td colspan="8" class="empty">No POS products yet. Add your first item above or import from Shop Inventory.</td></tr>'

    return (
        '<section class="panel">'
        '<div class="panelhead">'
        f'<h2>{"Edit Product: " + esc(val("name")) if editing else "Add POS Product / Barcode"}</h2>'
        '<form method="post" action="/pos/catalog/sync-stock">'
        '<button type="submit">Import Items from Shop Inventory</button>'
        '</form></div>'
        '<form method="post" action="/pos/catalog/save">'
        f'<input type="hidden" name="id" value="{int(val("id", 0))}">'
        '<div class="fields">'
        f'<label>SKU *<input name="sku" required maxlength="60" placeholder="e.g. OIL-5W30" value="{esc(str(val("sku")))}"></label>'
        f'<label>Barcode / UPC<input name="barcode" maxlength="64" placeholder="Scan or type barcode" value="{esc(str(val("barcode")))}"></label>'
        f'<label>Product Name *<input name="name" required maxlength="120" placeholder="e.g. 5W-30 Motor Oil (Qt)" value="{esc(str(val("name")))}"></label>'
        f'<label>Category / Department<input name="category" maxlength="60" placeholder="Shop Parts" value="{esc(str(val("category", "General")))}"></label>'
        f'<label>Retail Price ($)<input name="price" type="number" step="0.01" min="0" value="{money_in("price_cents")}"></label>'
        f'<label>Unit Cost ($)<input name="cost" type="number" step="0.01" min="0" value="{money_in("cost_cents")}"></label>'
        f'<label>Deposit ($)<input name="deposit" type="number" step="0.01" min="0" value="{money_in("deposit_cents")}"></label>'
        f'<label>Taxable<select name="taxable"><option value="1"{" selected" if int(val("taxable", 1)) == 1 else ""}>Taxable</option><option value="0"{" selected" if int(val("taxable", 1)) == 0 else ""}>Tax Exempt</option></select></label>'
        f'<label>Variable Price<select name="variable_price"><option value="0"{" selected" if int(val("variable_price", 0)) == 0 else ""}>Fixed price</option><option value="1"{" selected" if int(val("variable_price", 0)) == 1 else ""}>Ask cashier for price</option></select></label>'
        f'<label>Deduct Shop Inventory<select name="track_stock"><option value="0"{" selected" if int(val("track_stock", 0)) == 0 else ""}>No</option><option value="1"{" selected" if int(val("track_stock", 0)) == 1 else ""}>Yes (auto-deduct on sale)</option></select></label>'
        f'<label>Linked Inventory SKU<select name="stock_sku">{sku_opts}</select></label>'
        f'<label>Linked Inventory Bin<select name="stock_bin">{bin_opts}</select></label>'
        '</div>'
        '<div class="footactions">'
        f'<button type="submit">{"Update Product" if editing else "Save Product"}</button>'
        + ('<a class="action secondary" href="/pos?tab=catalog">Cancel edit</a>' if editing else '')
        + '</div></form></section>'
        '<section class="panel"><h2>POS Product Catalog</h2>'
        '<table><thead><tr><th>SKU</th><th>Barcode</th><th>Product</th><th>Price</th><th>Tax</th><th>Stock Link</th><th>Status</th><th>Actions</th></tr></thead>'
        f'<tbody>{rows_html}</tbody></table></section>'
    )


def _render_shifts_tab(con, cfg: dict) -> str:
    current = pos_store.active_shift(con)
    shifts = pos_store.recent_shifts(con, limit=25)

    top_html = ""
    if current:
        s = pos_store.shift_summary(con, int(current["id"]))
        payout_rows = "".join(
            f'<tr><td>{esc(p["created_at"].replace("T", " "))}</td><td>{esc(p["kind"])}</td>'
            f'<td>{esc(p["payee"])}</td><td>{esc(p["invoice_ref"] or "-")}</td>'
            f'<td>{_money(p["amount_cents"])}</td></tr>'
            for p in s["payouts"]
        ) or '<tr><td colspan="5" class="small">No cash payouts or drops logged in this shift.</td></tr>'

        top_html = (
            '<div class="cards">'
            f'<div class="metric"><label>Opening Float</label><strong>{_money(current["opening_cash_cents"])}</strong></div>'
            f'<div class="metric"><label>Cash Sales (Net)</label><strong>{_money(s["net_cash_sales_cents"])}</strong></div>'
            f'<div class="metric"><label>Card &amp; Check</label><strong>{_money(s["card_sales_cents"] + s["check_sales_cents"])}</strong></div>'
            f'<div class="metric"><label>Expected Drawer Cash</label><strong>{_money(s["expected_cash_cents"])}</strong></div>'
            '</div>'
            '<div class="pos-grid">'
            '<section class="panel" style="margin:0">'
            '<h2>Cash Payout / Safe Drop / Cash In</h2>'
            '<p class="small">Every drawer movement posts automatically to your Money &amp; Banks cashbook.</p>'
            '<form method="post" action="/pos/shift/payout">'
            '<div class="fields">'
            '<label>Type<select name="kind"><option value="payout">Vendor Cash Payout</option><option value="drop">Safe Drop</option><option value="cash_in">Add Cash to Drawer</option></select></label>'
            '<label>Amount ($)<input name="amount" type="number" step="0.01" min="0.01" required placeholder="0.00"></label>'
            '<label>Payee / Reason *<input name="payee" required maxlength="100" placeholder="e.g. Delivery driver, Safe drop"></label>'
            '<label>Invoice / Ref #<input name="invoice_ref" maxlength="60" placeholder="Optional"></label>'
            '</div>'
            '<label>Notes<input name="notes" maxlength="240" placeholder="Optional details"></label>'
            '<div class="footactions"><button type="submit">Record Drawer Movement</button></div>'
            '</form>'
            '<h3 style="margin-top:16px">Current Shift Drawer Movements</h3>'
            '<table><thead><tr><th>Time</th><th>Type</th><th>Payee</th><th>Ref</th><th>Amount</th></tr></thead>'
            f'<tbody>{payout_rows}</tbody></table>'
            '</section>'
            '<section class="panel" style="margin:0">'
            f'<h2>Close Shift #{int(current["id"])} (Z-Report)</h2>'
            f'<p class="small">Cashier: <b>{esc(current["cashier"])}</b> &middot; Expected Cash in Drawer: <b>{_money(s["expected_cash_cents"])}</b></p>'
            '<form method="post" action="/pos/shift/close">'
            f'<input type="hidden" name="shift_id" value="{int(current["id"])}">'
            f'<label>Counted Cash in Drawer ($)<input name="counted_cash" type="number" step="0.01" min="0" required value="{s["expected_cash_cents"] / 100:.2f}"></label>'
            '<label>Closing Notes<textarea name="notes" maxlength="300" placeholder="Optional over/short explanation"></textarea></label>'
            '<div class="footactions"><button type="submit">Close Shift &amp; Reconcile</button></div>'
            '</form></section></div>'
        )
    else:
        top_html = (
            '<section class="panel"><h2>Open a New Register Shift</h2>'
            '<form method="post" action="/pos/shift/open">'
            '<div class="fields">'
            '<label>Cashier Name *<input name="cashier" required maxlength="80" value="Operator"></label>'
            f'<label>Register<input name="register_name" required maxlength="60" value="{esc(cfg["register_name"])}"></label>'
            '<label>Opening Drawer Cash ($)<input name="opening_cash" type="number" step="0.01" min="0" value="100.00"></label>'
            '<label>Notes<input name="notes" maxlength="300" placeholder="Optional"></label>'
            '</div>'
            '<div class="footactions"><button type="submit">Open Register Shift</button></div>'
            '</form></section>'
        )

    hist_rows = ""
    for entry in shifts:
        sh = entry["shift"]
        var = sh.get("variance_cents")
        var_txt = _money(var) if var is not None else "Open"
        counted_txt = _money(sh.get("counted_cash_cents")) if sh.get("counted_cash_cents") is not None else "-"
        hist_rows += (
            f'<tr>'
            f'<td>#{int(sh["id"])} ({esc(sh["status"])})</td>'
            f'<td>{esc(sh["cashier"])}</td>'
            f'<td class="small">{esc(sh["opened_at"].replace("T", " "))}<br>{esc((sh["closed_at"] or "Open").replace("T", " "))}</td>'
            f'<td>{entry["completed_tx"]}</td>'
            f'<td>{_money(entry["net_sales_cents"])}</td>'
            f'<td>{_money(sh["opening_cash_cents"])}</td>'
            f'<td>{_money(entry["expected_cash_cents"])}</td>'
            f'<td>{counted_txt}</td>'
            f'<td><strong>{var_txt}</strong></td>'
            f'</tr>'
        )
    if not hist_rows:
        hist_rows = '<tr><td colspan="9" class="empty">No shifts recorded yet.</td></tr>'

    return (
        top_html
        + '<section class="panel"><h2>Shift History (X / Z Reports)</h2>'
        '<table><thead><tr><th>Shift</th><th>Cashier</th><th>Opened / Closed</th><th>Sales</th>'
        '<th>Net Sales</th><th>Opening</th><th>Expected Cash</th><th>Counted</th><th>Over / Short</th></tr></thead>'
        f'<tbody>{hist_rows}</tbody></table></section>'
    )


def _render_reports_tab(con, start_date: str, end_date: str) -> str:
    today = date.today().isoformat()
    week_ago = (date.today() - timedelta(days=6)).isoformat()
    month_start = date.today().replace(day=1).isoformat()

    rep = pos_store.sales_report(con, start_date=start_date, end_date=end_date)
    sales = pos_store.recent_sales(con, limit=60, start_date=start_date, end_date=end_date)

    cat_rows = "".join(
        f'<tr><td>{esc(r["category"])}</td><td>{int(r["units_sold"])}</td><td><strong>{_money(r["total_cents"])}</strong></td></tr>'
        for r in rep["by_category"]
    ) or '<tr><td colspan="3" class="small">No category sales in this date range.</td></tr>'

    prod_rows = "".join(
        f'<tr><td class="pos-mono">{esc(r["sku"] or "-")}</td><td>{esc(r["name"])}</td>'
        f'<td>{int(r["units_sold"])}</td><td><strong>{_money(r["total_cents"])}</strong></td></tr>'
        for r in rep["top_products"]
    ) or '<tr><td colspan="4" class="small">No product sales in this date range.</td></tr>'

    tx_rows = ""
    for s in sales:
        is_ref = s["status"] == "refunded"
        refund_ctl = (
            f'<span class="small">Refunded: {esc(s["refund_reason"])}</span>'
            if is_ref
            else (
                '<form method="post" action="/pos/sale/refund" style="display:inline-flex;gap:4px;align-items:center">'
                f'<input type="hidden" name="sale_id" value="{int(s["id"])}">'
                '<input name="reason" placeholder="Reason" value="Customer return" style="width:120px;padding:4px 6px">'
                '<button type="submit">Refund</button></form>'
            )
        )
        tx_rows += (
            f'<tr>'
            f'<td class="pos-mono">{esc(s["receipt_no"])}</td>'
            f'<td class="small">{esc(s["created_at"].replace("T", " "))}</td>'
            f'<td>{esc(s["customer_name"])}</td>'
            f'<td>{esc(s["payment_method"].upper())}</td>'
            f'<td><strong>{_money(s["total_cents"])}</strong>'
            f'<div class="small">Tax: {_money(s["tax_cents"])}</div></td>'
            f'<td>{esc(s["status"])}</td>'
            f'<td style="white-space:nowrap">'
            f'<a class="action secondary" href="/pos/receipt/{int(s["id"])}">Receipt</a> {refund_ctl}'
            f'</td></tr>'
        )
    if not tx_rows:
        tx_rows = '<tr><td colspan="7" class="empty">No POS transactions in this date range.</td></tr>'

    csv_qs = f"?start={esc(start_date)}&end={esc(end_date)}" if (start_date or end_date) else ""

    return (
        '<section class="panel">'
        '<div class="panelhead"><h2>Sales Filter &amp; Export</h2>'
        f'<a class="action" href="/pos/reports.csv{csv_qs}">Download POS Sales CSV</a></div>'
        '<form method="get" action="/pos" class="pos-inline">'
        '<input type="hidden" name="tab" value="reports">'
        f'<label>From Date<input name="start" type="date" value="{esc(start_date)}"></label>'
        f'<label>To Date<input name="end" type="date" value="{esc(end_date)}"></label>'
        '<button type="submit">Apply Range</button>'
        f'<a class="action secondary" href="/pos?tab=reports&start={today}&end={today}">Today</a>'
        f'<a class="action secondary" href="/pos?tab=reports&start={week_ago}&end={today}">Last 7 Days</a>'
        f'<a class="action secondary" href="/pos?tab=reports&start={month_start}&end={today}">This Month</a>'
        '<a class="action secondary" href="/pos?tab=reports">All Time</a>'
        '</form></section>'
        '<div class="cards">'
        f'<div class="metric"><label>Net Sales ({rep["completed_count"]} tx)</label><strong>{_money(rep["net_sales_cents"])}</strong></div>'
        f'<div class="metric"><label>Cash / Card / Check</label><strong style="font-size:17px">{_money(rep["cash_cents"])} / {_money(rep["card_cents"])} / {_money(rep["check_cents"])}</strong></div>'
        f'<div class="metric"><label>Sales Tax Collected</label><strong>{_money(rep["tax_cents"])}</strong></div>'
        f'<div class="metric"><label>Avg Ticket &middot; Refunds</label><strong style="font-size:18px">{_money(rep["avg_ticket_cents"])} &middot; {_money(rep["refunded_cents"])}</strong></div>'
        '</div>'
        '<div class="pos-grid">'
        '<section class="panel" style="margin:0"><h2>Department / Category Breakdown</h2>'
        '<table><thead><tr><th>Category</th><th>Units</th><th>Sales</th></tr></thead>'
        f'<tbody>{cat_rows}</tbody></table></section>'
        '<section class="panel" style="margin:0"><h2>Top Products Sold</h2>'
        '<table><thead><tr><th>SKU</th><th>Product</th><th>Units</th><th>Sales</th></tr></thead>'
        f'<tbody>{prod_rows}</tbody></table></section>'
        '</div>'
        '<section class="panel"><h2>Transactions &amp; Refunds</h2>'
        '<table><thead><tr><th>Receipt #</th><th>Date / Time</th><th>Customer</th><th>Method</th><th>Total</th><th>Status</th><th>Actions</th></tr></thead>'
        f'<tbody>{tx_rows}</tbody></table></section>'
    )


def render_page(
    con,
    *,
    tab: str = "register",
    status: str = "",
    edit_id: int = 0,
    start_date: str = "",
    end_date: str = "",
    nonce: str = "",
    settings: dict | None = None,
) -> str:
    cfg = pos_store.current_pos_settings(settings)
    active_tab = tab if tab in ("register", "catalog", "shifts", "reports") else "register"
    notice = _notice_text(status)
    notice_html = f'<div class="notice" style="margin-bottom:14px">{esc(notice)}</div>' if notice else ""

    if active_tab == "catalog":
        body = _render_catalog_tab(con, edit_id=edit_id)
    elif active_tab == "shifts":
        body = _render_shifts_tab(con, cfg)
    elif active_tab == "reports":
        body = _render_reports_tab(con, start_date=start_date, end_date=end_date)
    else:
        body = _shift_ribbon(con, cfg) + _render_register_tab(con, cfg, nonce=nonce)

    content = f"<style>{POS_CSS}</style>" + _tabs_html(active_tab, cfg) + notice_html + body
    return shop_ui.page_shell(content)
