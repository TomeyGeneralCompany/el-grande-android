"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved.

SQLite persistence layer for El Grande prospect records, discovery runs,
email sequences, send logs, suppressions, and Power Dialer call history.
"""

from __future__ import annotations

import csv
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3

from config import DB_PATH, EXPORTS_DIR, SEQUENCE
from core.logbook import get_logger
from core.models import Listing

log = get_logger(__name__)

_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS leads (
    place_key TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    address TEXT,
    phone TEXT,
    website TEXT,
    rating REAL,
    reviews INTEGER,
    maps_url TEXT,
    query TEXT,
    status TEXT DEFAULT 'extracted',
    first_seen TEXT,
    last_seen TEXT
);
CREATE TABLE IF NOT EXISTS queue (
    query TEXT,
    place_key TEXT,
    name TEXT,
    url TEXT,
    status TEXT DEFAULT 'pending',
    enqueued_at TEXT,
    PRIMARY KEY (query, place_key)
);
CREATE TABLE IF NOT EXISTS run_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT,
    started_at TEXT,
    ended_at TEXT,
    extracted INTEGER,
    outcome TEXT
);
CREATE TABLE IF NOT EXISTS suppressions (
    email TEXT PRIMARY KEY,
    reason TEXT,
    added_at TEXT
);
CREATE TABLE IF NOT EXISTS outreach_sequences (
    place_key TEXT PRIMARY KEY,
    service_fit TEXT,
    current_step INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active',
    stop_reason TEXT,
    next_send_at TEXT,
    started_at TEXT,
    first_sent_at TEXT,
    last_sent_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS outreach_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    place_key TEXT,
    step INTEGER,
    email TEXT,
    subject TEXT,
    sent_at TEXT,
    status TEXT,
    dry_run INTEGER DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS discovery_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    query TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    found_count INTEGER DEFAULT 0,
    new_count INTEGER DEFAULT 0,
    merged_count INTEGER DEFAULT 0,
    with_website_count INTEGER DEFAULT 0,
    outcome TEXT NOT NULL DEFAULT 'ok',
    detail TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS call_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    place_key TEXT NOT NULL,
    business_name TEXT DEFAULT '',
    to_number TEXT NOT NULL,
    from_number TEXT NOT NULL,
    agent_number TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'prospect_first',
    provider TEXT NOT NULL DEFAULT 'twilio',
    call_sid TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    disposition TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    duration_s INTEGER DEFAULT 0,
    callback_at TEXT DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT DEFAULT '',
    error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS call_suppressions (
    phone_norm TEXT PRIMARY KEY,
    place_key TEXT DEFAULT '',
    reason TEXT NOT NULL,
    added_at TEXT NOT NULL
);
"""

_SOCIAL_COLUMNS = ("facebook", "instagram", "linkedin", "youtube", "tiktok", "twitter")
_LOCATION_COLUMNS = ("open_state", "hours", "price_level", "plus_code")
_SCORE_COLUMNS = ("quality_score", "service_fit", "fit_reason", "qualify_status")

_EXPORT_COLUMNS = [
    "name", "category", "phone", "website_phones", "website",
    "email", "email_status", "all_emails",
    *_SOCIAL_COLUMNS,
    "address", "rating", "reviews", "reviews_text",
    *_LOCATION_COLUMNS,
    *_SCORE_COLUMNS,
    "query", "maps_url",
]

_LEAD_EXTRA_COLUMNS: tuple[tuple[str, str], ...] = (
    ("email", "TEXT"),
    ("all_emails", "TEXT"),
    ("email_source", "TEXT"),
    ("facebook", "TEXT"),
    ("instagram", "TEXT"),
    ("linkedin", "TEXT"),
    ("youtube", "TEXT"),
    ("tiktok", "TEXT"),
    ("twitter", "TEXT"),
    ("website_phones", "TEXT"),
    ("open_state", "TEXT"),
    ("hours", "TEXT"),
    ("price_level", "TEXT"),
    ("plus_code", "TEXT"),
    ("email_status", "TEXT"),
    ("quality_score", "INTEGER"),
    ("service_fit", "TEXT"),
    ("fit_reason", "TEXT"),
    ("qualify_status", "TEXT"),
    ("vertical", "TEXT"),
    ("personal_line", "TEXT"),
    ("llm_emails", "TEXT"),
    ("business_research_json", "TEXT"),
    ("business_research_at", "TEXT"),
    ("email_gate_status", "TEXT"),
    ("reviews_text", "TEXT"),
    ("website_text", "TEXT"),
    ("gate_status", "TEXT"),
    ("drop_reason", "TEXT"),
    ("door", "INTEGER"),
    ("tier", "TEXT"),
    ("priority_score", "INTEGER"),
    ("problem_type", "TEXT"),
    ("problem_summary", "TEXT"),
    ("gap", "TEXT"),
    ("offer", "TEXT"),
    ("evidence_count", "INTEGER"),
    ("quality_ratio", "REAL"),
    ("praise_point", "TEXT"),
    ("quotes", "TEXT"),
    ("judge_verdict", "TEXT"),
    ("gated_at", "TEXT"),
    ("discovery_source", "TEXT"),
    ("discovery_url", "TEXT"),
    ("discovered_at", "TEXT"),
    ("location_verified", "INTEGER"),
    ("last_called_at", "TEXT"),
    ("last_call_disposition", "TEXT"),
    ("call_count", "INTEGER"),
    ("call_notes", "TEXT"),
    ("callback_at", "TEXT"),
    ("do_not_call", "INTEGER"),
)

FIELD_GROUPS: dict[str, list[str]] = {
    "basics": ["name", "category", "address"],
    "phone_website": ["phone", "website"],
    "ratings": ["rating", "reviews"],
    "hours_price": list(_LOCATION_COLUMNS),
    "emails": ["email", "email_status", "all_emails"],
    "socials": list(_SOCIAL_COLUMNS),
    "website_phones": ["website_phones"],
    "reviews_text": ["reviews_text"],
}
ENRICH_GROUPS: set[str] = {"emails", "socials", "website_phones"}


def _rows_to_dicts(cursor: sqlite3.Cursor) -> list[dict]:
    names = [col[0] for col in (cursor.description or ())]
    return [dict(zip(names, values)) for values in cursor.fetchall()]


def _row_to_dict(cursor: sqlite3.Cursor) -> dict | None:
    record = cursor.fetchone()
    if record is None:
        return None
    names = [col[0] for col in (cursor.description or ())]
    return dict(zip(names, record))


def groups_from_arg(spec: str | None) -> list[str]:
    if not spec:
        return list(FIELD_GROUPS.keys())
    selected = [token.strip() for token in spec.split(",") if token.strip() in FIELD_GROUPS]
    if "basics" not in selected:
        selected.insert(0, "basics")
    return selected or list(FIELD_GROUPS.keys())


def columns_for_groups(groups) -> list[str]:
    included = {"name"}
    for key in groups:
        included.update(FIELD_GROUPS.get(key, ()))
    ordered = [col for col in _EXPORT_COLUMNS if col in included]
    for required in ("query", "maps_url"):
        if required not in ordered:
            ordered.append(required)
    return ordered


def wants_enrichment(groups) -> bool:
    return any(g in ENRICH_GROUPS for g in groups)


