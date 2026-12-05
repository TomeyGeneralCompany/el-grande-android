"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import argparse
from datetime import datetime
import random
import sys
import time

from config import IDENTITY_IS_PLACEHOLDER, SEQUENCE
from core.logbook import get_logger, setup_logging
from sequencer import inbox, mailer, sequence, templates
from storage import campaigns, store

log = get_logger(__name__)


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="El Grande sequenced email outreach runner")
    parser.add_argument("--live", action="store_true", help="Send real emails (default is dry-run preview)")
    parser.add_argument("--query", default=None, help="Limit to leads from one search query")
    parser.add_argument("--campaign", default=None, help="Send only for one campaign query")
    parser.add_argument("--vertical", default=None, help="Send only for one channel/vertical tag")
    parser.add_argument("--count", type=int, default=None, help="Maximum emails to send in this pass")
    parser.add_argument("--order", choices=("oldest", "latest", "score"), default="oldest")
    parser.add_argument("--latest", action="store_true", help="Newest prospects first")
    parser.add_argument("--skip-replies", action="store_true", help="Skip IMAP reply scan")
    parser.add_argument("--follow-ups-only", action="store_true", help="Send only follow-up steps (>0)")
    return parser.parse_args(argv)


def _resolve_dry_run(live_flag: bool) -> int:
    """Return -1 when allowed to proceed, or exit code 2 when live safety gate blocks."""
    if not live_flag:
        return -1
    if SEQUENCE.get("dry_run", True):
        log.error("Live sending blocked: SEQUENCE['dry_run'] is enabled.")
        return 2
    if IDENTITY_IS_PLACEHOLDER:
        log.error("Live sending blocked: replace placeholder sender identity in Settings first.")
        return 2
    return -1


def enqueue_new_leads(conn, query=None, limit=None, now: str | None = None,
                      vertical=None) -> int:
    """Enroll controller-passed, qualified prospects into active email sequences."""
    ts = now or datetime.now().isoformat(timespec="seconds")
    ready = store.leads_ready_for_outreach(conn, query=query, vertical=vertical)
    if limit is not None:
        ready = ready[:max(0, int(limit))]
    enrolled = 0
    for row in ready:
        store.enqueue_sequence(conn, row["place_key"], row.get("service_fit") or "email_outreach", ts)
        enrolled += 1
    return enrolled


def check_replies(conn, now: str) -> dict[str, int]:
    """Poll IMAP INBOX and pause/suppress leads that replied, bounced, or opted out."""
    active = store.active_sequence_emails(conn)
    if not active:
        return {"replied": 0, "unsubscribed": 0, "bounced": 0, "ooo": 0}
    email_to_keys: dict[str, list[str]] = {}
    for place_key, addr in active:
        if addr:
            email_to_keys.setdefault(addr.lower(), []).append(place_key)

    found = inbox.fetch_replies(
        set(email_to_keys.keys()),
        since_days=int(SEQUENCE.get("reply_check_window_days", 30)),
    )
    counts = {"replied": 0, "unsubscribed": 0, "bounced": 0, "ooo": 0}
    for addr, kind in found.items():
        keys = email_to_keys.get(addr, [])
        if kind == "unsubscribe":
            store.add_suppression(conn, addr, "unsubscribe_reply", now)
            for k in keys:
                store.stop_sequence(conn, k, "unsubscribed", now)
            counts["unsubscribed"] += len(keys)
        elif kind == "bounce":
            store.add_suppression(conn, addr, "bounced", now)
            for k in keys:
                store.stop_sequence(conn, k, "bounced", now)
            counts["bounced"] += len(keys)
        elif kind == "reply":
            for k in keys:
                conn.execute(
                    "UPDATE outreach_sequences SET status='replied', stop_reason='replied', updated_at=? WHERE place_key=?",
                    (now, k),
                )
            conn.commit()
            counts["replied"] += len(keys)
        elif kind == "ooo":
            counts["ooo"] += len(keys)
    return counts


