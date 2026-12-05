"""Verify public emails and draft Qwen sequences for the bundled contacts."""
from datetime import datetime

from core.logbook import get_logger, setup_logging
from enrichment import llm_writer, verify
from enrichment.harvester import harvest_site
from qualifier import qualify
from storage import gate_store, store

setup_logging("prepare-initial-contacts")
log = get_logger(__name__)


def main() -> int:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    counts = {"verified": 0, "rejected": 0, "drafted": 0, "failed": 0}
    with store.connect() as conn:
        contacts = store.initial_contacts(conn)
        for contact in contacts:
            if not contact["email"]:
                continue
            status = verify.verify_email(contact["email"])
            store.set_manual_email_status(conn, contact["place_key"], status, now)
            if status != "valid":
                counts["rejected"] += 1
                log.info("Skipped %s: email check returned %s", contact["name"], status)
                continue
            lead = store.lead_row(conn, contact["place_key"])
            result = qualify.qualify(lead)
            store.save_qualification(conn, contact["place_key"], result, now)
            counts["verified"] += 1
            if result.qualify_status != "qualified":
                log.info("No email draft for %s: lead score is below the send threshold",
                         contact["name"])
                continue
            website = lead.get("website") or ""
            if not website:
                counts["failed"] += 1
                log.info("No website for %s; evidence-grounded draft blocked", lead["name"])
                continue
            harvested = harvest_site(contact["place_key"], website)
            if not harvested.page_text:
                counts["failed"] += 1
                log.info("No readable website text for %s; draft blocked", lead["name"])
                continue
            gate_store.save_website_text(conn, contact["place_key"], harvested.page_text)
            lead = store.lead_row(conn, contact["place_key"])
            draft = llm_writer.compose_emails(lead, harvested.page_text)
            if not draft:
                counts["failed"] += 1
                continue
            store.save_llm_emails(conn, contact["place_key"], draft, now)
            counts["drafted"] += 1
    log.info("Initial list preparation: %d MX-verified, %d rejected or unknown, "
             "%d Qwen drafts ready, %d draft failures.",
             counts["verified"], counts["rejected"], counts["drafted"], counts["failed"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
