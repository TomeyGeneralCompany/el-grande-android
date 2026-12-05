#!/usr/bin/env python3
"""Generate Email 1 via the El Grande Qwen controller, send ONE live test email,
and verify IMAP inbox login/receipt.

Safety: NEVER touches prospect lists or schedules follow-ups. Sends ONLY one
message to the explicitly specified ``--to`` address using configured SMTP
credentials.
"""
from __future__ import annotations

import argparse
import html
import imaplib
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import preview_proposal
from sequencer import mailer, templates


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def verify_imap_inbox(
    email_addr: str,
    app_password: str,
    *,
    host: str = "imap.gmail.com",
    port: int = 993,
    expect_subject: str = "",
    wait_seconds: int = 8,
) -> dict:
    """Log into the IMAP inbox and optionally confirm the delivered test email arrived."""
    if wait_seconds > 0 and expect_subject:
        time.sleep(wait_seconds)
    client = imaplib.IMAP4_SSL(host, port, timeout=20)
    try:
        client.login(email_addr, app_password.replace(" ", ""))
        status, count_data = client.select("INBOX", readonly=True)
        inbox_total = int(count_data[0]) if status == "OK" and count_data and count_data[0] else 0
        found_test_message = False
        if expect_subject and status == "OK":
            safe_subj = expect_subject.replace('"', "").strip()
            typ, data = client.search(None, f'(SUBJECT "{safe_subj}")')
            if typ == "OK" and data and data[0].strip():
                found_test_message = True
        return {
            "imap_ok": True,
            "inbox_messages": inbox_total,
            "delivered_visible_in_inbox": found_test_message,
        }
    finally:
        try:
            client.logout()
        except Exception:
            pass


def build_email_parts(preview: dict) -> tuple[str, str, str]:
    """Extract (subject, plain_body, html_body) for Email 1 from a preview result."""
    emails = preview.get("emails") or []
    if not emails:
        raise RuntimeError("Preview produced no outreach emails")
    first = emails[0]
    subject = str(first.get("subject") or "a local service question").strip()
    plain_body = str(first.get("body") or "").strip()
    if not plain_body:
        raise RuntimeError("Email 1 body was empty")
    lines = plain_body.splitlines()
    greeting = lines[0].strip() if lines else ""
    rest = "\n".join(lines[1:]).strip()
    footer = templates._footer_note()
    if "\n--\n" in rest:
        body_main, footer_part = rest.rsplit("\n--\n", 1)
        body_main = body_main.strip()
        footer = footer_part.strip() or footer
    else:
        body_main = rest
    html_body = templates._render_html(greeting, body_main, footer)
    return subject, plain_body, html_body


def send_and_verify(
    *,
    to_email: str,
    website: str,
    business_name: str = "",
    category: str = "local business",
    subject_prefix: str = "[El Grande Live Test] ",
    check_imap: bool = True,
) -> dict:
    recipient = str(to_email or "").strip()
    if not _EMAIL_RE.fullmatch(recipient):
        raise ValueError(f"Invalid recipient email address: {recipient!r}")
    smtp_email = str(os.environ.get("SMTP_EMAIL") or "").strip()
    smtp_pass = str(os.environ.get("SMTP_APP_PASSWORD") or "").strip()
    if not smtp_email or not smtp_pass:
        raise RuntimeError(
            "Missing SMTP_EMAIL or SMTP_APP_PASSWORD. Add both as GitHub Actions "
            "Secrets (Settings -> Secrets and variables -> Actions) and re-run."
        )
    if not str(os.environ.get("OUTREACH_CONTACT_EMAIL") or "").strip():
        os.environ["OUTREACH_CONTACT_EMAIL"] = smtp_email

    preview = preview_proposal.generate_preview(
        website=website,
        name=business_name,
        category=category,
        recipient=recipient,
    )
    raw_subject, plain_body, html_body = build_email_parts(preview)
    subject = f"{subject_prefix}{raw_subject}".strip()

    send_res = mailer.send_email(
        recipient,
        subject,
        plain_body,
        dry_run=False,
        html_body=html_body,
        attempts=2,
    )
    if send_res.status != "sent":
        raise RuntimeError(f"SMTP send failed ({send_res.status}): {send_res.error or 'unknown error'}")

    imap_info = {"imap_ok": False, "inbox_messages": 0, "delivered_visible_in_inbox": False}
    if check_imap:
        imap_host = str(os.environ.get("IMAP_HOST") or "imap.gmail.com").strip()
        imap_port = int(os.environ.get("IMAP_PORT") or "993")
        expect = subject if recipient.lower() == smtp_email.lower() else ""
        imap_info = verify_imap_inbox(
            smtp_email,
            smtp_pass,
            host=imap_host,
            port=imap_port,
            expect_subject=expect,
            wait_seconds=10 if expect else 0,
        )

    return {
        "ok": True,
        "from_email": smtp_email,
        "to_email": recipient,
        "subject": subject,
        "plain_body": plain_body,
        "smtp_status": send_res.status,
        **imap_info,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--to", required=True, help="Single test recipient email address")
    parser.add_argument("--website", required=True, help="Website to scan for the first-contact draft")
    parser.add_argument("--name", default="", help="Prospect business name")
    parser.add_argument("--category", default="local business")
    parser.add_argument("--no-imap", action="store_true", help="Skip IMAP inbox verification")
    args = parser.parse_args()

    try:
        result = send_and_verify(
            to_email=args.to,
            website=args.website,
            business_name=args.name,
            category=args.category,
            check_imap=not args.no_imap,
        )
    except Exception as exc:
        print(f"Live email test failed: {exc}", file=sys.stderr)
        return 1

    esc = lambda v: html.escape(str(v or ""), quote=True)
    summary_html = "\n".join([
        "<h1>El Grande Live Email Delivery &amp; Inbox Test — PASS</h1>",
        "<ul>",
        f"<li><strong>SMTP Send:</strong> PASS (<code>{esc(result['from_email'])}</code> &rarr; <code>{esc(result['to_email'])}</code>)</li>",
        f"<li><strong>IMAP Receive Login:</strong> {'PASS' if result['imap_ok'] else 'SKIPPED'} (Inbox messages: {result['inbox_messages']})</li>",
        f"<li><strong>Confirmed in Inbox:</strong> {'YES — test message found in INBOX' if result['delivered_visible_in_inbox'] else 'Check recipient inbox directly (different from sender address)'}</li>",
        "</ul>",
        f"<p><strong>Subject:</strong> {esc(result['subject'])}</p>",
        f"<pre>{esc(result['plain_body'])}</pre>",
    ]) + "\n"
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(summary_html)
    print(f"Sent live test email to {result['to_email']} | subject={result['subject']!r} | imap_ok={result['imap_ok']} | in_inbox={result['delivered_visible_in_inbox']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
