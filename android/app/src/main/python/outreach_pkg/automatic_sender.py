"""Run full autonomous outreach (research, verify, qualify, draft, send) when enabled."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

import auto_discover
from config import IDENTITY_IS_PLACEHOLDER, OUTLEAD_HOME, SEQUENCE
from core.logbook import get_logger, setup_logging
from enrichment import llm_writer, verify
from enrichment.harvester import harvest_site
from qualifier import qualify
from storage import gate_store, store

setup_logging("automatic-sender")
log = get_logger(__name__)


def _ensure_controller_client_path() -> None:
    here = Path(__file__).resolve()
    for parent in (*here.parents, Path("/opt/el-grande")):
        candidate = parent / "integrations" / "all_by_devoll"
        if (candidate / "controller_client.py").is_file():
            text = str(candidate)
            if text not in sys.path:
                sys.path.insert(0, text)
            break


_ensure_controller_client_path()
from controller_client import ControllerUnavailable, controller_health  # noqa: E402


@contextmanager
def _run_lock(lock_path: Path):
    """Prevent overlapping timer/manual runs from colliding or double-sending."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    acquired = False
    try:
        if fcntl is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except BlockingIOError:
                yield False
                return
        else:
            acquired = True
        yield True
    finally:
        if acquired and fcntl is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def _prepare_one_lead(conn, lead: dict, now: str) -> tuple[str, dict | None]:
    """Research, verify email, qualify, and draft a gated Qwen sequence for one lead.

    Returns (outcome, diagnostics) where outcome is one of:
      'drafted' | 'skipped' | 'draft_failed' | 'stop_contact' | 'controller_down'
    """
    place_key = lead["place_key"]
    website = str(lead.get("website") or "").strip()
    if not website:
        return "skipped", None

    supplied_email = str(lead.get("email") or "").strip()
    email_status = str(lead.get("email_status") or "").strip()
    site_text = str(lead.get("website_text") or "").strip()

    # Step 1: Verify supplied email or harvest website for contact info & text.
    if supplied_email:
        if email_status != "valid":
            email_status = verify.verify_email(supplied_email)
            store.set_manual_email_status(conn, place_key, email_status, now)

        if email_status == "valid":
            if not site_text:
                harvested = harvest_site(place_key, website)
                site_text = (harvested.page_text or "").strip()
                gate_store.save_website_text(conn, place_key, harvested.page_text)
                store.save_site_contacts(
                    conn, place_key, harvested.socials, harvested.phones, now
                )
        else:
            # Supplied address failed verification; check the website for a live public email.
            harvested = harvest_site(place_key, website)
            site_text = (harvested.page_text or "").strip()
            gate_store.save_website_text(conn, place_key, harvested.page_text)
            found_email, found_status = verify.best_verified(harvested.all_emails)
            if found_email and found_status == "valid":
                store.save_enrichment(
                    conn, place_key, found_email, harvested.all_emails,
                    harvested.source, harvested.status, harvested.socials,
                    harvested.phones, found_status, now,
                )
            else:
                store.save_site_contacts(
                    conn, place_key, harvested.socials, harvested.phones, now
                )
    else:
        harvested = harvest_site(place_key, website)
        site_text = (harvested.page_text or "").strip()
        found_email, found_status = verify.best_verified(harvested.all_emails)
        store.save_enrichment(
            conn, place_key, found_email, harvested.all_emails,
            harvested.source, harvested.status, harvested.socials,
            harvested.phones, found_status, now,
        )
        gate_store.save_website_text(conn, place_key, harvested.page_text)

    lead = store.lead_row(conn, place_key) or lead

    # Step 2: Score & qualify using the refreshed email/website/contact fields.
    qres = qualify.qualify(lead)
    store.save_qualification(conn, place_key, qres, now)
    lead = store.lead_row(conn, place_key) or lead

    email = str(lead.get("email") or "").strip()
    if (
        not email
        or lead.get("email_status") != "valid"
        or store.is_suppressed(conn, email)
        or lead.get("qualify_status") != "qualified"
    ):
        return "skipped", None

    # Step 3: Draft controller-gated 3-step sequence through local Qwen.
    website_text = str(lead.get("website_text") or site_text or "").strip()
    if not website_text:
        store.mark_draft_failed(conn, place_key, now)
        log.info("  Skipped %s: no readable website text for evidence-grounded draft.",
                 lead.get("name"))
        return "draft_failed", {"section": "research", "reason": "no readable website text"}

    diagnostics: dict = {}
    try:
        draft = llm_writer.compose_emails(lead, website_text, diagnostics=diagnostics)
    except ControllerUnavailable as exc:
        log.warning("Local Qwen controller became unavailable while drafting %s: %s",
                    lead.get("name"), exc)
        return "controller_down", diagnostics

    if not draft:
        if diagnostics.get("section") == "contact details":
            log.warning(
                "Autopilot drafting paused: %s",
                diagnostics.get("reason") or "sender contact details are incomplete",
            )
            return "stop_contact", diagnostics
        store.mark_draft_failed(conn, place_key, now)
        log.info("  Draft did not pass controller gates for %s (%s): %s",
                 lead.get("name"),
                 diagnostics.get("section") or "unknown",
                 diagnostics.get("reason") or "gate rejected")
        return "draft_failed", diagnostics

    store.save_llm_emails(conn, place_key, draft, now)
    log.info("  Auto-prepared and drafted 3-step sequence for %s (%s).",
             lead.get("name"), email)
    return "drafted", diagnostics


