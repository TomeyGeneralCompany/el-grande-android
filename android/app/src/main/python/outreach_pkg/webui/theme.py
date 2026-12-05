"""Shared El Grande dashboard shell & gold-and-teal branding for Outreach screens.

Matches integrations/all_by_devoll/shop_ui.py + mavis_theme.py pixel-for-pixel:
same two-column sidebar layout, red parent-company logo card (#c9031e with
#00c4bf border), vertical teal sidebar links (#00beb6), gold page canvas
(#000000), giant EL GRANDE header with vertical white bar, and teal panels.
"""
from __future__ import annotations

import html

APP_VERSION = "0.18.28"

EL_GRANDE_CSS = r"""
:root {
  color-scheme: dark;
  --app-red: #000000;
  --app-red-deep: #141414;
  --panel-teal: #00c4bf;
  --panel-teal-card: #00beb6;
  --panel-teal-deep: #009e9a;
  --btn-teal: #00a9a2;
  --btn-teal-hover: #008e87;
  --input-teal: #008f8b;
  --logo-red: #c9031e;
  --white: #ffffff;
  --white-line: rgba(255,255,255,.55);
  --white-muted: rgba(255,255,255,.92);
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: #000000;
  color: #fff;
  font-family: system-ui, -apple-system, "Segoe UI", Arial, sans-serif;
  font-size: 16px;
  line-height: 1.45;
}
a, a:visited { color: #fff; }
a:hover { color: #fff; text-decoration: underline; }
h1, h2, h3, h4, th, label, b, strong, summary, small { color: #fff; }
h1 { margin: 0 0 6px; font-size: 30px; font-weight: 800; line-height: 1.15; letter-spacing: 0; }
h2 { margin: 0 0 12px; font-size: 26px; font-weight: 750; line-height: 1.2; }
h3 { margin: 0 0 8px; font-size: 18px; font-weight: 700; line-height: 1.25; }
code {
  background: rgba(0, 118, 114, .65);
  color: #fff;
  padding: 2px 6px;
  border-radius: 5px;
  border: 1px solid rgba(255,255,255,.35);
  font-size: 0.92em;
}
hr.eg-rule {
  border: 0;
  border-top: 1px solid rgba(255,255,255,.55);
  margin: 16px 0;
}

/* Exact El Grande two-column dashboard layout (mirrors mavis_theme.py + shop_ui.py) */
.dashboard-layout {
  display: grid;
  grid-template-columns: 233px minmax(0, 1fr);
  gap: 22px;
  max-width: 1462px;
  margin: auto;
  padding: 12px 15px 36px;
}
.sidebar { min-width: 0; padding: 0; }
.sidebar-brand {
  border-radius: 15px;
  border: 3px solid #00c4bf;
  background: #c9031e;
  height: 145px;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 19px;
  text-decoration: none;
}
.sidebar-brand img {
  width: 128px;
  height: 128px;
  object-fit: contain;
}
.sidebar-links {
  display: flex;
  flex-direction: column;
  gap: 11px;
}
.sidebar-links a {
  background: #00beb6;
  color: #fff;
  display: block;
  border-radius: 13px;
  font-size: 18px;
  font-weight: 700;
  padding: 16px 19px;
  text-decoration: none;
}
.sidebar-links a:hover {
  background: #009f99;
  text-decoration: none;
}
.sidebar-links a.active {
  background: #00948e;
  box-shadow: 0 0 0 2px #fff inset;
}
.sidebar-bottom {
  border-top: 3px solid #00c4bf;
  margin: 50px 10px 0;
  padding-top: 18px;
  color: #fff;
  line-height: 1.5;
}
.dashboard-workspace { min-width: 0; }
.dashboard-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  min-height: 145px;
}
.dashboard-title {
  display: flex;
  gap: 24px;
  align-items: center;
  min-width: 0;
}
.dashboard-title .separator {
  height: 100px;
  border-left: 3px solid #fff;
  flex: none;
}
.dashboard-title strong {
  font-size: 64px;
  line-height: 1.05;
  letter-spacing: 0;
  font-weight: 800;
  display: block;
}
.dashboard-title small {
  display: block;
  font-size: 17px;
  color: #fff;
}
.dashboard-header-rule {
  border: 0;
  border-bottom: 1px solid rgba(255,255,255,.8);
  margin: 0 0 21px;
}
.dashboard-main {
  margin: 0;
  padding: 0;
  max-width: none;
}

/* Outreach section sub-tabs inside workspace */
.outreach-subnav {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin: 0 0 18px;
}
.outreach-subnav a {
  background: #00beb6;
  color: #fff;
  text-decoration: none;
  padding: 10px 16px;
  border-radius: 10px;
  font-size: 15px;
  font-weight: 700;
  border: 1px solid rgba(255,255,255,.55);
}
.outreach-subnav a:hover {
  background: #009f99;
  text-decoration: none;
}
.outreach-subnav a.active {
  background: #008e87;
  border-color: #fff;
  box-shadow: 0 0 0 1px #fff inset;
}

/* Section header banner inside workspace */
.page-intro {
  background: #00beb6;
  border-radius: 10px;
  padding: 20px;
  margin: 0 0 16px;
}
.page-intro p, .page-intro div {
  margin: 4px 0 0;
  color: #fff;
}
.muted, .hint {
  color: rgba(255,255,255,.92);
  font-size: 13.5px;
}

/* Teal panels, cards, stats, banners */
.cards, .stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 14px;
  margin: 0 0 16px;
}
.card, section, .stat, .draft, .banner {
  background: #00beb6;
  color: #fff;
  border: 0;
  border-radius: 10px;
  padding: 20px;
  box-shadow: none;
}
section, .card, .draft {
  margin: 16px 0;
}
.cards .card, .stats .stat {
  margin: 0;
  padding: 18px;
}
.card strong, .stat strong {
  display: block;
  font-size: 27px;
  line-height: 1.15;
  color: #fff;
}
section > strong {
  font-size: 22px;
  display: block;
  margin-bottom: 6px;
}
.banner {
  margin-bottom: 16px;
  border: 1px solid rgba(255,255,255,.65);
  background: #00a9a2;
}
.subcard {
  background: #009e9a;
  border: 1px solid rgba(255,255,255,.45);
  border-radius: 9px;
  padding: 12px 14px;
  margin: 10px 0;
}

/* Grids & rows */
.grid {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(290px, .85fr);
  gap: 18px;
  align-items: start;
}
@media (max-width: 1040px) {
  .grid { grid-template-columns: 1fr; }
}
.row, .actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
}
.actions { margin: 14px 0; }
.fields, .preview-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
  margin: 12px 0;
}
label {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 13.5px;
  font-weight: 600;
  color: #fff;
}

/* Buttons (exact mavis_theme.py teal + white border) */
button, .btn, .action, button[type=submit] {
  background: #00a9a2;
  color: #fff;
  border: 1px solid rgba(255,255,255,.85);
  border-radius: 7px;
  padding: 10px 15px;
  font: inherit;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
  text-decoration: none;
  display: inline-block;
  line-height: 1.25;
}
button:hover, .btn:hover, .action:hover {
  background: #008e87;
  color: #fff;
  text-decoration: none;
}
button:disabled, .btn:disabled {
  opacity: .55;
  cursor: not-allowed;
}
button.secondary, .btn.secondary {
  background: #008f8b;
  border-color: rgba(255,255,255,.78);
}
button.secondary:hover, .btn.secondary:hover {
  background: #007975;
}
button.danger, .btn.danger {
  background: #c9031e;
  border-color: rgba(255,255,255,.88);
}
button.danger:hover, .btn.danger:hover {
  background: #a40218;
}

/* Inputs, selects, textareas */
input[type=text], input[type=url], input[type=email], input[type=number],
input[type=datetime-local], input[type=file], select, textarea {
  width: 100%;
  background: #008f8b;
  color: #fff;
  border: 1px solid rgba(255,255,255,.78);
  border-radius: 7px;
  padding: 9px 11px;
  font: inherit;
}
input::placeholder, textarea::placeholder {
  color: rgba(255,255,255,.82);
}
select option {
  background: #008f8b;
  color: #fff;
}
input[type=checkbox], input[type=radio] {
  accent-color: #c90028;
  width: auto;
}
input:focus-visible, select:focus-visible, textarea:focus-visible,
button:focus-visible, .btn:focus-visible, a:focus-visible, summary:focus-visible {
  outline: 3px solid #fff;
  outline-offset: 2px;
}
textarea { min-height: 76px; resize: vertical; }
textarea.csv-box {
  min-height: 92px;
  font: 13px/1.45 ui-monospace, SFMono-Regular, Menlo, monospace;
}

/* Tables */
.table {
  background: #00beb6;
  border-radius: 10px;
  padding: 8px 14px 14px;
  overflow: auto;
  max-height: 68vh;
  margin-top: 16px;
}
table {
  width: 100%;
  border-collapse: collapse;
  color: #fff;
  font-size: 14px;
}
th, td {
  text-align: left;
  padding: 10px 9px;
  border-bottom: 1px solid rgba(255,255,255,.55);
  vertical-align: top;
}
thead th, th {
  position: sticky;
  top: 0;
  background: #009e9a;
  color: #fff;
  font-weight: 750;
  z-index: 1;
}

/* Details / Disclosure */
details { margin-top: 10px; }
details summary {
  cursor: pointer;
  font-weight: 700;
  color: #fff;
  padding: 6px 0;
}

/* Email preview & controller drafts */
.preview-email {
  background: #009e9a;
  border: 1px solid rgba(255,255,255,.55);
  border-radius: 10px;
  padding: 16px;
  margin: 14px 0;
}
.preview-email pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: #fff;
  color: #111;
  padding: 16px;
  border-radius: 8px;
  border: 1px solid rgba(255,255,255,.8);
}
.preview-email iframe {
  width: 100%;
  height: 600px;
  border: 1px solid rgba(255,255,255,.8);
  border-radius: 8px;
  background: #fff;
}
.preview-services, .pass {
  color: #fff;
  font-weight: 700;
}
.preview-result { margin-top: 18px; }
.email {
  background: #fff;
  color: #111;
  border-radius: 8px;
  padding: 18px;
  margin: 12px 0;
  max-width: 680px;
}
.email h3, .email p, .email strong { color: #111; }
.email a { color: #007975; }
.email p { white-space: pre-wrap; margin: 0 0 14px; }
.status { font-weight: 750; }

/* Power Dialer specifics */
.lead-title { font-size: 23px; font-weight: 800; margin-bottom: 4px; color: #fff; }
.lead-phone { font-size: 21px; font-weight: 800; color: #fff; letter-spacing: .02em; margin: 6px 0; }
.points { margin: 10px 0 0 18px; padding: 0; }
.points li { margin-bottom: 6px; }
.disp-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin: 10px 0;
}
@media (max-width: 560px) {
  .disp-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.disp-btn {
  background: #009e9a;
  border: 1px solid rgba(255,255,255,.78);
  padding: 9px 10px;
  font-size: 13px;
  text-align: center;
}
.disp-btn:hover { background: #008581; }
.disp-btn.selected {
  background: #000000;
  border: 2px solid #fff;
  color: #fff;
}
.queue-list {
  max-height: 540px;
  overflow: auto;
  background: #009e9a;
  border: 1px solid rgba(255,255,255,.55);
  border-radius: 8px;
}
.queue-item {
  padding: 11px 13px;
  border-bottom: 1px solid rgba(255,255,255,.35);
  cursor: pointer;
  display: flex;
  justify-content: space-between;
  gap: 10px;
  align-items: center;
}
.queue-item:hover, .queue-item.active {
  background: #008581;
}
.queue-item strong { display: block; color: #fff; }
.badge {
  display: inline-block;
  font-size: 12px;
  font-weight: 700;
  padding: 3px 9px;
  border-radius: 7px;
  background: #008581;
  color: #fff;
  border: 1px solid rgba(255,255,255,.55);
}
.status-bar {
  padding: 10px 13px;
  border-radius: 8px;
  background: #008f8b;
  border: 1px solid rgba(255,255,255,.65);
  margin: 12px 0;
  font-weight: 700;
  color: #fff;
}

/* Live run log */
pre.log {
  background: #00736f;
  border: 1px solid rgba(255,255,255,.55);
  border-radius: 10px;
  padding: 14px;
  min-height: 240px;
  max-height: 520px;
  overflow: auto;
  font: 13px/1.45 ui-monospace, SFMono-Regular, Menlo, monospace;
  white-space: pre-wrap;
  word-break: break-word;
  color: #fff;
}

/* Exact mavis_theme.py responsive breakpoints */
@media (max-width: 1120px) {
  .dashboard-layout { grid-template-columns: 190px minmax(0, 1fr); }
  .dashboard-title strong { font-size: 46px; }
  .dashboard-title small { font-size: 14px; }
  .sidebar-brand { height: 127px; }
  .sidebar-brand img { width: 112px; height: 112px; }
  .sidebar-links a { font-size: 15px; padding: 13px; }
}
@media (max-width: 800px) {
  .dashboard-layout { display: block; }
  .sidebar-brand { display: none; }
  .sidebar-links { flex-direction: row; flex-wrap: wrap; margin: 8px 0 15px; gap: 7px; }
  .sidebar-links a { font-size: 13px; padding: 9px 12px; }
  .sidebar-bottom { display: none; }
  .dashboard-header { min-height: 110px; }
  .dashboard-title strong { font-size: 34px; }
  .dashboard-title small { font-size: 11px; }
  h2 { font-size: 22px; }
}
@media (max-width: 560px) {
  .dashboard-header { align-items: flex-start; padding-top: 10px; }
  .dashboard-title .separator { height: 70px; }
  .dashboard-title { gap: 9px; }
  .dashboard-title strong { font-size: 25px; }
}
"""


