"""Proprietary Tomey General Company, LLC multi-user staff RBAC, sessions, and audit trail."""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import re
import secrets
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie

ROLES = ("owner", "manager", "tech", "cashier")
ROLE_LABELS = {
    "owner": "Owner (Full Access)",
    "manager": "Manager (Ops, POS, Inventory, Reports)",
    "tech": "Technician (Jobs, Calendar, Work Orders, Inventory)",
    "cashier": "Cashier (POS Register & Customer Payments)",
}
SESSION_COOKIE = "elg_session"
SESSION_TTL_HOURS = 12
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")

DDL = """
CREATE TABLE IF NOT EXISTS staff_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('owner','manager','tech','cashier')),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES staff_users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_username TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    remote_ip TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_log_created ON audit_log(created_at DESC, id DESC);
"""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(con) -> None:
    con.executescript(DDL)


def hash_password(password: str) -> str:
    pw = str(password or "")
    if len(pw) < 8 or len(pw) > 128:
        raise ValueError("Password must be between 8 and 128 characters.")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        parts = str(stored_hash or "").split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4].encode("ascii"))
        expected = base64.b64decode(parts[5].encode("ascii"))
        actual = hashlib.scrypt(str(password or "").encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token or "").encode("utf-8")).hexdigest()


def has_active_users(con) -> bool:
    init(con)
    row = con.execute("SELECT 1 FROM staff_users WHERE active = 1 LIMIT 1").fetchone()
    return row is not None


def list_users(con) -> list[dict]:
    init(con)
    rows = con.execute(
        "SELECT id, username, display_name, role, active, created_at, updated_at FROM staff_users ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def create_user(con, *, username: str, display_name: str, role: str, password: str) -> int:
    init(con)
    uname = str(username or "").strip().lower()
    if not USERNAME_RE.fullmatch(uname):
        raise ValueError("Username must be 2–32 lowercase letters, numbers, dots, hyphens, or underscores.")
    dname = str(display_name or "").strip()[:80]
    if not dname:
        raise ValueError("Enter a display name for the staff member.")
    role_clean = str(role or "").strip().lower()
    if role_clean not in ROLES:
        raise ValueError("Choose a valid role: owner, manager, tech, or cashier.")
    pw_hash = hash_password(password)
    now = utc()
    exists = con.execute("SELECT id FROM staff_users WHERE username = ?", (uname,)).fetchone()
    if exists:
        raise ValueError(f"Username '{uname}' already exists.")
    cur = con.execute(
        """INSERT INTO staff_users (username, display_name, role, password_hash, active, created_at, updated_at)
           VALUES (?, ?, ?, ?, 1, ?, ?)""",
        (uname, dname, role_clean, pw_hash, now, now),
    )
    return int(cur.lastrowid)


def update_user(con, user_id: int, *, role: str | None = None, active: int | None = None, new_password: str | None = None) -> None:
    init(con)
    row = con.execute("SELECT * FROM staff_users WHERE id = ?", (int(user_id),)).fetchone()
    if not row:
        raise LookupError("Staff user not found.")
    next_role = str(role or row["role"]).strip().lower()
    if next_role not in ROLES:
        raise ValueError("Invalid role.")
    next_active = int(row["active"]) if active is None else (1 if int(active) else 0)
    # Prevent locking out the very last active owner
    if row["role"] == "owner" and row["active"] == 1 and (next_role != "owner" or next_active == 0):
        other_owners = con.execute(
            "SELECT COUNT(*) FROM staff_users WHERE role = 'owner' AND active = 1 AND id != ?",
            (int(user_id),),
        ).fetchone()[0]
        if int(other_owners) == 0:
            raise ValueError("Keep at least one active Owner account so you do not lock yourself out.")
    pw_hash = row["password_hash"]
    invalidate_sessions = next_active == 0
    if new_password and str(new_password).strip():
        pw_hash = hash_password(str(new_password))
        invalidate_sessions = True
    con.execute(
        "UPDATE staff_users SET role = ?, active = ?, password_hash = ?, updated_at = ? WHERE id = ?",
        (next_role, next_active, pw_hash, utc(), int(user_id)),
    )
    if invalidate_sessions:
        con.execute("DELETE FROM staff_sessions WHERE user_id = ?", (int(user_id),))


def authenticate_credentials(con, username: str, password: str) -> dict | None:
    init(con)
    uname = str(username or "").strip().lower()
    row = con.execute(
        "SELECT id, username, display_name, role, password_hash, active FROM staff_users WHERE username = ?",
        (uname,),
    ).fetchone()
    if not row or int(row["active"]) != 1:
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
    }


