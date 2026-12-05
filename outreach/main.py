"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved.

Google Maps local business discovery runner for El Grande.
"""

from __future__ import annotations

import argparse
import os
from datetime import datetime

from config import RATE
from core import events
from core.browser import maps_session
from core.ids import place_key_from_url
from core.logbook import get_logger, setup_logging
from core.models import Listing
from core.reliability import BlockDetected
from scraper.collector import collect_listings
from scraper.extractor import extract_lead, lead_passes
from scraper.search import run_search
from storage import store

log = get_logger(__name__)


def rate_gate(conn) -> str | None:
    """Return a human-readable pause reason when daily or cooldown limits apply."""
    today = datetime.now().strftime("%Y-%m-%d")
    daily_cap = int(RATE.get("daily_cap", 200))
    already = store.extracted_today(conn, today)
    if already >= daily_cap:
        return f"Daily discovery cap reached ({already}/{daily_cap})."

    cooldown_min = int(RATE.get("cooldown_min", 15))
    last_end = store.last_run_ended(conn)
    if last_end and cooldown_min > 0:
        try:
            elapsed = (datetime.now() - datetime.fromisoformat(last_end)).total_seconds()
            remaining = cooldown_min * 60 - elapsed
            if remaining > 0:
                return f"Cooldown active ({int(remaining // 60) + 1}m remaining)."
        except ValueError:
            pass
    return None


def scrape_query(
    page,
    conn,
    query: str,
    run_leads: list,
    *,
    limit: int = 30,
    filters: dict | None = None,
    vertical: str | None = None,
    want_reviews: bool = False,
) -> str:
    """Run one Maps search query, extract passing businesses, and persist them."""
    opts = filters or {}
    min_rating = opts.get("min_rating")
    require_website = bool(opts.get("require_website"))
    skip_closed = bool(opts.get("skip_closed"))

    result = run_search(page, query)
    if result.kind == "single":
        listings = [Listing(name=query, url=result.url, place_key=place_key_from_url(result.url))]
    elif result.kind == "list":
        listings = collect_listings(page, target=max(1, int(limit)))
    else:
        return "empty"

    now_enq = datetime.now().isoformat(timespec="seconds")
    store.enqueue(conn, query, listings, now_enq)

    for listing in listings[: max(1, int(limit))]:
        lead = extract_lead(page, listing, query, want_reviews=want_reviews)
        if not lead:
            store.mark_queue(conn, query, listing.place_key, "failed")
            continue
        if not lead_passes(
            lead,
            min_rating=min_rating,
            require_website=require_website,
            skip_closed=skip_closed,
        ):
            store.mark_queue(conn, query, listing.place_key, "done")
            continue
        now = datetime.now().isoformat(timespec="seconds")
        store.save_lead(conn, lead, now, vertical=vertical)
        store.mark_queue(conn, query, listing.place_key, "done")
        run_leads.append(lead)
        events.emit(events.LEAD, {"name": lead.name, "website": lead.website, "phone": lead.phone})
        log.info("Saved %s | phone=%s | website=%s", lead.name, lead.phone or "-", lead.website or "-")
    return "ok"


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="El Grande Google Maps local business search")
    parser.add_argument("query", nargs="?", default=None, help="Search phrase, e.g. 'welding in Manistee MI'")
    parser.add_argument("--url", default=None, help="Single Google Maps business URL")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--min-rating", type=float, default=None)
    parser.add_argument("--with-website", action="store_true")
    parser.add_argument("--skip-closed", action="store_true")
    parser.add_argument("--fields", default=None)
    parser.add_argument("--headless", action="store_true", default=True)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)
    setup_logging(args.query or "maps-search")
    if not args.query and not args.url:
        log.error("Provide a search query or --url.")
        return 2

    started = datetime.now().isoformat(timespec="seconds")
    conn = store.connect()
    run_leads: list = []
    outcome = "ok"
    try:
        if os.environ.get("EL_GRANDE_ANDROID") == "1":
            from scraper import android_maps
            filters = {
                "min_rating": args.min_rating,
                "require_website": args.with_website,
                "skip_closed": args.skip_closed,
            }
            if args.url:
                outcome = android_maps.scrape_place_android(
                    conn, args.url, run_leads, filters=filters
                )
            else:
                outcome = android_maps.scrape_query_android(
                    conn,
                    args.query.strip(),
                    run_leads,
                    limit=max(1, int(args.limit)),
                    filters=filters,
                )
        else:
            with maps_session(warm=True, headless=args.headless) as page:
                if args.url:
                    listing = Listing(name="Maps listing", url=args.url, place_key=place_key_from_url(args.url))
                    lead = extract_lead(page, listing, args.url)
                    if lead and lead_passes(
                        lead,
                        min_rating=args.min_rating,
                        require_website=args.with_website,
                        skip_closed=args.skip_closed,
                    ):
                        now = datetime.now().isoformat(timespec="seconds")
                        store.save_lead(conn, lead, now)
                        run_leads.append(lead)
                        events.emit(events.LEAD, {"name": lead.name, "website": lead.website, "phone": lead.phone})
                else:
                    outcome = scrape_query(
                        page,
                        conn,
                        args.query.strip(),
                        run_leads,
                        limit=max(1, int(args.limit)),
                        filters={
                            "min_rating": args.min_rating,
                            "require_website": args.with_website,
                            "skip_closed": args.skip_closed,
                        },
                    )
    except BlockDetected as exc:
        outcome = "blocked"
        log.warning("%s", exc)
    except ImportError:
        outcome = "playwright_missing"
        log.error("Playwright is not installed. Use Chamber discovery, CSV import, or Google Places API.")
        return 1
    finally:
        ended = datetime.now().isoformat(timespec="seconds")
        store.record_run(conn, args.query or args.url or "", started, ended, len(run_leads), outcome)
        conn.close()

    log.info("Search finished: %d business(es) logged.", len(run_leads))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
