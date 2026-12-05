"""Daily / on-empty business discovery from Chamber of Commerce + Google listings.

Compiles a deduplicated master list of businesses and their company websites
into SQLite (`leads`) and keeps a running log (`discovery_runs`). The 15-minute
autopilot then walks down that compiled list, scanning each business's website
for published contact emails (even when Google or Chamber listings omit them),
qualifying, drafting with Qwen, and sending — without re-running discovery on
every tick.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
import re

from config import DISCOVERY, OUTREACH_IDENTITY, SEQUENCE
from core.logbook import get_logger
from storage import store

log = get_logger(__name__)

_GOOGLE_CURSOR_KEY = "google_discovery_cursor_v1"
_DEFAULT_LOCATION = "Manistee County, Michigan"

_DEFAULT_CATEGORY_TEMPLATES = (
    "auto repair shops in {location}",
    "welding and metal fabrication in {location}",
    "construction contractors in {location}",
    "excavating and landscaping in {location}",
    "industrial and manufacturing in {location}",
    "warehouses and storage in {location}",
    "marinas and marine services in {location}",
    "local businesses in {location}",
)

_GOOGLE_PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
_GOOGLE_PLACES_FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,"
    "places.nationalPhoneNumber,places.websiteUri,"
    "places.primaryTypeDisplayName,places.rating,"
    "places.userRatingCount,places.googleMapsUri"
)


def _active_location() -> str:
    return (
        os.environ.get("OUTREACH_LOCATION")
        or OUTREACH_IDENTITY.get("location")
        or _DEFAULT_LOCATION
    ).strip() or _DEFAULT_LOCATION


def build_google_queries() -> list[str]:
    """Return configured custom queries or a wide local set for the business area."""
    raw_env = os.environ.get("OUTREACH_DISCOVERY_QUERIES", "")
    custom = [part.strip() for part in re.split(r"[;\n]+", raw_env) if part.strip()]
    if custom:
        return custom
    if DISCOVERY.get("custom_queries"):
        return list(DISCOVERY["custom_queries"])
    location = _active_location()
    return [tpl.format(location=location) for tpl in _DEFAULT_CATEGORY_TEMPLATES]


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def _google_cursor_get(conn) -> int:
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (_GOOGLE_CURSOR_KEY,)
    ).fetchone()
    if not row:
        return 0
    try:
        return max(0, int(json.loads(row[0]).get("offset", 0)))
    except (ValueError, TypeError, json.JSONDecodeError):
        return 0


def _google_cursor_set(conn, offset: int) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
        (_GOOGLE_CURSOR_KEY, json.dumps({"offset": max(0, int(offset))})),
    )
    conn.commit()


def should_run_discovery(conn, *, now: str | None = None,
                         interval_hours: int | None = None,
                         empty_cooldown_hours: int | None = None) -> tuple[bool, str]:
    """Decide whether discovery should run on this tick.

    Runs ONLY:
      - on first run (never discovered yet),
      - once per `interval_hours` (default 24h), OR
      - when the pending compiled list runs out (0 leads left to scan/draft),
        subject to `empty_cooldown_hours` (default 2h) so exhausted areas don't
        hammer external sources every 15 minutes.
    """
    enabled_env = os.environ.get("OUTREACH_DISCOVERY_ENABLED")
    if enabled_env is not None:
        if enabled_env.strip() == "0":
            return False, "disabled"
    elif not DISCOVERY.get("enabled", True):
        return False, "disabled"

    now_dt = _parse_iso(now) or datetime.now()
    cooldown_h = int(SEQUENCE.get("draft_retry_cooldown_hours", 6))
    retry_cutoff = (now_dt - timedelta(hours=cooldown_h)).isoformat(timespec="seconds")
    pending = store.count_pending_autoprepare(conn, retry_cutoff_iso=retry_cutoff)

    last = store.last_discovery_run(conn)
    if not last:
        return True, "initial_discovery"

    last_dt = _parse_iso(last.get("ended_at"))
    if last_dt is None:
        return True, "initial_discovery"

    age_hours = max(0.0, (now_dt - last_dt).total_seconds() / 3600.0)
    daily_limit = int(
        interval_hours if interval_hours is not None
        else DISCOVERY.get("interval_hours", 24)
    )
    if age_hours >= daily_limit:
        return True, "daily_refresh"

    empty_limit = int(
        empty_cooldown_hours if empty_cooldown_hours is not None
        else DISCOVERY.get("empty_cooldown_hours", 2)
    )
    if pending == 0 and age_hours >= empty_limit:
        return True, "queue_empty"

    return False, f"list_ready ({pending} pending, last discovery {age_hours:.1f}h ago)"


def _discover_google_via_places_api(conn, query: str, api_key: str, *,
                                    limit: int, now: str) -> dict:
    """Query Google Places API (New) Text Search to log businesses & websites."""
    import httpx

    started = now
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": _GOOGLE_PLACES_FIELD_MASK,
    }
    body = {"textQuery": query, "pageSize": min(20, max(1, int(limit)))}
    inserted = merged = with_website = found = 0
    page_token = None

    with httpx.Client(timeout=20.0) as client:
        while found < limit:
            payload = dict(body)
            if page_token:
                payload["pageToken"] = page_token
            resp = client.post(_GOOGLE_PLACES_TEXT_SEARCH_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            places = data.get("places") or []
            if not places:
                break
            for place in places:
                if found >= limit:
                    break
                display = place.get("displayName") or {}
                name = str(display.get("text") or "").strip()
                if not name:
                    continue
                website = str(place.get("websiteUri") or "").strip()
                primary_type = place.get("primaryTypeDisplayName") or {}
                item = {
                    "place_key": str(place.get("id") or "").strip(),
                    "name": name,
                    "category": str(primary_type.get("text") or "Local business").strip(),
                    "address": str(place.get("formattedAddress") or "").strip(),
                    "phone": str(place.get("nationalPhoneNumber") or "").strip(),
                    "website": website,
                    "rating": place.get("rating"),
                    "reviews": place.get("userRatingCount"),
                    "maps_url": str(place.get("googleMapsUri") or "").strip(),
                    "source_url": str(place.get("googleMapsUri") or "").strip(),
                }
                _, is_new = store.record_directory_lead(
                    conn,
                    item,
                    source="Google Listings",
                    now=now,
                    location_verified=True,
                    query_label=query,
                    place_key_prefix="google-places",
                )
                found += 1
                inserted += int(is_new)
                merged += int(not is_new)
                with_website += int(bool(website))
            page_token = data.get("nextPageToken")
            if not page_token:
                break

    ended = datetime.now().isoformat(timespec="seconds")
    store.record_discovery_run(
        conn,
        source="google_places",
        query=query,
        started_at=started,
        ended_at=ended,
        found_count=found,
        new_count=inserted,
        merged_count=merged,
        with_website_count=with_website,
        outcome="ok",
    )
    return {
        "source": "google_places",
        "query": query,
        "found": found,
        "new": inserted,
        "merged": merged,
        "with_website": with_website,
        "outcome": "ok",
    }


def _discover_google_via_playwright(conn, queries: list[str], *,
                                    limit_per_query: int, now: str) -> list[dict]:
    """Run headless Google Maps scraping via Android WebView or desktop Playwright."""
    if os.environ.get("EL_GRANDE_ANDROID") == "1":
        from scraper.android_maps import discover_google_android
        return discover_google_android(conn, queries, limit_per_query=limit_per_query, now=now)
    try:
        from core.browser import maps_session
        from core.reliability import BlockDetected
        from main import rate_gate, scrape_query
    except Exception as exc:
        log.info(
            "Google Maps browser scraper unavailable (%s); configure GOOGLE_PLACES_API_KEY "
            "or install Playwright to include Google listings alongside the Chamber directory.",
            type(exc).__name__,
        )
        ended = datetime.now().isoformat(timespec="seconds")
        store.record_discovery_run(
            conn,
            source="google_maps",
            query="; ".join(queries),
            started_at=now,
            ended_at=ended,
            outcome="skipped",
            detail=f"Playwright unavailable ({type(exc).__name__})",
        )
        return [{
            "source": "google_maps",
            "query": "; ".join(queries),
            "found": 0,
            "new": 0,
            "merged": 0,
            "with_website": 0,
            "outcome": "skipped",
        }]

    results = []
    with maps_session(warm=True, headless=True) as page:
        for query in queries:
            started = datetime.now().isoformat(timespec="seconds")
            gate_msg = rate_gate(conn)
            if gate_msg:
                log.info("Google Maps rate gate: %s", gate_msg)
                store.record_discovery_run(
                    conn,
                    source="google_maps",
                    query=query,
                    started_at=started,
                    ended_at=datetime.now().isoformat(timespec="seconds"),
                    outcome="rate_limited",
                    detail=gate_msg,
                )
                results.append({"source": "google_maps", "query": query, "outcome": "rate_limited",
                                "found": 0, "new": 0, "merged": 0, "with_website": 0})
                break

            before_total = int(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] or 0)
            run_leads = []
            outcome = "ok"
            detail = ""
            try:
                outcome = scrape_query(
                    page, conn, query, run_leads,
                    limit=limit_per_query,
                    filters={"skip_closed": True},
                    vertical="local",
                    want_reviews=False,
                )
            except BlockDetected as exc:
                outcome = "blocked"
                detail = str(exc)
                log.warning("Google Maps blocked during %r: %s", query, exc)
            except Exception as exc:
                outcome = "error"
                detail = f"{type(exc).__name__}: {exc}"
                log.warning("Google Maps query %r failed: %s", query, detail)

            after_total = int(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] or 0)
            new_count = max(0, after_total - before_total)
            found_count = len(run_leads)
            merged_count = max(0, found_count - new_count)
            with_website = sum(1 for lead in run_leads if getattr(lead, "website", None))
            ended = datetime.now().isoformat(timespec="seconds")
            store.record_run(conn, query, started, ended, found_count, outcome)
            store.record_discovery_run(
                conn,
                source="google_maps",
                query=query,
                started_at=started,
                ended_at=ended,
                found_count=found_count,
                new_count=new_count,
                merged_count=merged_count,
                with_website_count=with_website,
                outcome=outcome,
                detail=detail,
            )
            results.append({
                "source": "google_maps",
                "query": query,
                "found": found_count,
                "new": new_count,
                "merged": merged_count,
                "with_website": with_website,
                "outcome": outcome,
            })
            if outcome == "blocked":
                break
    return results


def discover_google_listings(conn, *, now: str | None = None,
                             max_queries: int | None = None,
                             limit_per_query: int | None = None) -> list[dict]:
    """Rotate through local Google business searches, logging websites & deduplicating."""
    now = now or datetime.now().isoformat(timespec="seconds")
    all_queries = build_google_queries()
    if not all_queries:
        return []

    batch_n = int(
        max_queries if max_queries is not None
        else DISCOVERY.get("google_queries_per_cycle", 2)
    )
    per_query = int(
        limit_per_query if limit_per_query is not None
        else DISCOVERY.get("google_limit_per_query", 30)
    )
    cursor = _google_cursor_get(conn) % len(all_queries)
    selected = [all_queries[(cursor + i) % len(all_queries)] for i in range(min(batch_n, len(all_queries)))]
    next_cursor = (cursor + len(selected)) % len(all_queries)

    api_key = str(os.environ.get("GOOGLE_PLACES_API_KEY") or "").strip()
    results = []
    if api_key:
        for query in selected:
            try:
                results.append(
                    _discover_google_via_places_api(
                        conn, query, api_key, limit=per_query, now=now
                    )
                )
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"
                log.warning("Google Places query %r failed: %s", query, detail)
                store.record_discovery_run(
                    conn,
                    source="google_places",
                    query=query,
                    started_at=now,
                    ended_at=datetime.now().isoformat(timespec="seconds"),
                    outcome="error",
                    detail=detail,
                )
                results.append({
                    "source": "google_places", "query": query, "outcome": "error",
                    "found": 0, "new": 0, "merged": 0, "with_website": 0,
                })
    else:
        results = _discover_google_via_playwright(
            conn, selected, limit_per_query=per_query, now=now
        )

    _google_cursor_set(conn, next_cursor)
    return results


def discover_chamber(conn, *, now: str | None = None,
                     profile_limit: int | None = None) -> dict:
    """Compile Manistee Chamber of Commerce listings & websites into SQLite."""
    import discover_manistee_businesses as chamber

    started = now or datetime.now().isoformat(timespec="seconds")
    limit = int(
        profile_limit if profile_limit is not None
        else DISCOVERY.get("chamber_batch_limit", 100)
    )
    try:
        res = chamber.discover_chamber_listings(conn, profile_limit=limit, now=started)
        ended = datetime.now().isoformat(timespec="seconds")
        outcome = "ok" if res.get("ok") else "empty"
        store.record_discovery_run(
            conn,
            source="chamber",
            query="Manistee Area Chamber of Commerce",
            started_at=started,
            ended_at=ended,
            found_count=res.get("found", 0),
            new_count=res.get("new", 0),
            merged_count=res.get("merged", 0),
            with_website_count=res.get("with_website", 0),
            outcome=outcome,
            detail=f"offset={res.get('next_offset', 0)}/{res.get('total_directory', 0)}",
        )
        return {"source": "chamber", "outcome": outcome, **res}
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        log.warning("Chamber directory discovery failed: %s", detail)
        store.record_discovery_run(
            conn,
            source="chamber",
            query="Manistee Area Chamber of Commerce",
            started_at=started,
            ended_at=datetime.now().isoformat(timespec="seconds"),
            outcome="error",
            detail=detail,
        )
        return {
            "source": "chamber", "outcome": "error", "found": 0,
            "new": 0, "merged": 0, "with_website": 0,
        }


def run_discovery_if_needed(conn, *, force: bool = False,
                            now: str | None = None) -> dict:
    """Run Chamber + Google discovery once a day or when the pending queue runs dry."""
    now_iso = now or datetime.now().isoformat(timespec="seconds")
    if not force:
        due, reason = should_run_discovery(conn, now=now_iso)
        if not due:
            log.info("Autopilot discovery skipped: %s.", reason)
            return {
                "ran": False, "reason": reason, "new": 0, "merged": 0,
                "with_website": 0, "runs": [],
            }
    else:
        reason = "forced"

    log.info("Autopilot discovery triggered (%s): compiling Chamber + Google lists...", reason)
    runs: list[dict] = []

    chamber_env = os.environ.get("OUTREACH_CHAMBER_ENABLED")
    run_chamber = (
        chamber_env.strip() != "0"
        if chamber_env is not None
        else DISCOVERY.get("chamber_enabled", True)
    )
    if run_chamber:
        runs.append(discover_chamber(conn, now=now_iso))

    runs.extend(discover_google_listings(conn, now=now_iso))

    total_new = sum(int(r.get("new", 0)) for r in runs)
    total_merged = sum(int(r.get("merged", 0)) for r in runs)
    total_web = sum(int(r.get("with_website", 0)) for r in runs)
    log.info(
        "Autopilot discovery finished (%s): %d new businesses, %d already-logged merged, "
        "%d with websites ready for email scanning.",
        reason, total_new, total_merged, total_web,
    )
    return {
        "ran": True,
        "reason": reason,
        "new": total_new,
        "merged": total_merged,
        "with_website": total_web,
        "runs": runs,
    }