def prepare_pending_leads(conn, *, batch_limit: int | None = None,
                          now: str | None = None) -> dict:
    """Automatically research, verify, qualify, and Qwen-draft pending leads."""
    counts = {
        "controller_ready": True,
        "processed": 0,
        "drafted": 0,
        "draft_failed": 0,
        "skipped": 0,
        "stopped_reason": None,
    }
    try:
        health = controller_health()
        if isinstance(health, dict) and health.get("ollama_ok") is False:
            raise ControllerUnavailable("Ollama model is not ready")
    except Exception as exc:
        counts["controller_ready"] = False
        counts["stopped_reason"] = "controller_unavailable"
        log.warning(
            "Local Qwen controller is not ready (%s); skipping auto-drafting "
            "this pass and proceeding to send any already-drafted follow-ups.",
            exc,
        )
        return counts

    now_dt = datetime.fromisoformat(now) if now else datetime.now()
    now_iso = now or now_dt.isoformat(timespec="seconds")
    cooldown_hours = int(SEQUENCE.get("draft_retry_cooldown_hours", 6))
    cutoff_iso = (now_dt - timedelta(hours=cooldown_hours)).isoformat(timespec="seconds")
    limit = int(batch_limit if batch_limit is not None else SEQUENCE.get("autodraft_batch", 3))

    candidates = store.leads_needing_autoprepare(
        conn, limit=max(1, limit), retry_cutoff_iso=cutoff_iso
    )
    if not candidates:
        log.info("Autopilot prepare: no un-drafted prospects waiting.")
        return counts

    log.info("Autopilot prepare: processing up to %d pending prospect(s)...", len(candidates))
    for lead in candidates:
        counts["processed"] += 1
        try:
            outcome, _diag = _prepare_one_lead(conn, lead, now_iso)
        except Exception:
            log.exception("Autopilot prepare failed unexpectedly for %s", lead.get("name"))
            store.mark_draft_failed(conn, lead["place_key"], now_iso)
            counts["draft_failed"] += 1
            continue

        if outcome == "drafted":
            counts["drafted"] += 1
        elif outcome == "skipped":
            counts["skipped"] += 1
        elif outcome == "draft_failed":
            counts["draft_failed"] += 1
        elif outcome == "stop_contact":
            counts["stopped_reason"] = "contact_details"
            break
        elif outcome == "controller_down":
            counts["controller_ready"] = False
            counts["stopped_reason"] = "controller_unavailable"
            break

    log.info(
        "Autopilot prepare complete: %d drafted, %d skipped, %d deferred.",
        counts["drafted"], counts["skipped"], counts["draft_failed"],
    )
    return counts


def main() -> int:
    if os.environ.get("EL_GRANDE_ANDROID") == "1":
        try:
            import config as _cfg
            _cfg.reload_runtime_settings()
        except Exception:
            pass
    if os.environ.get("OUTREACH_AUTOSEND_ENABLED", "0") != "1":
        log.info("Automatic email sending is paused in El Grande settings.")
        return 0
    if SEQUENCE["dry_run"]:
        log.error("Automatic email sending is disabled by the code-level send gate.")
        return 2
    if IDENTITY_IS_PLACEHOLDER:
        log.error("Automatic email sending refused: configure sender identity in Settings first.")
        return 2

    lock_path = OUTLEAD_HOME / "automatic-sender.lock"
    with _run_lock(lock_path) as locked:
        if not locked:
            log.info("Another automatic outreach pass is already running; skipping overlap.")
            return 0

        conn = store.connect()
        try:
            auto_discover.run_discovery_if_needed(conn)
            prepare_pending_leads(conn)
        finally:
            conn.close()

        if os.environ.get("EL_GRANDE_ANDROID") == "1":
            import outreach as _outreach_mod
            return int(_outreach_mod.main(["--live"]) or 0)
        root = Path(__file__).resolve().parent
        result = subprocess.run([sys.executable, "-u", "outreach.py", "--live"],
                                cwd=root, check=False)
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