def send_one_step(conn, row: dict, dry_run: bool, now: str) -> str:
    """Deliver (or dry-run) one scheduled sequence step for a single prospect."""
    place_key = row["place_key"]
    to_email = str(row.get("email") or "").strip()
    step = int(row.get("current_step") or 0)
    suppressed = store.is_suppressed(conn, to_email)

    ok, reason = sequence.checklist(to_email, suppressed)
    if not ok:
        if reason == "suppressed":
            store.stop_sequence(conn, place_key, "suppressed", now)
        return "skipped"

    rendered = templates.render_email(row.get("service_fit"), step, row)
    if rendered is None:
        return "skipped"

    subject, plain_text, html_body = rendered
    result = mailer.send_email(
        to_email, subject, plain_text, dry_run=dry_run, html_body=html_body
    )

    if dry_run:
        return "dry_run"

    store.log_send(
        conn, place_key, step, to_email, subject,
        result.status, 0, now, error=result.error,
    )

    if result.status == "sent":
        plan = sequence.plan_step(step, row.get("first_sent_at"), now)
        if plan.completed:
            store.complete_sequence(conn, place_key, now)
        else:
            store.advance_sequence(conn, place_key, plan.next_step, plan.next_send_at, now)
        return "sent"

    if result.status == "retry_later":
        return "retry_later"

    store.stop_sequence(conn, place_key, "send_failed", now)
    return "failed"


def send_due(conn, dry_run: bool, now: str, vertical=None, count: int | None = None,
             latest: bool = False, campaign: str | None = None, order: str = "oldest",
             follow_ups_only: bool = False) -> dict[str, int]:
    """Process due sequence steps up to the daily send cap."""
    sequence.set_delays(campaigns.step_delays(conn))
    today = now[:10]
    daily_cap = int(SEQUENCE.get("daily_send_cap", 20))
    already_sent = store.sent_today_count(conn, today)
    remaining_cap = max(0, daily_cap - already_sent)
    if not dry_run and remaining_cap <= 0:
        log.info("Daily send cap reached (%d/%d).", already_sent, daily_cap)
        return {"sent": 0, "dry_run": 0, "skipped": 0, "failed": 0, "retry_later": 0}

    effective_limit = remaining_cap if not dry_run else (count or daily_cap)
    if count is not None:
        effective_limit = min(effective_limit, max(0, int(count)))

    due = store.due_sequences(
        conn, now, vertical=vertical, latest=(latest or order == "latest"),
        limit=effective_limit * 3, campaign=campaign, order=order,
    )
    if follow_ups_only:
        due = [r for r in due if int(r.get("current_step") or 0) > 0]

    stats = {"sent": 0, "dry_run": 0, "skipped": 0, "failed": 0, "retry_later": 0}
    lo, hi = SEQUENCE.get("between_sends_s", (8.0, 20.0))

    for row in due:
        if (stats["sent"] + stats["dry_run"]) >= effective_limit:
            break
        outcome = send_one_step(conn, row, dry_run=dry_run, now=now)
        stats[outcome] = stats.get(outcome, 0) + 1
        if outcome == "sent" and (stats["sent"] < effective_limit):
            time.sleep(random.uniform(lo, hi))
    return stats


def main(argv=None) -> int:
    args = _parse_args(argv)
    setup_logging("outreach-live" if args.live else "outreach-dry")
    gate_code = _resolve_dry_run(args.live)
    if gate_code != -1:
        return gate_code

    now = datetime.now().isoformat(timespec="seconds")
    conn = store.connect()
    try:
        if not args.skip_replies:
            reply_counts = check_replies(conn, now)
            log.info("Reply scan complete: %s", reply_counts)
        enrolled = enqueue_new_leads(conn, query=args.query or args.campaign, now=now, vertical=args.vertical)
        if enrolled:
            log.info("Enrolled %d controller-passed prospect(s) into sequences.", enrolled)
        stats = send_due(
            conn,
            dry_run=(not args.live),
            now=now,
            vertical=args.vertical,
            count=args.count,
            latest=args.latest,
            campaign=args.campaign,
            order=args.order,
            follow_ups_only=args.follow_ups_only,
        )
        log.info("Outreach pass complete: %s", stats)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