def connect(path=None) -> sqlite3.Connection:
    target = str(path or DB_PATH)
    conn = sqlite3.connect(target)
    conn.executescript(_TABLE_DDL)
    conn.commit()
    migrate(conn)
    return conn


def migrate(conn) -> None:
    existing = {info[1] for info in conn.execute("PRAGMA table_info(leads)").fetchall()}
    for col_name, col_type in _LEAD_EXTRA_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE leads ADD COLUMN {col_name} {col_type}")
            log.debug("added leads column %s (%s)", col_name, col_type)
    conn.execute(
        "UPDATE leads SET email_gate_status = 'blocked' "
        "WHERE llm_emails IS NOT NULL AND email_gate_status IS NULL"
    )
    conn.commit()


def seed_contact_file(conn, filename: str, source_key: str) -> int:
    """Import one bundled CSV once, preserving edits to contacts already present."""
    import re
    from pathlib import Path

    marker = f"seed:{source_key}"
    if conn.execute("SELECT 1 FROM settings WHERE key = ?", (marker,)).fetchone():
        return 0
    inserted = 0
    with Path(filename).open(newline="", encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            name = (row.get("name") or "").strip()
            if not name:
                continue
            key = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            place_key = f"manistee-initial:{key}"
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            cur = conn.execute(
                """INSERT OR IGNORE INTO leads
                   (place_key,name,category,address,phone,website,email,email_status,
                    query,vertical,fit_reason,website_text,status,first_seen,last_seen)
                   VALUES (?,?,?,?,?,?,?,'unknown',?,'local',?,?, 'extracted',?,?)""",
                (place_key, name, row.get("category") or "Local prospect",
                 row.get("address") or "", row.get("phone") or "",
                 row.get("website") or "", row.get("email") or "",
                 "Manistee County initial contacts",
                 row.get("work_to_pitch") or "",
                 "Publicly listed contact details from the initial list. "
                 "Potential service fit noted in that list: "
                 + (row.get("work_to_pitch") or "not specified"),
                 now, now),
            )
            inserted += cur.rowcount
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?)",
                 (marker, json.dumps({"inserted": inserted})))
    conn.commit()
    return inserted


