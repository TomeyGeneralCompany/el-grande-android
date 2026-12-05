"""Automatic daily local backups and one-click ZIP download (excluding secrets)."""
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import zipfile

DEFAULT_BACKUP_DIR = Path.home() / ".local" / "share" / "el-grande" / "backups"
_SECRET_TOKENS = ("PASSWORD", "SECRET", "TOKEN", "KEY")


def backup_dir(settings=None):
    configured = ""
    if settings is not None:
        configured = str(settings.get("EL_GRANDE_BACKUP_DIR") or "").strip()
    if not configured:
        configured = str(os.environ.get("EL_GRANDE_BACKUP_DIR") or "").strip()
    if not configured:
        try:
            import office_settings
            configured = str(office_settings.existing().get("EL_GRANDE_BACKUP_DIR") or "").strip()
        except Exception:
            configured = ""
    return Path(configured).expanduser() if configured else DEFAULT_BACKUP_DIR


def _safe_settings_snapshot(settings=None):
    if settings is None:
        try:
            import office_settings
            settings = office_settings.existing()
        except Exception:
            settings = {}
    return {
        k: v for k, v in sorted((settings or {}).items())
        if not any(tok in k.upper() for tok in _SECRET_TOKENS)
    }


def _snapshot_sqlite(db_path):
    """Return consistent bytes of a live SQLite database using the online backup API."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return None
    fd, tmp_name = tempfile.mkstemp(prefix=".el-grande-snap-", suffix=".sqlite3")
    os.close(fd)
    try:
        with sqlite3.connect(str(db_path), timeout=15) as src, sqlite3.connect(tmp_name) as dst:
            src.backup(dst)
        return Path(tmp_name).read_bytes()
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def build_backup_zip(db_path, invoice_root, settings=None, logo_path=None):
    """Build a complete local backup ZIP in memory (DB, PDFs, logo, non-secret settings)."""
    buf = io.BytesIO()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    invoice_count = 0
    has_db = False
    has_logo = False

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        db_bytes = _snapshot_sqlite(db_path)
        if db_bytes is not None:
            zf.writestr("tickets.sqlite3", db_bytes)
            has_db = True

        inv_dir = Path(invoice_root) if invoice_root is not None else None
        if inv_dir and inv_dir.is_dir():
            for pdf in sorted(inv_dir.glob("*.pdf")):
                if pdf.is_file():
                    zf.writestr(f"invoices/{pdf.name}", pdf.read_bytes())
                    invoice_count += 1

        if logo_path is None:
            try:
                import office_settings
                logo_path = office_settings.custom_logo_path(settings)
            except Exception:
                logo_path = None
        if logo_path and Path(logo_path).is_file():
            zf.writestr("brand/logo.png", Path(logo_path).read_bytes())
            has_logo = True

        safe_cfg = _safe_settings_snapshot(settings)
        zf.writestr("settings-nonsecret.json", json.dumps(safe_cfg, indent=2, sort_keys=True))
        manifest = {
            "created_at": now,
            "has_database": has_db,
            "invoice_count": invoice_count,
            "has_custom_logo": has_logo,
            "note": "Passwords, tokens, and API secrets are intentionally omitted from backups.",
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return buf.getvalue()


def write_backup(db_path, invoice_root, target_dir=None, keep=14, settings=None, logo_path=None):
    """Write a timestamped backup ZIP atomically with 0o600 permissions and prune old copies."""
    dest_dir = Path(target_dir) if target_dir is not None else backup_dir(settings)
    dest_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(dest_dir, 0o700)
    except OSError:
        pass
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = dest_dir / f"el-grande-backup-{stamp}.zip"
    payload = build_backup_zip(db_path, invoice_root, settings=settings, logo_path=logo_path)
    fd, tmp_name = tempfile.mkstemp(prefix=".el-grande-bak-", suffix=".zip", dir=dest_dir)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(payload)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)

    existing = sorted(dest_dir.glob("el-grande-backup-*.zip"))
    if keep and len(existing) > keep:
        for stale in existing[:-keep]:
            try:
                stale.unlink()
            except OSError:
                pass
    return target


def run_daily_backup_if_due(db_path, invoice_root, target_dir=None, keep=14, settings=None, logo_path=None):
    """Create today's automatic backup if one does not already exist."""
    dest_dir = Path(target_dir) if target_dir is not None else backup_dir(settings)
    today_prefix = datetime.now(timezone.utc).strftime("el-grande-backup-%Y%m%d-")
    if dest_dir.is_dir() and any(dest_dir.glob(today_prefix + "*.zip")):
        return None
    return write_backup(db_path, invoice_root, target_dir=dest_dir, keep=keep, settings=settings, logo_path=logo_path)


def status_summary(target_dir=None, settings=None):
    """Return display summary of local backup folder and latest backup."""
    dest_dir = Path(target_dir) if target_dir is not None else backup_dir(settings)
    files = sorted(dest_dir.glob("el-grande-backup-*.zip")) if dest_dir.is_dir() else []
    if not files:
        return {"dir": str(dest_dir), "count": 0, "latest_name": "", "latest_time": "Never"}
    latest = files[-1]
    ts = datetime.fromtimestamp(latest.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return {"dir": str(dest_dir), "count": len(files), "latest_name": latest.name, "latest_time": ts}
