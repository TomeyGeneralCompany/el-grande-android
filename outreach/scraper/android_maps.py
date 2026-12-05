"""Native Android WebView Google Maps scraper bridge for El Grande.

Drives Android's built-in Chromium WebView via `AndroidWebViewScraper.kt` (Chaquopy)
so Android runs the full Google Maps discovery scraper (both manual Lead Discovery
and automatic Autopilot discovery) without requiring desktop Playwright.
"""

from __future__ import annotations

from datetime import datetime
import json
from typing import Any

from core import events
from core.ids import place_key_from_url
from core.logbook import get_logger
from core.models import Lead
from scraper.extractor import _clean, _parse_open_state, _parse_rating, lead_passes
from storage import store

log = get_logger(__name__)

_BRIDGE_OVERRIDE: Any = None


def set_bridge_override(bridge: Any) -> None:
    """Allow unit tests to inject a mock Kotlin scraper bridge."""
    global _BRIDGE_OVERRIDE
    _BRIDGE_OVERRIDE = bridge


def _get_bridge():
    if _BRIDGE_OVERRIDE is not None:
        return _BRIDGE_OVERRIDE
    from com.tomeygeneral.elgrande import AndroidWebViewScraper

    return AndroidWebViewScraper


def is_android_scraper_available() -> bool:
    try:
        bridge = _get_bridge()
        return bool(bridge.isAvailable())
    except Exception:
        return False


def _card_to_lead(raw: dict[str, Any], query: str) -> Lead | None:
    if not isinstance(raw, dict):
        return None
    name = _clean(raw.get("name"))
    maps_url = _clean(raw.get("maps_url")) or ""
    if not name:
        return None
    rating, reviews = _parse_rating(raw.get("rating_blob"))
    phone = _clean(raw.get("phone_text")) or _clean(raw.get("phone"))
    phone_id = str(raw.get("phone_id") or "")
    if not phone and phone_id.startswith("phone:tel:"):
        phone = _clean(phone_id.split("phone:tel:", 1)[-1])
    key_source = maps_url or f"android-maps:{name}:{_clean(raw.get('address')) or query}"
    place_key = place_key_from_url(key_source) if maps_url else f"android-{abs(hash(key_source)) & 0xFFFFFFFF:08x}"
    return Lead(
        place_key=place_key,
        name=name,
        category=_clean(raw.get("category")),
        address=_clean(raw.get("address")),
        phone=phone,
        website=_clean(raw.get("website")),
        rating=rating,
        reviews=reviews,
        maps_url=maps_url or None,
        query=query,
        open_state=_parse_open_state(raw.get("open_label")),
    )


def scrape_place_android(
    conn,
    url: str,
    run_leads: list,
    *,
    filters: dict | None = None,
    vertical: str | None = None,
) -> str:
    """Scrape a single Google Maps business URL using Android's Chromium WebView."""
    opts = filters or {}
    bridge = _get_bridge()
    raw_json = str(bridge.scrapeMapsPlace(str(url or "").strip()) or "{}")
    data = json.loads(raw_json)
    outcome = str(data.get("outcome") or "empty")
    if outcome == "blocked":
        return "blocked"
    card = data.get("listing")
    if not isinstance(card, dict):
        return outcome
    lead = _card_to_lead(card, url)
    if lead and lead_passes(
        lead,
        min_rating=opts.get("min_rating"),
        require_website=bool(opts.get("require_website")),
        skip_closed=bool(opts.get("skip_closed")),
    ):
        now = datetime.now().isoformat(timespec="seconds")
        store.save_lead(conn, lead, now, vertical=vertical)
        run_leads.append(lead)
        events.emit(events.LEAD, {"name": lead.name, "website": lead.website, "phone": lead.phone})
        log.info("Saved %s | phone=%s | website=%s", lead.name, lead.phone or "-", lead.website or "-")
    return "ok"


def scrape_query_android(
    conn,
    query: str,
    run_leads: list,
    *,
    limit: int = 30,
    filters: dict | None = None,
    vertical: str | None = None,
) -> str:
    """Run one Google Maps search query using Android's built-in Chromium WebView."""
    opts = filters or {}
    bridge = _get_bridge()
    max_items = max(1, int(limit))
    log.info("Android Chromium WebView scraping Google Maps for %r (limit=%d)...", query, max_items)
    raw_json = str(bridge.scrapeMapsQuery(str(query or "").strip(), max_items) or "{}")
    data = json.loads(raw_json)
    outcome = str(data.get("outcome") or "empty")
    listings = data.get("listings") or []
    for card in listings[:max_items]:
        lead = _card_to_lead(card, query)
        if not lead:
            continue
        if not lead_passes(
            lead,
            min_rating=opts.get("min_rating"),
            require_website=bool(opts.get("require_website")),
            skip_closed=bool(opts.get("skip_closed")),
        ):
            continue
        now = datetime.now().isoformat(timespec="seconds")
        store.save_lead(conn, lead, now, vertical=vertical)
        run_leads.append(lead)
        events.emit(events.LEAD, {"name": lead.name, "website": lead.website, "phone": lead.phone})
        log.info("Saved %s | phone=%s | website=%s", lead.name, lead.phone or "-", lead.website or "-")
    return outcome if outcome in ("ok", "empty", "blocked", "error") else "ok"


def discover_google_android(
    conn,
    queries: list[str],
    *,
    limit_per_query: int,
    now: str,
) -> list[dict]:
    """Autopilot Google Maps discovery on Android using the built-in Chromium WebView."""
    from main import rate_gate

    if not is_android_scraper_available():
        ended = datetime.now().isoformat(timespec="seconds")
        store.record_discovery_run(
            conn,
            source="google_maps",
            query="; ".join(queries),
            started_at=now,
            ended_at=ended,
            outcome="skipped",
            detail="Android WebView scraper not initialized",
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
            results.append({
                "source": "google_maps",
                "query": query,
                "outcome": "rate_limited",
                "found": 0,
                "new": 0,
                "merged": 0,
                "with_website": 0,
            })
            break

        before_total = int(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] or 0)
        run_leads: list = []
        outcome = "ok"
        detail = ""
        try:
            outcome = scrape_query_android(
                conn,
                query,
                run_leads,
                limit=limit_per_query,
                filters={"skip_closed": True},
                vertical="local",
            )
        except Exception as exc:
            outcome = "error"
            detail = f"{type(exc).__name__}: {exc}"
            log.warning("Android Google Maps query %r failed: %s", query, detail)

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
