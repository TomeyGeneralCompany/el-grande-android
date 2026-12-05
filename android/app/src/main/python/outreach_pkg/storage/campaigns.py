"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

import json

from config import SEQUENCE


def get_setting(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if not row or row[0] is None:
        return default
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return default


def set_setting(conn, key: str, value) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        (key, json.dumps(value)),
    )
    conn.commit()


def step_delays(conn) -> list[int]:
    saved = get_setting(conn, "step_delay_days")
    if isinstance(saved, list) and saved and saved[0] == 0:
        return [int(x) for x in saved]
    return list(SEQUENCE["step_delay_days"])


def save_step_delays(conn, delays: list[int]) -> None:
    set_setting(conn, "step_delay_days", [int(d) for d in delays])


def campaigns(conn, now: str) -> list[dict]:
    """Aggregate lead counts and sequence progress grouped by campaign query/source."""
    rows = conn.execute(
        """SELECT COALESCE(NULLIF(l.query, ''), NULLIF(l.discovery_source, ''), 'General') AS camp,
                  COUNT(*) AS total,
                  SUM(CASE WHEN l.email_gate_status = 'passed' AND l.llm_emails IS NOT NULL THEN 1 ELSE 0 END) AS ready,
                  SUM(CASE WHEN s.status = 'active' AND s.next_send_at <= ?
                                AND l.email_gate_status = 'passed' AND l.llm_emails IS NOT NULL THEN 1 ELSE 0 END) AS due_now,
                  SUM(CASE WHEN s.first_sent_at IS NOT NULL THEN 1 ELSE 0 END) AS sent,
                  SUM(CASE WHEN s.status = 'replied' THEN 1 ELSE 0 END) AS replied
           FROM leads l
           LEFT JOIN outreach_sequences s ON s.place_key = l.place_key
           GROUP BY camp
           ORDER BY due_now DESC, total DESC, camp ASC""",
        (now,),
    ).fetchall()
    return [
        {
            "query": r[0],
            "total": int(r[1] or 0),
            "ready": int(r[2] or 0),
            "due_now": int(r[3] or 0),
            "sent": int(r[4] or 0),
            "replied": int(r[5] or 0),
        }
        for r in rows
    ]


def campaign_leads(conn, query: str) -> list[dict]:
    cur = conn.execute(
        """SELECT l.place_key, l.name, l.category, l.email, l.email_status,
                  l.phone, l.website, l.email_gate_status,
                  s.status AS seq_status, s.current_step, s.next_send_at, s.stop_reason
           FROM leads l
           LEFT JOIN outreach_sequences s ON s.place_key = l.place_key
           WHERE COALESCE(NULLIF(l.query, ''), NULLIF(l.discovery_source, ''), 'General') = ?
           ORDER BY l.name""",
        (query,),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def lead_detail(conn, place_key: str) -> dict | None:
    cur = conn.execute("SELECT * FROM leads WHERE place_key = ?", (place_key,))
    row = cur.fetchone()
    if not row:
        return None
    cols = [d[0] for d in cur.description]
    info = dict(zip(cols, row))
    seq_cur = conn.execute(
        "SELECT * FROM outreach_sequences WHERE place_key = ?", (place_key,)
    )
    seq_row = seq_cur.fetchone()
    if seq_row:
        info["sequence"] = dict(zip([d[0] for d in seq_cur.description], seq_row))
    else:
        info["sequence"] = None
    log_cur = conn.execute(
        "SELECT step, email, subject, sent_at, status, dry_run, error "
        "FROM outreach_log WHERE place_key = ? ORDER BY id DESC LIMIT 20",
        (place_key,),
    )
    log_cols = [d[0] for d in log_cur.description]
    info["history"] = [dict(zip(log_cols, r)) for r in log_cur.fetchall()]
    return info


def attention(conn, limit: int = 40) -> list[dict]:
    """Return replied, bounced, or stopped leads needing operator visibility."""
    cur = conn.execute(
        """SELECT s.place_key, l.name, l.email, s.status, s.stop_reason, s.updated_at
           FROM outreach_sequences s
           JOIN leads l ON l.place_key = s.place_key
           WHERE s.status IN ('replied', 'stopped')
           ORDER BY s.updated_at DESC
           LIMIT ?""",
        (max(1, int(limit)),),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]
