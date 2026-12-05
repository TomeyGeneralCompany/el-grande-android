"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from datetime import datetime
import os
import threading
import time

from flask import Blueprint, jsonify, request
import httpx

from config import LLM, SEQUENCE
from core.logbook import get_logger
from storage import campaigns, store

log = get_logger(__name__)
bp = Blueprint("outreach_api", __name__)

_MAX_STEPS = 3
_reoon_cache = {"at": 0.0, "credits": None, "busy": False}
_reoon_lock = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@bp.route("/api/outreach/campaigns")
def api_campaigns():
    with store.connect() as conn:
        return jsonify(campaigns.campaigns(conn, _now()))


@bp.route("/api/outreach/campaign-leads")
def api_campaign_leads():
    query = str(request.args.get("query") or "").strip()
    if not query:
        return jsonify({"error": "query parameter is required"}), 400
    with store.connect() as conn:
        return jsonify(campaigns.campaign_leads(conn, query))


@bp.route("/api/lead/<place_key>")
def api_lead_detail(place_key: str):
    with store.connect() as conn:
        info = campaigns.lead_detail(conn, place_key)
    if info is None:
        return jsonify({"error": "Prospect not found"}), 404
    return jsonify(info)


@bp.route("/api/lead/<place_key>/stop", methods=["POST"])
def api_lead_stop(place_key: str):
    with store.connect() as conn:
        store.stop_sequence(conn, place_key, "stopped_manually", _now())
    return jsonify({"ok": True})


@bp.route("/api/lead/<place_key>/suppress", methods=["POST"])
def api_lead_suppress(place_key: str):
    with store.connect() as conn:
        lead = store.lead_row(conn, place_key)
        if not lead or not lead.get("email"):
            return jsonify({"error": "Prospect has no email address"}), 400
        now = _now()
        store.add_suppression(conn, lead["email"], "manual", now)
        store.stop_sequence(conn, place_key, "suppressed", now)
    return jsonify({"ok": True})


@bp.route("/api/outreach/attention")
def api_attention():
    with store.connect() as conn:
        return jsonify(campaigns.attention(conn))


@bp.route("/api/sequence-config", methods=["GET", "POST"])
def api_sequence_config():
    with store.connect() as conn:
        if request.method == "GET":
            return jsonify({"delays": campaigns.step_delays(conn), "max_steps": _MAX_STEPS})
        data = request.get_json(force=True, silent=True) or {}
        delays = data.get("delays")
        if (
            not isinstance(delays, list)
            or not (1 <= len(delays) <= _MAX_STEPS)
            or delays[0] != 0
            or not all(isinstance(d, int) and 0 <= d <= 60 for d in delays)
            or delays != sorted(delays)
        ):
            return jsonify({"error": "Use 1 to 3 ascending day offsets starting at 0 (max 60)."}), 400
        campaigns.save_step_delays(conn, delays)
        return jsonify({"ok": True, "delays": delays})


def _refresh_reoon_async():
    key = str(os.environ.get("REOON_API_KEY") or "").strip()
    credits = None
    if key:
        try:
            r = httpx.get(
                "https://emailverifier.reoon.com/api/v1/check-account-balance/",
                params={"key": key},
                timeout=8.0,
            )
            if r.status_code == 200:
                payload = r.json()
                credits = int(payload.get("remaining_daily_credits", 0)) + int(
                    payload.get("remaining_instant_credits", 0)
                )
        except (httpx.HTTPError, ValueError):
            credits = None
    with _reoon_lock:
        _reoon_cache.update(at=time.time(), credits=credits, busy=False)


def _cached_reoon_credits():
    with _reoon_lock:
        if (time.time() - _reoon_cache["at"] > 300) and not _reoon_cache["busy"]:
            _reoon_cache["busy"] = True
            threading.Thread(target=_refresh_reoon_async, daemon=True).start()
        return _reoon_cache["credits"]


@bp.route("/api/outreach/health")
def api_health():
    return jsonify({
        "llm_model": LLM["model"],
        "qwen_controller_set": len(os.environ.get("EL_GRANDE_CONTROLLER_TOKEN", "")) >= 32,
        "reoon_credits": _cached_reoon_credits(),
        "dry_run": SEQUENCE["dry_run"],
    })