def create_session(con, user_id: int) -> str:
    init(con)
    raw = secrets.token_urlsafe(32)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    exp = (now_dt + timedelta(hours=SESSION_TTL_HOURS)).isoformat(timespec="seconds")
    # Prune expired sessions opportunistically
    con.execute("DELETE FROM staff_sessions WHERE expires_at <= ?", (now,))
    con.execute(
        "INSERT INTO staff_sessions (token_hash, user_id, created_at, expires_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
        (_hash_token(raw), int(user_id), now, exp, now),
    )
    return raw


def destroy_session(con, raw_token: str) -> None:
    if not raw_token:
        return
    init(con)
    con.execute("DELETE FROM staff_sessions WHERE token_hash = ?", (_hash_token(raw_token),))


def session_user_from_cookie_header(con, cookie_header: str) -> dict | None:
    if not cookie_header:
        return None
    init(con)
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        return None
    morsel = jar.get(SESSION_COOKIE)
    if not morsel or not morsel.value:
        return None
    now = utc()
    row = con.execute(
        """SELECT u.id, u.username, u.display_name, u.role, u.active, s.expires_at, s.token_hash
           FROM staff_sessions s
           JOIN staff_users u ON u.id = s.user_id
           WHERE s.token_hash = ?""",
        (_hash_token(morsel.value),),
    ).fetchone()
    if not row or int(row["active"]) != 1 or row["expires_at"] <= now:
        return None
    con.execute("UPDATE staff_sessions SET last_seen_at = ? WHERE token_hash = ?", (now, row["token_hash"]))
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
    }


def parse_basic_auth(auth_header: str) -> tuple[str, str] | None:
    if not auth_header or not auth_header.startswith("Basic "):
        return None
    try:
        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        if ":" not in decoded:
            return None
        user, pw = decoded.split(":", 1)
        return user, pw
    except Exception:
        return None