def initial_contacts(conn) -> list[dict]:
    """Return bundled and directory-discovered Manistee contacts."""
    cur = conn.execute(
        """SELECT place_key,name,category,address,phone,email,email_status,fit_reason,
                  website,discovery_source,discovery_url,location_verified
           FROM leads
           WHERE place_key LIKE 'manistee-initial:%' OR discovery_source IS NOT NULL
           ORDER BY name""")
    cols = [column[0] for column in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


_GENERIC_WEBSITE_HOSTS = frozenset({
    "facebook.com", "m.facebook.com", "instagram.com", "linkedin.com",
    "yelp.com", "google.com", "maps.google.com", "linktr.ee", "twitter.com",
    "x.com", "tiktok.com", "youtube.com", "yellowpages.com", "bbb.org",
})


def _norm_business_name(value: str | None) -> str:
    import unicodedata
    folded = unicodedata.normalize("NFKD", str(value or "")).encode(
        "ascii", "ignore"
    ).decode().lower()
    return re.sub(r"[^a-z0-9]+", "", folded)


def _norm_website_host(url: str | None) -> str:
    from urllib.parse import urlsplit
    raw = str(url or "").strip()
    if not raw:
        return ""
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw
    try:
        host = (urlsplit(raw).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""
    if not host or host in _GENERIC_WEBSITE_HOSTS or any(
        host.endswith("." + generic) for generic in _GENERIC_WEBSITE_HOSTS
    ):
        return ""
    return host


def _norm_phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) >= 10 else ""


def find_existing_lead(conn, *, place_key: str = "", name: str = "",
                       phone: str = "", website: str = "") -> str | None:
    """Cross-source deduplication across Chamber, Google listings, and CSVs.

    Matches an existing lead by exact place_key, normalized company website
    domain, normalized business name, or 10-digit phone number so a business
    is never duplicated or contacted twice across sources.
    """
    if place_key:
        exact = conn.execute(
            "SELECT place_key FROM leads WHERE place_key = ?", (place_key,)
        ).fetchone()
        if exact:
            return exact[0]

    target_host = _norm_website_host(website)
    target_name = _norm_business_name(name)
    target_phone = _norm_phone(phone)
    if not (target_host or target_name or target_phone):
        return None

    rows = conn.execute(
        "SELECT place_key, name, phone, website FROM leads"
    ).fetchall()
    if target_host:
        for row_pk, _rname, _rphone, rweb in rows:
            if rweb and _norm_website_host(rweb) == target_host:
                return row_pk
    if target_name:
        for row_pk, rname, _rphone, _rweb in rows:
            if rname and _norm_business_name(rname) == target_name:
                return row_pk
    if target_phone:
        for row_pk, _rname, rphone, _rweb in rows:
            if rphone and _norm_phone(rphone) == target_phone:
                return row_pk
    return None


def record_directory_lead(conn, item: dict, source: str, now: str,
                          location_verified: bool,
                          *, query_label: str = "Manistee public directory",
                          place_key_prefix: str = "manistee-directory") -> tuple[str, bool]:
    """Persist one discovered business (Chamber or Google) and merge duplicates."""
    import hashlib

    name = (item.get("name") or "").strip()
    if not name:
        return "", False
    website = (item.get("website") or "").strip()
    if website and not website.lower().startswith(("http://", "https://")):
        website = "https://" + website
    phone = (item.get("phone") or "").strip()
    explicit_key = (item.get("place_key") or "").strip()

    existing_key = find_existing_lead(
        conn, place_key=explicit_key, name=name, phone=phone, website=website
    )
    if existing_key:
        trusted_location = location_verified or existing_key.startswith("manistee-initial:")
        conn.execute(
            """UPDATE leads SET
                 category=COALESCE(NULLIF(category,''), ?),
                 address=COALESCE(NULLIF(address,''), ?),
                 phone=COALESCE(NULLIF(phone,''), ?),
                 website=COALESCE(NULLIF(website,''), ?),
                 rating=COALESCE(rating, ?),
                 reviews=COALESCE(reviews, ?),
                 maps_url=COALESCE(NULLIF(maps_url,''), ?),
                 discovery_source=COALESCE(NULLIF(discovery_source,''), ?),
                 discovery_url=COALESCE(NULLIF(discovery_url,''), ?),
                 discovered_at=COALESCE(NULLIF(discovered_at,''), ?),
                 location_verified=MAX(COALESCE(location_verified,0),?),
                 last_seen=?
               WHERE place_key=?""",
            (item.get("category"), item.get("address"), phone or None,
             website or None, item.get("rating"), item.get("reviews"),
             item.get("maps_url") or "", source, item.get("source_url") or "",
             now, int(trusted_location), now, existing_key),
        )
        conn.commit()
        return existing_key, False

    if explicit_key:
        place_key = explicit_key
    else:
        name_key = _norm_business_name(name)
        addr_key = _norm_business_name(item.get("address"))
        phone_key = _norm_phone(phone)
        signature = "|".join((name_key, addr_key, phone_key))
        suffix = hashlib.sha256(signature.encode()).hexdigest()[:20]
        place_key = f"{place_key_prefix}:{suffix}"

    conn.execute(
        """INSERT OR IGNORE INTO leads
           (place_key,name,category,address,phone,website,rating,reviews,maps_url,
            query,vertical,status,first_seen,last_seen,discovery_source,
            discovery_url,discovered_at,location_verified)
           VALUES (?,?,?,?,?,?,?,?,?,?, 'local',
                   'extracted',?,?,?,?,?,?)""",
        (place_key, name, item.get("category"), item.get("address"),
         phone or None, website or None, item.get("rating"), item.get("reviews"),
         item.get("maps_url") or "", query_label, now, now, source,
         item.get("source_url") or "", now, int(location_verified)),
    )
    conn.commit()
    return place_key, conn.execute(
        "SELECT changes()"
    ).fetchone()[0] == 1



def import_prospects_csv(conn, csv_text: str, source_label: str = "CSV import",
                         now: str = "") -> dict:
    """Import operator-supplied prospect rows from CSV text into local SQLite."""
    import csv
    import hashlib
    import io
    from datetime import datetime, timezone

    if not now:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValueError("CSV must include a header row (e.g. name, website, email, phone, category, address).")

    def pick(row: dict, *keys: str) -> str:
        lowered = {str(k or "").strip().lower().replace(" ", "_"): str(v or "").strip()
                   for k, v in row.items()}
        for k in keys:
            if lowered.get(k):
                return lowered[k]
        return ""

    inserted = updated = skipped = 0
    for idx, raw_row in enumerate(reader):
        if idx >= 2000:
            break
        name = pick(raw_row, "name", "business_name", "business", "company")[:180]
        if not name:
            skipped += 1
            continue
        website = pick(raw_row, "website", "url", "site")[:300]
        if website and not website.lower().startswith(("http://", "https://")):
            website = "https://" + website
        email = pick(raw_row, "email", "public_email", "contact_email")[:254]
        phone = pick(raw_row, "phone", "phone_number", "tel")[:40]
        category = pick(raw_row, "category", "type", "industry")[:120] or "Local business"
        address = pick(raw_row, "address", "city", "location", "area")[:240]
        notes = pick(raw_row, "notes", "fit_reason", "work_to_pitch", "description")[:500]
        sig = "|".join((name.lower(), website.lower(), email.lower()))
        place_key = "csv-import:" + hashlib.sha256(sig.encode("utf-8")).hexdigest()[:20]
        matched_key = find_existing_lead(
            conn, place_key=place_key, name=name, phone=phone, website=website
        )
        if matched_key:
            conn.execute(
                """UPDATE leads SET
                     category=COALESCE(NULLIF(?,''), category),
                     address=COALESCE(NULLIF(?,''), address),
                     phone=COALESCE(NULLIF(?,''), phone),
                     website=COALESCE(NULLIF(?,''), website),
                     email=COALESCE(NULLIF(?,''), email),
                     fit_reason=COALESCE(NULLIF(?,''), fit_reason),
                     discovery_source=COALESCE(NULLIF(discovery_source,''), ?),
                     location_verified=1, last_seen=?
                   WHERE place_key=?""",
                (category, address, phone, website, email, notes, source_label, now, matched_key),
            )
            updated += 1
        else:
            conn.execute(
                """INSERT INTO leads
                   (place_key,name,category,address,phone,website,email,email_status,
                    maps_url,query,vertical,fit_reason,status,first_seen,last_seen,
                    discovery_source,location_verified)
                   VALUES (?,?,?,?,?,?,?,'unknown','',?, 'local',?,'extracted',?,?,?,1)""",
                (place_key, name, category, address, phone, website, email,
                 source_label, notes, now, now, source_label),
            )
            inserted += 1
    conn.commit()
    return {"inserted": inserted, "updated": updated, "skipped": skipped}


def set_manual_email_status(conn, place_key: str, status: str, now: str) -> None:
    """Save the syntax-and-MX result for a user-supplied email address."""
    conn.execute(
        "UPDATE leads SET email_status=?, status='enriched', last_seen=? WHERE place_key=?",
        (status, now, place_key))
    conn.commit()



def save_lead(conn, lead, now: str, vertical=None) -> bool:
    """Upsert a discovered prospect record; returns True when newly inserted."""
    payload = asdict(lead)
    reviews_blob = json.dumps(payload.get("reviews_text")) if payload.get("reviews_text") else None
    matched_key = find_existing_lead(
        conn,
        place_key=lead.place_key,
        name=payload.get("name") or "",
        phone=payload.get("phone") or "",
        website=payload.get("website") or "",
    )
    if matched_key is not None:
        conn.execute(
            """UPDATE leads
               SET last_seen = ?,
                   vertical = COALESCE(NULLIF(vertical, ''), ?),
                   category = COALESCE(NULLIF(category, ''), ?),
                   address = COALESCE(NULLIF(address, ''), ?),
                   phone = COALESCE(NULLIF(phone, ''), ?),
                   website = COALESCE(NULLIF(website, ''), ?),
                   rating = COALESCE(rating, ?),
                   reviews = COALESCE(reviews, ?),
                   maps_url = COALESCE(NULLIF(maps_url, ''), ?),
                   discovery_source = COALESCE(NULLIF(discovery_source, ''), 'Google Maps'),
                   discovered_at = COALESCE(NULLIF(discovered_at, ''), ?)
               WHERE place_key = ?""",
            (
                now,
                vertical or "",
                payload.get("category"),
                payload.get("address"),
                payload.get("phone"),
                payload.get("website"),
                payload.get("rating"),
                payload.get("reviews"),
                payload.get("maps_url"),
                now,
                matched_key,
            ),
        )
        if reviews_blob:
            conn.execute(
                "UPDATE leads SET reviews_text = ? WHERE place_key = ?",
                (reviews_blob, matched_key),
            )
        conn.commit()
        log.debug("merged duplicate lead %r into %s", lead.name, matched_key)
        return False

    conn.execute(
        """INSERT INTO leads (
               place_key, name, category, address, phone, website,
               rating, reviews, maps_url, query, vertical,
               open_state, hours, price_level, plus_code, reviews_text,
               status, first_seen, last_seen,
               discovery_source, discovery_url, discovered_at, location_verified
           ) VALUES (
               ?, ?, ?, ?, ?, ?,
               ?, ?, ?, ?, ?,
               ?, ?, ?, ?, ?,
               'extracted', ?, ?,
               'Google Maps', ?, ?, 1
           )""",
        (
            payload["place_key"],
            payload["name"],
            payload["category"],
            payload["address"],
            payload["phone"],
            payload["website"],
            payload["rating"],
            payload["reviews"],
            payload["maps_url"],
            payload["query"],
            vertical,
            payload["open_state"],
            payload["hours"],
            payload["price_level"],
            payload["plus_code"],
            reviews_blob,
            now,
            now,
            payload.get("maps_url") or "",
            now,
        ),
    )
    conn.commit()
    return True


def leads_needing_email(conn, query=None, limit=None, discovery_source=None) -> list:
    clauses = ["website IS NOT NULL", "website != ''", "status = 'extracted'"]
    args: list = []
    if query:
        clauses.append("query = ?")
        args.append(query)
    if discovery_source:
        clauses.append("discovery_source = ?")
        args.append(discovery_source)
    statement = (
        "SELECT place_key, name, website, category, query, rating, reviews, "
        "reviews_text, fit_reason, address FROM leads WHERE "
        + " AND ".join(clauses)
        + " ORDER BY reviews DESC"
    )
    if limit:
        statement += " LIMIT ?"
        args.append(limit)
    return conn.execute(statement, args).fetchall()


def save_enrichment(
    conn,
    place_key,
    email,
    all_emails,
    source,
    status,
    socials,
    phones,
    email_status,
    now,
) -> None:
    social_map = socials or {}
    joined_emails = ", ".join(all_emails) if all_emails else None
    joined_phones = ", ".join(phones) if phones else None
    conn.execute(
        """UPDATE leads
           SET email = ?, email_status = ?, all_emails = ?, email_source = ?,
               status = ?, facebook = ?, instagram = ?, linkedin = ?,
               youtube = ?, tiktok = ?, twitter = ?, website_phones = ?,
               last_seen = ?
           WHERE place_key = ?""",
        (
            email,
            email_status,
            joined_emails,
            source,
            status,
            social_map.get("facebook"),
            social_map.get("instagram"),
            social_map.get("linkedin"),
            social_map.get("youtube"),
            social_map.get("tiktok"),
            social_map.get("twitter"),
            joined_phones,
            now,
            place_key,
        ),
    )
    conn.commit()


def save_llm_emails(conn, place_key, emails_json, now) -> None:
    try:
        draft_obj = json.loads(emails_json)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Generated email payload must be valid JSON") from exc
    prospect = lead_row(conn, place_key)
    if not prospect:
        raise ValueError("Cannot save email draft for missing prospect")
    from enrichment.llm_writer import validate_saved_draft

    if not validate_saved_draft(prospect, draft_obj, prospect.get("website_text") or ""):
        raise ValueError("Draft did not satisfy deterministic verification gates")
    research_blob = json.dumps(draft_obj.get("business_research") or {}, ensure_ascii=False)
    conn.execute(
        """UPDATE leads
           SET llm_emails = ?, business_research_json = ?,
               business_research_at = ?, email_gate_status = 'passed',
               last_seen = ?
           WHERE place_key = ?""",
        (emails_json, research_blob, now, now, place_key),
    )
    conn.commit()


def leads_missing_emails_copy(conn) -> list:
    cursor = conn.execute(
        """SELECT place_key, name, category, query, rating, reviews, website, reviews_text
           FROM leads
           WHERE email IS NOT NULL AND email != ''
             AND email_status = 'valid'
             AND COALESCE(email_gate_status, 'blocked') != 'passed'
             AND website IS NOT NULL AND website != ''"""
    )
    return _rows_to_dicts(cursor)


def leads_needing_autoprepare(conn, *, limit: int = 3,
                              retry_cutoff_iso: str = "") -> list[dict]:
    """Prospects with a website that still need verification, qualification,
    or a controller-approved Qwen draft before automatic outreach can send.

    Fresh leads (never attempted) always run ahead of earlier draft failures,
    and failed drafts wait until `retry_cutoff_iso` so one broken site never
    blocks the queue.
    """
    sql = """
        SELECT l.* FROM leads l
        LEFT JOIN outreach_sequences s ON s.place_key = l.place_key
        LEFT JOIN suppressions sup
               ON l.email IS NOT NULL AND l.email != ''
              AND sup.email = LOWER(l.email)
        WHERE l.website IS NOT NULL AND l.website != ''
          AND COALESCE(l.email_gate_status, 'blocked') != 'passed'
          AND COALESCE(l.status, 'extracted') NOT IN ('site_dead', 'no_email')
          AND COALESCE(l.email_status, '') != 'invalid'
          AND COALESCE(l.qualify_status, '') != 'skip'
          AND COALESCE(l.location_verified, 1) = 1
          AND s.place_key IS NULL
          AND sup.email IS NULL
          AND (
              COALESCE(l.email_gate_status, '') != 'draft_failed'
              OR l.business_research_at IS NULL
              OR l.business_research_at <= ?
          )
        ORDER BY
            CASE WHEN l.business_research_at IS NULL THEN 0 ELSE 1 END ASC,
            COALESCE(l.business_research_at, '') ASC,
            COALESCE(l.reviews, 0) DESC,
            COALESCE(l.first_seen, '') ASC
        LIMIT ?
    """
    cur = conn.execute(sql, (retry_cutoff_iso, max(1, int(limit))))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def save_site_contacts(conn, place_key: str, socials: dict | None,
                       phones: list[str] | None, now: str) -> None:
    """Fill in discovered socials/phones without overwriting an existing email."""
    socials = socials or {}
    phone_text = ", ".join(phones) if phones else None
    conn.execute(
        """UPDATE leads SET
               facebook = COALESCE(NULLIF(facebook, ''), ?),
               instagram = COALESCE(NULLIF(instagram, ''), ?),
               linkedin = COALESCE(NULLIF(linkedin, ''), ?),
               youtube = COALESCE(NULLIF(youtube, ''), ?),
               tiktok = COALESCE(NULLIF(tiktok, ''), ?),
               twitter = COALESCE(NULLIF(twitter, ''), ?),
               website_phones = COALESCE(NULLIF(website_phones, ''), ?),
               last_seen = ?
           WHERE place_key = ?""",
        (socials.get("facebook"), socials.get("instagram"),
         socials.get("linkedin"), socials.get("youtube"),
         socials.get("tiktok"), socials.get("twitter"),
         phone_text, now, place_key),
    )
    conn.commit()


def mark_draft_failed(conn, place_key: str, now: str) -> None:
    """Record a draft failure timestamp so the autopilot rotates to fresh leads."""
    conn.execute(
        """UPDATE leads SET email_gate_status = 'draft_failed',
               business_research_at = ?, last_seen = ?
           WHERE place_key = ?""",
        (now, now, place_key),
    )
    conn.commit()


def count_pending_autoprepare(conn, *, retry_cutoff_iso: str = "") -> int:
    """Count compiled prospects with websites still waiting to be scanned/drafted."""
    row = conn.execute(
        """SELECT COUNT(*) FROM leads l
           LEFT JOIN outreach_sequences s ON s.place_key = l.place_key
           LEFT JOIN suppressions sup
                  ON l.email IS NOT NULL AND l.email != ''
                 AND sup.email = LOWER(l.email)
           WHERE l.website IS NOT NULL AND l.website != ''
             AND COALESCE(l.email_gate_status, 'blocked') != 'passed'
             AND COALESCE(l.status, 'extracted') NOT IN ('site_dead', 'no_email')
             AND COALESCE(l.email_status, '') != 'invalid'
             AND COALESCE(l.qualify_status, '') != 'skip'
             AND COALESCE(l.location_verified, 1) = 1
             AND s.place_key IS NULL
             AND sup.email IS NULL
             AND (
                 COALESCE(l.email_gate_status, '') != 'draft_failed'
                 OR l.business_research_at IS NULL
                 OR l.business_research_at <= ?
             )""",
        (retry_cutoff_iso,),
    ).fetchone()
    return int(row[0] or 0)


def record_discovery_run(conn, *, source: str, query: str, started_at: str,
                         ended_at: str, found_count: int = 0, new_count: int = 0,
                         merged_count: int = 0, with_website_count: int = 0,
                         outcome: str = "ok", detail: str = "") -> None:
    """Append one discovery scan record to the running audit log."""
    conn.execute(
        """INSERT INTO discovery_runs
               (source, query, started_at, ended_at, found_count, new_count,
                merged_count, with_website_count, outcome, detail)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (source, query, started_at, ended_at, int(found_count), int(new_count),
         int(merged_count), int(with_website_count), outcome, detail[:500]),
    )
    conn.commit()


def last_discovery_run(conn) -> dict | None:
    """Return the most recent completed discovery run record, if any."""
    cur = conn.execute(
        """SELECT id, source, query, started_at, ended_at, found_count, new_count,
                  merged_count, with_website_count, outcome, detail
           FROM discovery_runs
           ORDER BY ended_at DESC, id DESC LIMIT 1"""
    )
    row = cur.fetchone()
    if not row:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def recent_discovery_runs(conn, limit: int = 12) -> list[dict]:
    """Return recent discovery log entries newest-first."""
    cur = conn.execute(
        """SELECT id, source, query, started_at, ended_at, found_count, new_count,
                  merged_count, with_website_count, outcome, detail
           FROM discovery_runs
           ORDER BY ended_at DESC, id DESC LIMIT ?""",
        (max(1, int(limit)),),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def prospect_pipeline_summary(conn) -> dict:
    """High-level running log totals for the Prospects page."""
    count = lambda sql: int(conn.execute(sql).fetchone()[0] or 0)
    last = last_discovery_run(conn)
    return {
        "total_businesses": count("SELECT COUNT(*) FROM leads"),
        "with_website": count("SELECT COUNT(*) FROM leads WHERE website IS NOT NULL AND website != ''"),
        "valid_emails": count("SELECT COUNT(*) FROM leads WHERE email_status = 'valid'"),
        "drafted": count("SELECT COUNT(*) FROM leads WHERE email_gate_status = 'passed'"),
        "contacted": count("SELECT COUNT(*) FROM outreach_sequences"),
        "pending_scan": count_pending_autoprepare(conn),
        "last_discovery_at": last["ended_at"] if last else "",
        "last_discovery_source": last["source"] if last else "",
    }


# ------------------------------------------------------ lead qualifier ----


def leads_for_qualification(
    conn,
    query=None,
    force=False,
    limit=None,
    discovery_source=None,
) -> list:
    filters: list[str] = []
    args: list = []
    if query:
        filters.append("query = ?")
        args.append(query)
    if discovery_source:
        filters.append("discovery_source = ?")
        args.append(discovery_source)
    if not force:
        filters.append("qualify_status IS NULL")
    statement = "SELECT * FROM leads"
    if filters:
        statement += " WHERE " + " AND ".join(filters)
    statement += " ORDER BY reviews DESC"
    if limit:
        statement += " LIMIT ?"
        args.append(limit)
    return _rows_to_dicts(conn.execute(statement, args))


def save_qualification(conn, place_key, qualification, now) -> None:
    conn.execute(
        """UPDATE leads
           SET quality_score = ?, service_fit = ?, fit_reason = ?,
               qualify_status = ?, last_seen = ?
           WHERE place_key = ?""",
        (
            qualification.quality_score,
            qualification.service_fit,
            qualification.fit_reason,
            qualification.qualify_status,
            now,
            place_key,
        ),
    )
    conn.commit()


def qualified_leads(conn, service_fit=None, query=None) -> list:
    clauses = ["qualify_status = 'qualified'"]
    args: list = []
    if service_fit:
        clauses.append("service_fit = ?")
        args.append(service_fit)
    if query:
        clauses.append("query = ?")
        args.append(query)
    statement = (
        "SELECT * FROM leads WHERE "
        + " AND ".join(clauses)
        + " ORDER BY quality_score DESC"
    )
    return _rows_to_dicts(conn.execute(statement, args))


def add_suppression(conn, email, reason, now) -> None:
    cleaned = str(email or "").strip().lower()
    if not cleaned:
        return
    conn.execute(
        "INSERT OR REPLACE INTO suppressions (email, reason, added_at) VALUES (?, ?, ?)",
        (cleaned, reason, now),
    )
    conn.commit()


def is_suppressed(conn, email) -> bool:
    cleaned = str(email or "").strip().lower()
    if not cleaned:
        return True
    hit = conn.execute(
        "SELECT 1 FROM suppressions WHERE email = ? LIMIT 1",
        (cleaned,),
    ).fetchone()
    return hit is not None


def leads_ready_for_outreach(conn, query=None, vertical=None) -> list:
    clauses = [
        "l.qualify_status = 'qualified'",
        "l.email IS NOT NULL",
        "l.email != ''",
        "l.email_status = 'valid'",
        "l.email_gate_status = 'passed'",
        "l.llm_emails IS NOT NULL",
        "l.llm_emails != ''",
        "COALESCE(l.location_verified, 1) = 1",
        "s.place_key IS NULL",
        "sup.email IS NULL",
    ]
    args: list = []
    if query:
        clauses.append("l.query = ?")
        args.append(query)
    if vertical:
        clauses.append("l.vertical = ?")
        args.append(vertical)
    statement = (
        "SELECT l.* FROM leads l "
        "LEFT JOIN outreach_sequences s ON s.place_key = l.place_key "
        "LEFT JOIN suppressions sup ON sup.email = LOWER(l.email) "
        "WHERE " + " AND ".join(clauses)
    )
    return _rows_to_dicts(conn.execute(statement, args))


def enqueue_sequence(conn, place_key, service_fit, now) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO outreach_sequences
           (place_key, service_fit, current_step, status, next_send_at, started_at, updated_at)
           VALUES (?, ?, 0, 'active', ?, ?, ?)""",
        (place_key, service_fit, now, now, now),
    )
    conn.commit()


def lead_row(conn, place_key) -> dict | None:
    cursor = conn.execute("SELECT * FROM leads WHERE place_key = ?", (place_key,))
    return _row_to_dict(cursor)


def sequence_row(conn, place_key) -> dict | None:
    cursor = conn.execute(
        """SELECT s.place_key, s.service_fit, s.current_step, s.next_send_at,
                  s.first_sent_at, l.name, l.email, l.category, l.fit_reason,
                  l.website, l.llm_emails, l.email_gate_status, l.website_text
           FROM outreach_sequences s
           INNER JOIN leads l ON l.place_key = s.place_key
           WHERE s.place_key = ?""",
        (place_key,),
    )
    return _row_to_dict(cursor)


def due_sequences(
    conn,
    now,
    vertical=None,
    latest=False,
    limit=None,
    query=None,
    order=None,
) -> list:
    clauses = ["s.status = 'active'", "s.next_send_at <= ?"]
    args: list = [now]
    if vertical:
        clauses.append("s.service_fit = ?")
        args.append(vertical)
    if query:
        clauses.append("l.query = ?")
        args.append(query)
    sort_mode = "latest" if latest else order
    sort_sql = {
        "latest": "s.started_at DESC",
        "score": "l.quality_score DESC",
    }.get(sort_mode, "s.next_send_at ASC")
    statement = (
        "SELECT s.place_key, s.service_fit, s.current_step, s.next_send_at, "
        "s.first_sent_at, s.started_at, l.name, l.email, l.category, "
        "l.fit_reason, l.website, l.llm_emails, l.email_gate_status, l.website_text "
        "FROM outreach_sequences s "
        "INNER JOIN leads l ON l.place_key = s.place_key "
        "WHERE " + " AND ".join(clauses) + f" ORDER BY {sort_sql}"
    )
    if limit:
        statement += " LIMIT ?"
        args.append(limit)
    return _rows_to_dicts(conn.execute(statement, args))


def vertical_counts(conn, now) -> list:
    cursor = conn.execute(
        """SELECT COALESCE(service_fit, '(untagged)') AS vertical,
                  COUNT(*) AS active,
                  SUM(CASE WHEN next_send_at <= ? THEN 1 ELSE 0 END) AS due_now
           FROM outreach_sequences
           WHERE status = 'active'
           GROUP BY vertical
           ORDER BY vertical ASC""",
        (now,),
    )
    return _rows_to_dicts(cursor)


def advance_sequence(
    conn,
    place_key,
    next_step,
    next_send_at,
    now,
    first_sent_at=None,
) -> None:
    conn.execute(
        """UPDATE outreach_sequences
           SET current_step = ?,
               next_send_at = ?,
               first_sent_at = COALESCE(first_sent_at, ?),
               last_sent_at = ?,
               updated_at = ?
           WHERE place_key = ?""",
        (next_step, next_send_at, first_sent_at, now, now, place_key),
    )
    conn.commit()


def sent_today_count(conn, day: str) -> int:
    record = conn.execute(
        """SELECT COUNT(*) FROM outreach_log
           WHERE status = 'sent' AND dry_run = 0 AND substr(sent_at, 1, 10) = ?""",
        (day,),
    ).fetchone()
    return int(record[0] or 0) if record else 0


def stop_sequence(conn, place_key, reason, now) -> None:
    final_state = "replied" if reason == "replied" else "stopped"
    conn.execute(
        """UPDATE outreach_sequences
           SET status = ?, stop_reason = ?, updated_at = ?
           WHERE place_key = ?""",
        (final_state, reason, now, place_key),
    )
    conn.commit()


def complete_sequence(conn, place_key, now) -> None:
    conn.execute(
        """UPDATE outreach_sequences
           SET status = 'completed', updated_at = ?
           WHERE place_key = ?""",
        (now, place_key),
    )
    conn.commit()


def active_sequence_emails(conn) -> list:
    return conn.execute(
        """SELECT s.place_key, l.email
           FROM outreach_sequences s
           INNER JOIN leads l ON l.place_key = s.place_key
           WHERE s.status = 'active' AND l.email IS NOT NULL AND l.email != ''"""
    ).fetchall()


def log_send(
    conn,
    place_key,
    step,
    email,
    subject,
    status,
    dry_run,
    now,
    error=None,
) -> None:
    conn.execute(
        """INSERT INTO outreach_log
           (place_key, step, email, subject, sent_at, status, dry_run, error)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (place_key, step, email, subject, now, status, 1 if dry_run else 0, error),
    )
    conn.commit()


def outreach_stats(conn) -> dict:
    def _scalar(query_sql: str, params: tuple = ()) -> int:
        hit = conn.execute(query_sql, params).fetchone()
        return int(hit[0] or 0) if hit else 0

    day_str = datetime.now().strftime("%Y-%m-%d")
    fit_rows = conn.execute(
        """SELECT service_fit, COUNT(*)
           FROM leads
           WHERE qualify_status = 'qualified' AND service_fit IS NOT NULL
           GROUP BY service_fit"""
    ).fetchall()
    fit_counts = {str(name): int(total) for name, total in fit_rows}
    for default_key in ("web_development", "automation", "ai"):
        fit_counts.setdefault(default_key, 0)

    return {
        "total_leads": _scalar("SELECT COUNT(*) FROM leads"),
        "qualified": _scalar("SELECT COUNT(*) FROM leads WHERE qualify_status = 'qualified'"),
        "low_priority": _scalar("SELECT COUNT(*) FROM leads WHERE qualify_status = 'low_priority'"),
        "skipped": _scalar("SELECT COUNT(*) FROM leads WHERE qualify_status = 'skip'"),
        "active_sequences": _scalar("SELECT COUNT(*) FROM outreach_sequences WHERE status = 'active'"),
        "replied": _scalar("SELECT COUNT(*) FROM outreach_sequences WHERE status = 'replied'"),
        "completed": _scalar("SELECT COUNT(*) FROM outreach_sequences WHERE status = 'completed'"),
        "stopped": _scalar("SELECT COUNT(*) FROM outreach_sequences WHERE status = 'stopped'"),
        "suppressed": _scalar("SELECT COUNT(*) FROM suppressions"),
        "sent_today": sent_today_count(conn, day_str),
        "daily_cap": SEQUENCE["daily_send_cap"],
        "dry_run": SEQUENCE["dry_run"],
        "service_fit": fit_counts,
    }


def all_sequences(conn) -> list:
    cursor = conn.execute(
        """SELECT s.place_key, s.service_fit, s.current_step, s.status,
                  s.stop_reason, s.next_send_at, s.last_sent_at,
                  l.name, l.email, l.quality_score, l.category, l.query
           FROM outreach_sequences s
           INNER JOIN leads l ON l.place_key = s.place_key
           ORDER BY s.updated_at DESC"""
    )
    return _rows_to_dicts(cursor)


def clear_queue(conn, query: str) -> None:
    conn.execute("DELETE FROM queue WHERE query = ?", (query,))
    conn.commit()


def enqueue(conn, query: str, listings, now: str) -> None:
    rows = [(query, item.place_key, item.name, item.url, now) for item in listings]
    conn.executemany(
        """INSERT OR IGNORE INTO queue (query, place_key, name, url, status, enqueued_at)
           VALUES (?, ?, ?, ?, 'pending', ?)""",
        rows,
    )
    conn.commit()


def pending_items(conn, query: str) -> list:
    rows = conn.execute(
        "SELECT name, url, place_key FROM queue WHERE query = ? AND status = 'pending'",
        (query,),
    ).fetchall()
    return [Listing(name=name, url=url, place_key=pkey) for name, url, pkey in rows]


def mark_queue(conn, query: str, place_key: str, status: str) -> None:
    conn.execute(
        "UPDATE queue SET status = ? WHERE query = ? AND place_key = ?",
        (status, query, place_key),
    )
    conn.commit()


def record_run(conn, query, started_at, ended_at, extracted, outcome) -> None:
    conn.execute(
        """INSERT INTO run_log (query, started_at, ended_at, extracted, outcome)
           VALUES (?, ?, ?, ?, ?)""",
        (query, started_at, ended_at, extracted, outcome),
    )
    conn.commit()


def extracted_today(conn, day: str) -> int:
    hit = conn.execute(
        "SELECT COALESCE(SUM(extracted), 0) FROM run_log WHERE substr(started_at, 1, 10) = ?",
        (day,),
    ).fetchone()
    return int(hit[0] or 0) if hit else 0


def last_run_ended(conn) -> str | None:
    hit = conn.execute(
        "SELECT MAX(ended_at) FROM run_log WHERE ended_at IS NOT NULL"
    ).fetchone()
    return str(hit[0]) if hit and hit[0] else None


def _safe_slug(query: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(query or "").lower()).strip("-")[:50] or "leads"


class StreamCsv:
    """Line-buffered CSV writer that flushes every record immediately."""

    def __init__(self, path, columns):
        self.path = str(path)
        self._handle = open(self.path, "w", newline="", encoding="utf-8-sig")
        self._writer = csv.DictWriter(self._handle, fieldnames=list(columns), extrasaction="ignore")
        self._writer.writeheader()
        self._handle.flush()

    def write(self, row: dict) -> None:
        self._writer.writerow(row)
        self._handle.flush()

    def close(self) -> None:
        self._handle.close()


def open_stream(query: str, columns, kind: str = "leads") -> StreamCsv:
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = EXPORTS_DIR / f"{stamp}-{kind}-{_safe_slug(query)}.csv"
    return StreamCsv(target, columns)


def export_csv(leads, query: str) -> str:
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = EXPORTS_DIR / f"{stamp}-{_safe_slug(query)}.csv"
    with open(target, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=_EXPORT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for item in leads:
            writer.writerow(asdict(item))
    log.debug("exported %d leads to %s", len(leads), target)
    return str(target)


# ------------------------------------------------ power dialer & call log ----

CALL_DISPOSITIONS = frozenset({
    "interested",
    "booked",
    "callback",
    "voicemail",
    "no_answer",
    "busy",
    "wrong_number",
    "not_interested",
    "do_not_call",
})

TERMINAL_CALL_STATUSES = frozenset({
    "completed", "busy", "no-answer", "failed", "canceled",
})


def pick_lead_phone(row: dict) -> str:
    """Return the best phone string saved on a lead row."""
    primary = str(row.get("phone") or "").strip()
    if _norm_phone(primary):
        return primary
    raw_extra = str(row.get("website_phones") or "").strip()
    if raw_extra:
        for chunk in re.split(r"[,;\n|]+", raw_extra):
            candidate = chunk.strip()
            if _norm_phone(candidate):
                return candidate
    return ""


def add_call_suppression(conn, phone: str, reason: str, now: str, *,
                         place_key: str = "") -> None:
    norm = _norm_phone(phone)
    if not norm:
        return
    conn.execute(
        """INSERT OR REPLACE INTO call_suppressions
               (phone_norm, place_key, reason, added_at)
           VALUES (?, ?, ?, ?)""",
        (norm, str(place_key or ""), str(reason or "manual"), now),
    )
    conn.commit()


def is_call_suppressed(conn, phone: str) -> bool:
    norm = _norm_phone(phone)
    if not norm:
        return False
    row = conn.execute(
        "SELECT 1 FROM call_suppressions WHERE phone_norm = ?",
        (norm,),
    ).fetchone()
    return row is not None


def calls_today(conn, day: str) -> int:
    """Count outbound dialer attempts placed today (excluding local test calls)."""
    row = conn.execute(
        """SELECT COUNT(*) FROM call_log
           WHERE substr(started_at, 1, 10) = ?
             AND place_key != '__test_call__'
             AND status != 'failed'""",
        (day,),
    ).fetchone()
    return int(row[0] or 0)


def record_call_start(conn, *, place_key: str, business_name: str,
                      to_number: str, from_number: str, agent_number: str,
                      mode: str, call_sid: str, status: str, started_at: str,
                      provider: str = "twilio", error: str = "") -> int:
    cur = conn.execute(
        """INSERT INTO call_log
               (place_key, business_name, to_number, from_number, agent_number,
                mode, provider, call_sid, status, started_at, error)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (place_key, business_name, to_number, from_number, agent_number,
         mode, provider, call_sid, status, started_at, error),
    )
    call_id = int(cur.lastrowid)
    if place_key and place_key != "__test_call__" and status != "failed":
        conn.execute(
            """UPDATE leads
               SET last_called_at = ?,
                   call_count = COALESCE(call_count, 0) + 1
               WHERE place_key = ?""",
            (started_at, place_key),
        )
    conn.commit()
    return call_id


def update_call_status(conn, call_sid: str, *, status: str,
                       duration_s: int | None = None,
                       ended_at: str | None = None,
                       error: str | None = None) -> None:
    if not call_sid:
        return
    sets = ["status = ?"]
    params: list = [str(status or "unknown")]
    if duration_s is not None:
        sets.append("duration_s = ?")
        params.append(max(0, int(duration_s)))
    if ended_at is not None:
        sets.append("ended_at = ?")
        params.append(str(ended_at))
    if error is not None:
        sets.append("error = ?")
        params.append(str(error)[:500])
    params.append(call_sid)
    conn.execute(
        f"UPDATE call_log SET {', '.join(sets)} WHERE call_sid = ?",
        tuple(params),
    )
    conn.commit()


def record_call_disposition(conn, *, place_key: str, disposition: str,
                            now: str, call_id: int | None = None,
                            notes: str = "", callback_at: str = "") -> dict:
    clean_disp = str(disposition or "").strip().lower()
    if clean_disp not in CALL_DISPOSITIONS:
        raise ValueError(f"Unsupported call outcome: {disposition}")
    clean_notes = str(notes or "").strip()[:1000]
    clean_callback = str(callback_at or "").strip()[:40]

    lead_row = conn.execute(
        "SELECT place_key, name, phone, website_phones, email FROM leads WHERE place_key = ?",
        (place_key,),
    ).fetchone()
    if not lead_row:
        raise ValueError("Prospect not found.")
    lead_dict = {
        "place_key": lead_row[0], "name": lead_row[1],
        "phone": lead_row[2], "website_phones": lead_row[3],
        "email": lead_row[4],
    }

    if call_id is not None:
        conn.execute(
            """UPDATE call_log
               SET disposition = ?, notes = ?, callback_at = ?,
                   ended_at = CASE WHEN ended_at = '' THEN ? ELSE ended_at END
               WHERE id = ? AND place_key = ?""",
            (clean_disp, clean_notes, clean_callback, now, int(call_id), place_key),
        )
    else:
        latest = conn.execute(
            "SELECT id FROM call_log WHERE place_key = ? ORDER BY id DESC LIMIT 1",
            (place_key,),
        ).fetchone()
        if latest:
            conn.execute(
                """UPDATE call_log
                   SET disposition = ?, notes = ?, callback_at = ?,
                       ended_at = CASE WHEN ended_at = '' THEN ? ELSE ended_at END
                   WHERE id = ?""",
                (clean_disp, clean_notes, clean_callback, now, int(latest[0])),
            )

    dnc_flag = 1 if clean_disp == "do_not_call" else 0
    conn.execute(
        """UPDATE leads
           SET last_called_at = COALESCE(last_called_at, ?),
               last_call_disposition = ?,
               call_notes = CASE WHEN ? != '' THEN ? ELSE call_notes END,
               callback_at = ?,
               do_not_call = CASE WHEN ? = 1 THEN 1 ELSE COALESCE(do_not_call, 0) END
           WHERE place_key = ?""",
        (now, clean_disp, clean_notes, clean_notes,
         clean_callback if clean_disp == "callback" else "",
         dnc_flag, place_key),
    )

    phone = pick_lead_phone(lead_dict)
    if clean_disp in ("do_not_call", "wrong_number") and phone:
        add_call_suppression(conn, phone, clean_disp, now, place_key=place_key)
    if clean_disp in ("do_not_call", "not_interested"):
        stop_sequence(conn, place_key, f"call_{clean_disp}", now)
    if clean_disp == "do_not_call" and lead_dict.get("email"):
        add_suppression(conn, lead_dict["email"], "call_do_not_call", now)

    conn.commit()
    return {
        "place_key": place_key,
        "disposition": clean_disp,
        "notes": clean_notes,
        "callback_at": clean_callback if clean_disp == "callback" else "",
        "suppressed": clean_disp in ("do_not_call", "wrong_number"),
    }


def _extract_talking_points(row: dict) -> list[str]:
    points: list[str] = []
    fit = str(row.get("fit_reason") or "").strip()
    if fit:
        points.append(fit)
    raw_research = row.get("business_research_json") or ""
    if raw_research:
        try:
            research = json.loads(raw_research)
            for item in research.get("facts") or []:
                if isinstance(item, dict):
                    claim = str(item.get("claim") or "").strip()
                    if claim and claim not in points:
                        points.append(claim)
        except (TypeError, ValueError):
            pass
    raw_emails = row.get("llm_emails") or ""
    if raw_emails and len(points) < 3:
        try:
            draft = json.loads(raw_emails)
            for item in (draft.get("business_research") or {}).get("facts") or []:
                if isinstance(item, dict):
                    claim = str(item.get("claim") or "").strip()
                    if claim and claim not in points:
                        points.append(claim)
        except (TypeError, ValueError):
            pass
    return points[:4]


def get_lead_for_dialer(conn, place_key: str) -> dict | None:
    cur = conn.execute(
        """SELECT place_key, name, category, address, phone, website_phones,
                  website, email, email_status, fit_reason, discovery_source,
                  business_research_json, llm_emails,
                  last_called_at, last_call_disposition,
                  COALESCE(call_count, 0) AS call_count,
                  call_notes, callback_at, COALESCE(do_not_call, 0) AS do_not_call
           FROM leads
           WHERE place_key = ?""",
        (place_key,),
    )
    row = cur.fetchone()
    if not row:
        return None
    cols = [d[0] for d in cur.description]
    item = dict(zip(cols, row))
    item["dial_phone"] = pick_lead_phone(item)
    item["talking_points"] = _extract_talking_points(item)
    item["call_suppressed"] = bool(item["do_not_call"]) or is_call_suppressed(conn, item["dial_phone"])
    item.pop("business_research_json", None)
    item.pop("llm_emails", None)
    return item


def dialer_queue(conn, *, now: str, limit: int = 60,
                 include_called: bool = False) -> list[dict]:
    """Return callable prospects ordered: due callbacks first, then uncalled
    leads with research/websites, then retryable no-answer/voicemail leads."""
    cur = conn.execute(
        """SELECT place_key, name, category, address, phone, website_phones,
                  website, email, email_status, fit_reason, discovery_source,
                  business_research_json, llm_emails,
                  last_called_at, last_call_disposition,
                  COALESCE(call_count, 0) AS call_count,
                  call_notes, callback_at, COALESCE(do_not_call, 0) AS do_not_call
           FROM leads
           WHERE COALESCE(do_not_call, 0) = 0
             AND (COALESCE(phone, '') != '' OR COALESCE(website_phones, '') != '')
           ORDER BY name"""
    )
    cols = [d[0] for d in cur.description]
    suppressed = {
        r[0] for r in conn.execute("SELECT phone_norm FROM call_suppressions").fetchall()
    }
    closed_disps = {"do_not_call", "not_interested", "wrong_number", "booked"}
    out: list[tuple[tuple, dict]] = []
    for raw in cur.fetchall():
        item = dict(zip(cols, raw))
        phone = pick_lead_phone(item)
        norm = _norm_phone(phone)
        if not norm or norm in suppressed:
            continue
        disp = str(item.get("last_call_disposition") or "").strip().lower()
        if disp in closed_disps and not include_called:
            continue
        if disp == "interested" and not include_called:
            continue
        callback_at = str(item.get("callback_at") or "").strip()
        is_due_callback = bool(disp == "callback" and (not callback_at or callback_at <= now))
        is_future_callback = bool(disp == "callback" and callback_at and callback_at > now)
        if is_future_callback and not include_called:
            continue
        called_already = int(item.get("call_count") or 0) > 0
        if called_already and not is_due_callback and not include_called:
            # Allow retryable no_answer / busy / voicemail back in if not called today
            last_day = str(item.get("last_called_at") or "")[:10]
            if disp not in ("no_answer", "busy", "voicemail", "") or last_day == now[:10]:
                continue

        points = _extract_talking_points(item)
        item["dial_phone"] = phone
        item["talking_points"] = points
        item["is_due_callback"] = is_due_callback
        item.pop("business_research_json", None)
        item.pop("llm_emails", None)

        # Sort priority: 0 = due callback, 1 = never called + has talking points,
        # 2 = never called, 3 = retryable follow-up
        if is_due_callback:
            bucket = 0
        elif not called_already and points:
            bucket = 1
        elif not called_already:
            bucket = 2
        else:
            bucket = 3
        sort_key = (bucket, callback_at or "9999", int(item["call_count"]), str(item.get("name") or "").lower())
        out.append((sort_key, item))

    out.sort(key=lambda pair: pair[0])
    return [item for _, item in out[:max(1, int(limit))]]


def recent_calls(conn, *, limit: int = 30) -> list[dict]:
    cur = conn.execute(
        """SELECT id, place_key, business_name, to_number, from_number,
                  agent_number, mode, call_sid, status, disposition,
                  notes, duration_s, callback_at, started_at, ended_at, error
           FROM call_log
           ORDER BY id DESC
           LIMIT ?""",
        (max(1, int(limit)),),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def dialer_summary(conn, *, day: str, daily_cap: int = 40) -> dict:
    queue = dialer_queue(conn, now=f"{day}T23:59:59", limit=1000)
    today_count = calls_today(conn, day)
    interested = conn.execute(
        "SELECT COUNT(*) FROM leads WHERE last_call_disposition IN ('interested', 'booked')"
    ).fetchone()[0]
    callbacks = sum(1 for row in queue if row.get("is_due_callback"))
    suppressed = conn.execute("SELECT COUNT(*) FROM call_suppressions").fetchone()[0]
    total_calls = conn.execute(
        "SELECT COUNT(*) FROM call_log WHERE place_key != '__test_call__'"
    ).fetchone()[0]
    return {
        "callable_waiting": len(queue),
        "calls_today": int(today_count),
        "daily_cap": int(daily_cap),
        "remaining_today": max(0, int(daily_cap) - int(today_count)),
        "interested_or_booked": int(interested or 0),
        "callbacks_due": int(callbacks),
        "suppressed_numbers": int(suppressed or 0),
        "total_calls_logged": int(total_calls or 0),
    }
