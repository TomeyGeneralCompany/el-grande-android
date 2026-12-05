"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import argparse
from datetime import datetime

from core.logbook import get_logger, setup_logging
from qualifier.qualify import qualify
from storage import store

log = get_logger(__name__)


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Score and qualify saved local prospects")
    parser.add_argument("query", nargs="?", default=None)
    parser.add_argument("--force", action="store_true", help="Re-score already qualified leads")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--source", dest="discovery_source", default=None)
    return parser.parse_args(argv)


def run_qualifier(conn, query=None, force: bool = False, limit: int | None = None,
                  discovery_source=None) -> dict[str, int]:
    targets = store.leads_for_qualification(
        conn, query=query, force=force, limit=limit, discovery_source=discovery_source
    )
    now = datetime.now().isoformat(timespec="seconds")
    counts: dict[str, int] = {"qualified": 0, "low_priority": 0, "skip": 0}
    for row in targets:
        verdict = qualify(row)
        store.save_qualification(conn, row["place_key"], verdict, now)
        counts[verdict.qualify_status] = counts.get(verdict.qualify_status, 0) + 1
    log.info("Qualified %d prospect(s): %s", len(targets), counts)
    return counts


def main(argv=None) -> int:
    args = _parse_args(argv)
    setup_logging("qualify")
    conn = store.connect()
    try:
        run_qualifier(
            conn, query=args.query, force=args.force,
            limit=args.limit, discovery_source=args.discovery_source,
        )
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