def _sidebar_html(active: str) -> str:
    sidebar_active = "dialer" if active == "dialer" else "prospects"
    links = [
        ("dashboard", "http://127.0.0.1:8765/#dashboard", "⌂ &nbsp;Dashboard"),
        ("jobs", "http://127.0.0.1:8765/#jobs", "⚒ &nbsp;Jobs"),
        ("calendar", "http://127.0.0.1:8765/#calendar", "▦ &nbsp;Calendar"),
        ("pos", "http://127.0.0.1:8765/pos", "▦ &nbsp;Point of Sale"),
        ("inventory", "http://127.0.0.1:8765/inventory", "Inventory"),
        ("purchases", "http://127.0.0.1:8765/purchases", "Purchase orders"),
        ("work-orders", "http://127.0.0.1:8765/work-orders", "Work orders"),
        ("recurring", "http://127.0.0.1:8765/recurring", "↻ &nbsp;Recurring Plans"),
        ("customers", "http://127.0.0.1:8765/#jobs", "♙ &nbsp;Customers"),
        ("invoices", "http://127.0.0.1:8765/#jobs", "▤ &nbsp;Invoices"),
        ("bank", "http://127.0.0.1:8765/bank", "$ &nbsp;Money &amp; Banks"),
        ("safe", "http://127.0.0.1:8765/bank#cash-count", "▣ &nbsp;Safe Count"),
        ("prospects", "/prospects", "◎ &nbsp;Prospects &amp; Outreach"),
        ("dialer", "/dialer", "☎ &nbsp;Power Dialer"),
        ("reports", "http://127.0.0.1:8765/reports/accountant", "▥ &nbsp;Reports &amp; Tax Export"),
        ("setup", "http://127.0.0.1:8765/setup", "✦ &nbsp;Setup Wizard"),
        ("staff", "http://127.0.0.1:8765/staff", "♙ &nbsp;Staff &amp; Roles"),
        ("vault", "http://127.0.0.1:8765/owner-vault", "⚿ &nbsp;Owner Vault"),
        ("license", "http://127.0.0.1:8765/license", "⚷ &nbsp;License"),
        ("settings", "http://127.0.0.1:8765/settings", "⚙ &nbsp;Settings"),
    ]
    nav_items = "".join(
        f'<a href="{href}"' + (' class="active"' if key == sidebar_active else "") + f">{label}</a>"
        for key, href, label in links
    )
    return (
        '<aside class="sidebar">'
        '<a href="http://127.0.0.1:8765/#dashboard" class="sidebar-brand" aria-label="Tomey General Company LLC">'
        '<img src="/brand/logo.png" alt="Tomey General Company LLC logo">'
        '</a>'
        f'<div class="sidebar-links">{nav_items}</div>'
        '<div class="sidebar-bottom">'
        '<strong>● System status</strong>'
        f'<div>El Grande v{APP_VERSION}</div>'
        '<a href="http://127.0.0.1:8765/health">View connection status</a>'
        '</div>'
        '</aside>'
    )