def log_audit(con, *, actor: dict | None, action: str, target: str = "", detail: str = "", remote_ip: str = "") -> None:
    init(con)
    uname = str((actor or {}).get("username") or "owner")[:64]
    role = str((actor or {}).get("role") or "owner")[:32]
    con.execute(
        """INSERT INTO audit_log (actor_username, actor_role, action, target, detail, remote_ip, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (uname, role, str(action)[:80], str(target)[:120], str(detail)[:300], str(remote_ip)[:64], utc()),
    )


def recent_audit(con, limit: int = 100) -> list[dict]:
    init(con)
    rows = con.execute(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (int(limit),)
    ).fetchall()
    return [dict(r) for r in rows]


def can_access(role: str, method: str, path: str) -> bool:
    """Fail-closed role-based access check for every authenticated route."""
    r = str(role or "").strip().lower()
    if r == "owner":
        return True
    if r not in ROLES:
        return False

    # Owner-only administrative & financial control surfaces
    owner_only_prefixes = (
        "/staff",
        "/owner-vault",
        "/license",
        "/settings",
        "/setup",
        "/bank",
        "/backup",
        "/brand/upload-logo",
        "/brand/remove-logo",
        "/payments/sync",
        "/automation/",
    )
    if path in ("/staff", "/owner-vault", "/license", "/settings", "/setup", "/bank") or path.startswith(owner_only_prefixes):
        return False

    # Shared read/brand/health/logout endpoints
    if path in ("/", "/health", "/ready", "/logout", "/login") or path.startswith("/brand/"):
        return True

    if r == "manager":
        return True

    if r == "tech":
        # Techs cannot issue POS refunds, view accounting tax exports, or manage recurring billing plans
        if path.startswith("/reports/") or path.startswith("/pos/refund") or path.startswith("/pos/api/refund"):
            return False
        if path.startswith("/ticket/") and path.endswith("/void-payment"):
            return False
        return True

    if r == "cashier":
        # Cashiers can run POS register/checkout and collect payments on tickets, not refund/void/inventory/reports
        if path == "/pos" or path.startswith("/pos/receipt/"):
            return True
        if path in (
            "/pos/api/catalog", "/pos/api/barcode", "/pos/api/checkout",
            "/pos/api/hold", "/pos/api/holds", "/pos/api/open-drawer", "/pos/api/payment-link",
            "/pos/shift/open", "/pos/shift/payout",
        ):
            return True
        if method == "GET" and re.fullmatch(r"/ticket/[0-9]+(/invoice\.pdf)?", path):
            return True
        if method == "POST" and re.fullmatch(r"/ticket/[0-9]+/(payment|pay-in-full|payment-link|sync-payment|email-invoice|text-invoice)", path):
            return True
        return False

    return False


def render_login_page(error: str = "", next_path: str = "/") -> str:
    esc = html.escape
    safe_next = next_path if (next_path and next_path.startswith("/") and not next_path.startswith("//")) else "/"
    err_html = f'<p style="background:#b91c1c;color:#fff;padding:10px 14px;border-radius:8px;margin-bottom:14px">{esc(error)}</p>' if error else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>El Grande — Staff Sign In</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#0f172a;color:#f8fafc;margin:0;display:grid;place-items:center;min-height:100vh;padding:20px}"
        ".card{background:#1e293b;border:1px solid #334155;border-radius:14px;padding:28px;max-width:400px;width:100%;box-shadow:0 20px 50px rgba(0,0,0,.4)}"
        "h1{margin:0 0 6px;font-size:24px}p.sub{margin:0 0 20px;color:#94a3b8;font-size:14px}"
        "label{display:block;font-size:13px;font-weight:600;margin-bottom:12px}"
        "input{width:100%;box-sizing:border-box;padding:10px 12px;margin-top:5px;border-radius:8px;border:1px solid #475569;background:#0f172a;color:#fff;font-size:15px}"
        "button{width:100%;padding:12px;border:0;border-radius:8px;background:#0ea5e9;color:#fff;font-weight:700;font-size:15px;cursor:pointer;margin-top:6px}"
        "</style></head><body><div class='card'>"
        "<h1>El Grande</h1><p class='sub'>Sign in with your staff account</p>"
        + err_html
        + "<form method='post' action='/login'>"
        + f"<input type='hidden' name='next' value='{esc(safe_next)}'>"
        + "<label>Username<input name='username' type='text' autocomplete='username' required autofocus></label>"
        + "<label>Password<input name='password' type='password' autocomplete='current-password' required></label>"
        + "<button type='submit'>Sign In</button></form></div></body></html>"
    )


def render_staff_page(con, *, current_user: dict, status: str = "") -> str:
    import shop_ui
    esc = html.escape
    users = list_users(con)
    audits = recent_audit(con, limit=80)
    banners = {
        "created": "Staff account created. Multi-user role login is now active.",
        "updated": "Staff account updated.",
    }
    notice = f'<div class="notice" style="margin-bottom:14px">{esc(banners[status])}</div>' if status in banners else ""

    mode_banner = (
        '<p class="muted">Active staff accounts: <strong>' + str(sum(1 for u in users if u["active"]))
        + '</strong>. Signed in as <strong>' + esc(current_user.get("display_name") or current_user.get("username") or "Owner")
        + '</strong> (' + esc(current_user.get("role") or "owner") + '). '
        + ('<form method="post" action="/logout" style="display:inline"><button type="submit" class="action secondary">Sign Out</button></form>' if users else 'Single-machine owner mode until you add your first Owner account below.')
        + '</p>'
    )

    role_opts = "".join(f'<option value="{r}">{esc(ROLE_LABELS[r])}</option>' for r in ROLES)

    user_rows = []
    for u in users:
        r_select = "".join(
            f'<option value="{r}"{" selected" if r == u["role"] else ""}>{esc(r.title())}</option>'
            for r in ROLES
        )
        act_select = (
            f'<option value="1"{" selected" if u["active"] else ""}>Active</option>'
            f'<option value="0"{" selected" if not u["active"] else ""}>Disabled</option>'
        )
        user_rows.append(
            f"<tr><td><strong>{esc(u['username'])}</strong></td>"
            f"<td>{esc(u['display_name'])}</td>"
            f"<td>{esc(ROLE_LABELS.get(u['role'], u['role']))}</td>"
            f"<td>{'Active' if u['active'] else 'Disabled'}</td>"
            f"<td><form method='post' action='/staff/{u['id']}/update' style='display:flex;gap:6px;flex-wrap:wrap;align-items:center'>"
            f"<select name='role' style='width:auto'>{r_select}</select>"
            f"<select name='active' style='width:auto'>{act_select}</select>"
            f"<input name='new_password' type='password' placeholder='New password (optional)' autocomplete='new-password' style='width:160px'>"
            f"<button type='submit' class='action secondary'>Save</button></form></td></tr>"
        )
    users_table = (
        "<table><thead><tr><th>Username</th><th>Name</th><th>Role</th><th>Status</th><th>Manage</th></tr></thead><tbody>"
        + ("".join(user_rows) if user_rows else "<tr><td colspan='5' class='small'>No staff accounts yet. Add an Owner account first to enable named staff logins and role permissions.</td></tr>")
        + "</tbody></table>"
    )

    audit_rows = "".join(
        f"<tr><td class='small'>{esc(a['created_at'])}</td>"
        f"<td>{esc(a['actor_username'])} <span class='small muted'>({esc(a['actor_role'])})</span></td>"
        f"<td><strong>{esc(a['action'])}</strong></td>"
        f"<td>{esc(a['target'])}</td>"
        f"<td class='small'>{esc(a['detail'])}</td></tr>"
        for a in audits
    )
    audit_table = (
        "<table><thead><tr><th>Time (UTC)</th><th>Staff</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead><tbody>"
        + (audit_rows if audit_rows else "<tr><td colspan='5' class='small'>No audit activity logged yet.</td></tr>")
        + "</tbody></table>"
    )

    body = (
        '<div class="intro"><div><p class="eyebrow">TEAM &amp; ACCESS CONTROL</p>'
        '<h1>Staff Accounts, Roles &amp; Audit Trail</h1>' + mode_banner + '</div></div>'
        + notice
        + '<section class="panel"><h2>Add Staff Account</h2>'
        + '<p class="small muted">Tip: Create an <strong>Owner</strong> account first before adding Managers, Technicians, or Cashiers.</p>'
        + '<form method="post" action="/staff/create"><div class="fields">'
        + '<label>Username (lowercase)<input name="username" type="text" required pattern="[a-z0-9][a-z0-9._-]{1,31}" placeholder="alex"></label>'
        + '<label>Full name<input name="display_name" type="text" required placeholder="Alex Rivera"></label>'
        + '<label>Role<select name="role">' + role_opts + '</select></label>'
        + '<label>Password (8+ characters)<input name="password" type="password" required minlength="8" autocomplete="new-password"></label>'
        + '</div><div class="footactions"><button type="submit">Create Staff Account</button></div></form>'
        + '<h3 style="margin-top:18px">Current Staff Accounts</h3>' + users_table + '</section>'
        + '<section class="panel"><h2>Security &amp; Action Audit Log (Latest 80)</h2>' + audit_table + '</section>'
    )
    return shop_ui.page_shell(body)
