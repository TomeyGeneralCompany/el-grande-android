"""Load the user-provided initial contact CSV into the local lead database."""
import os

from core.logbook import get_logger, setup_logging
from storage import store

log = get_logger(__name__)


def main() -> int:
    filename = os.environ.get("OUTLEAD_SEED_CSV", "")
    if not filename or not os.path.isfile(filename):
        log.info("No bundled contact list is installed; skipping contact import.")
        return 0
    setup_logging("initial-contact-import")
    with store.connect() as conn:
        count = store.seed_contact_file(conn, filename, "manistee-v1")
    log.info("Loaded %d initial Manistee County prospects.", count)
    return count


if __name__ == "__main__":
    main()