def _subnav_html(active: str) -> str:
    tabs = [
        ("prospects", "/prospects", "Prospects"),
        ("discovery", "/", "Lead Discovery"),
        ("dialer", "/dialer", "Power Dialer"),
        ("drafts", "/email-drafts", "Email Drafts"),
        ("outreach", "/outreach", "Campaigns"),
        ("terminal", "/terminal", "Run Log"),
        ("templates", "http://127.0.0.1:8765/settings/templates", "Email Templates"),
    ]
    items = "".join(
        f'<a href="{href}"' + (' class="active"' if key == active else "") + f">{label}</a>"
        for key, href, label in tabs
    )
    return f'<nav class="outreach-subnav" aria-label="Outreach tools">{items}</nav>'


def shell_open(active: str, heading: str = "", subtitle_html: str = "") -> str:
    intro = ""
    if heading:
        sub = f"<div>{subtitle_html}</div>" if subtitle_html else ""
        intro = f'<div class="page-intro"><h1>{html.escape(heading)}</h1>{sub}</div>'
    return (
        '<div class="dashboard-layout">'
        + _sidebar_html(active)
        + '<div class="dashboard-workspace">'
        '<div class="dashboard-header">'
        '<div class="dashboard-title">'
        '<span class="separator"></span>'
        '<div><strong>EL GRANDE</strong>'
        '<small>Operations, outreach, and local AI workspace</small></div>'
        '</div>'
        '</div>'
        '<hr class="dashboard-header-rule">'
        '<main class="dashboard-main">'
        + _subnav_html(active)
        + intro
    )


def shell_close() -> str:
    return "</main></div></div>"


def nav_bar(active: str) -> str:
    """Backward-compatible helper returning the El Grande sidebar + workspace opener."""
    return shell_open(active)
