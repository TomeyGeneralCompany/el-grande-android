"""Website text persistence for El Grande's stage-gated Qwen controller.

Keeping the fetched website snapshot on each lead allows deterministic fact
re-checking without re-fetching, and revokes any prior Qwen pass whenever a
website crawl changes so stale copy can never be sent.
"""


def save_website_text(conn, place_key: str, text: str) -> None:
    """Persist harvested website text and invalidate stale controller passes."""
    if not text:
        return
    current = conn.execute(
        "SELECT website_text FROM leads WHERE place_key = ?", (place_key,)
    ).fetchone()
    if not current:
        return
    changed = (current[0] or "") != text
    conn.execute(
        "UPDATE leads SET website_text = ?, email_gate_status = CASE "
        "WHEN ? THEN 'blocked' ELSE email_gate_status END WHERE place_key = ?",
        (text, int(changed), place_key),
    )
    conn.commit()
