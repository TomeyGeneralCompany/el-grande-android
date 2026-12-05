"""Rendered settings for the local prospecting and email outreach service."""
import html
import email_templates


def _field(settings, key, label, kind="text", hint="", secret=False):
    defaults = {"SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "587",
                "IMAP_HOST": "imap.gmail.com", "IMAP_PORT": "993",
                "OUTREACH_DAILY_SEND_CAP": "20", "OUTREACH_AUTODRAFT_BATCH": "3",
                "OUTREACH_DISCOVERY_INTERVAL_HOURS": "24", "OUTREACH_DIALER_DAILY_CAP": "40"}
    value = settings.get(key, defaults.get(key, ""))
    shown = "" if secret else html.escape(str(value), quote=True)
    placeholder = "Saved — leave blank to keep" if secret and value else ""
    extra = f"<small>{hint}</small>" if hint else ""
    return (f'<label>{label}<input name="{key}" type="{kind}" '
            f'value="{shown}" placeholder="{placeholder}" autocomplete="off">'
            f'{extra}</label>')


def _textarea(settings, key, label, hint="", rows=2):
    value = settings.get(key, "")
    shown = html.escape(str(value))
    extra = f"<small>{hint}</small>" if hint else ""
    return (f'<label>{label}<textarea name="{key}" rows="{rows}">'
            f'{shown}</textarea>{extra}</label>')


def section(settings):
    """Return the email outreach configuration panel."""
    configured = bool(settings.get("SMTP_EMAIL") and settings.get("SMTP_APP_PASSWORD"))
    state = "Email account configured" if configured else "Email account needs setup"
    identity = (settings.get("OUTREACH_FROM_NAME") and
                settings.get("OUTREACH_BUSINESS_NAME") and
                settings.get("OUTREACH_WEBSITE"))
    auto = settings.get("OUTREACH_AUTOSEND_ENABLED", "0") == "1"
    selected_on = " selected" if auto else ""
    selected_off = "" if auto else " selected"
    options = ('<option value="0"' + selected_off + '>Paused</option>'
               '<option value="1"' + selected_on + '>Enabled</option>')
    disc_on = settings.get("OUTREACH_DISCOVERY_ENABLED", "1") != "0"
    disc_options = ('<option value="1"' + (" selected" if disc_on else "") + '>Enabled (daily or when list runs out)</option>'
                    '<option value="0"' + ("" if disc_on else " selected") + '>Disabled (use imported lists only)</option>')
    dialer_mode = settings.get("OUTREACH_DIALER_MODE", "prospect_first")
    dialer_mode_options = (
        '<option value="prospect_first"' + (" selected" if dialer_mode != "agent_first" else "") +
        '>Dial prospect first, ring my phone on pickup</option>'
        '<option value="agent_first"' + (" selected" if dialer_mode == "agent_first" else "") +
        '>Ring my phone first, then dial prospect (zero delay)</option>'
    )
    whisper_on = settings.get("OUTREACH_DIALER_WHISPER", "1") != "0"
    whisper_options = (
        '<option value="1"' + (" selected" if whisper_on else "") + '>Enabled (announce business name in agent-first mode)</option>'
        '<option value="0"' + ("" if whisper_on else " selected") + '>Disabled</option>'
    )
    identity_state = (" · sender identity ready" if identity
                      else " · finish the sender identity before sending")

    return (
        '<section id="outreach-email"><h2>Email outreach</h2>'
        '<p class="muted">Configure the sender mailbox and the phone, public email, and website that '
        'appear in every email template. Prospect records, campaign drafts, reply handling, opt-outs, '
        'and paced follow-ups are managed in the local Outreach app.</p>'
        '<p class="notice">' + html.escape(state + identity_state) + '</p>'
        '<details class="details" open><summary>' +
        ("Edit email setup" if configured else "Set up email outreach") +
        '</summary><form method="post" action="/settings/save-outreach">' +
        _field(settings, "SMTP_EMAIL", "Sending email address", "email") +
        _field(settings, "SMTP_APP_PASSWORD", "Email app password", "password",
               "Use a mailbox app password or provider login token; never use your normal account password.", True) +
        _field(settings, "TEST_SEND_ADDRESS", "Send test messages only to this address", "email") +
        '<div class="fields">' +
        _field(settings, "SMTP_HOST", "SMTP server") +
        _field(settings, "SMTP_PORT", "SMTP port", "number") +
        _field(settings, "IMAP_HOST", "IMAP server") +
        _field(settings, "IMAP_PORT", "IMAP port", "number") +
        '</div><h3>Sender identity</h3>' +
        _field(settings, "OUTREACH_FROM_NAME", "Your name") +
        _field(settings, "OUTREACH_TITLE", "Your title") +
        _field(settings, "OUTREACH_BUSINESS_NAME", "Business name") +
        _field(settings, "OUTREACH_TAGLINE", "Business tagline (invoices)") +
        _field(settings, "OUTREACH_LOCATION", "Service area / city") +
        _field(settings, "OUTREACH_PHONE", "Business phone number (optional)", "tel",
               "Included in the contact block when provided; email and website work without it.") +
        _field(settings, "OUTREACH_CONTACT_EMAIL", "Public business email", "email",
               "Defaults to the sending email address when left blank.") +
        _field(settings, "OUTREACH_WEBSITE", "Business website") +
        _field(settings, "OUTREACH_BOOKING_URL", "Booking or contact link", "url") +
        '<h3>What the campaign offers</h3>' +
        _textarea(settings, "OUTREACH_SERVICES", "Services you offer (semicolon-separated)",
                  "Example: commercial plumbing; emergency leak repair; preventive maintenance") +
        _textarea(settings, "OUTREACH_WHAT_YOU_SELL", "Service or offer summary") +
        _textarea(settings, "OUTREACH_ANGLE", "Reason a prospect may need it") +
        _textarea(settings, "OUTREACH_MODEL_INSTRUCTIONS", "Extra writing instructions for Qwen",
                  "Optional tone or style guidance for the personalized benefit paragraph.") +
        '<h3>Email template for the model</h3>' +
        '<p class="hint"><strong>Active template:</strong> ' + html.escape(email_templates.active_template_name(settings)) +
        ' &middot; <a href="/settings/templates">Manage &amp; add saved email templates</a> ' +
        '(the controller fills your greeting, company intro, contact block, and closing; Qwen fills only the prospect name and tailored service fit).</p>' +
        _field(settings, "OUTREACH_TEMPLATE_GREETING", "Greeting line", "text",
               "Placeholders: {sender}, {company}, {business_name}, {prospect_name}") +
        _textarea(settings, "OUTREACH_TEMPLATE_INTRO", "Business introduction paragraph",
                  "Placeholders: {sender}, {title}, {company}, {tagline}, {location}, {services}") +
        _textarea(settings, "OUTREACH_TEMPLATE_RESEARCH_INTRO", "Transition before Qwen paragraph") +
        _textarea(settings, "OUTREACH_TEMPLATE_INVITATION", "Contact invitation paragraph",
                  "Placeholders: {phone}, {email}, {website} (use || or new lines to stack contact info)") +
        _field(settings, "OUTREACH_TEMPLATE_CLOSING", "Closing line") +
        _field(settings, "OUTREACH_TEMPLATE_SUBJECTS", "3-step subject lines (separated by |)",
               "text", "Initial email | first follow-up | final follow-up") +
        _field(settings, "OUTREACH_REPLY_NOTE", "Email footer and opt-out instructions") +
        '<p class="hint">When automatic campaign sending is enabled, the 15-minute background timer handles the full '
        'autopilot loop: it researches newly added prospects, verifies public emails, scores and qualifies them, runs '
        'local Qwen through the controller gates to draft the 3-step sequence, checks your inbox for replies or opt-outs, '
        'and sends due emails within your daily limit. There is no per-email approval step. Any reply pauses that lead; '
        'an opt-out permanently suppresses the address. New installations stay paused until you enable it.</p>'
        '<h3>Automatic business discovery (Chamber + Google)</h3>' +
        '<div class="fields">' +
        '<label>Auto-compile business &amp; website list<select name="OUTREACH_DISCOVERY_ENABLED">' +
        disc_options + '</select></label>' +
        _field(settings, "OUTREACH_DISCOVERY_INTERVAL_HOURS", "Refresh interval (hours, 1–168)", "number",
               "Default 24h; also refreshes automatically if the waiting list runs out.") +
        '</div>' +
        _textarea(settings, "OUTREACH_DISCOVERY_QUERIES", "Google search queries (semicolon-separated, optional)",
                  "Leave blank to rotate automatically through local trade/commercial searches in your service area.") +
        _field(settings, "GOOGLE_PLACES_API_KEY", "Google Places API key (optional)", "password",
               "Optional; if left blank, uses the built-in local Google Maps browser scraper when installed.", True) +
        '<div class="fields">' +
        _field(settings, "OUTREACH_DAILY_SEND_CAP", "Daily send limit (1–500)", "number",
               "Start around 10–20/day on a new inbox and ramp up gradually.") +
        _field(settings, "OUTREACH_AUTODRAFT_BATCH", "Prospects auto-drafted per 15-min pass (1–50)", "number",
               "Keeps local Qwen responsive while continuously feeding the send queue.") +
        '</div>'
        '<h3>Power Dialer &amp; Live Phone Bridge (Twilio — optional)</h3>' +
        '<p class="hint">Connect a Twilio business phone number so El Grande can dial prospects from your list and bridge live calls straight to your cell or desk phone. Runs locally with no public server or webhooks required.</p>' +
        '<div class="fields">' +
        _field(settings, "TWILIO_ACCOUNT_SID", "Twilio Account SID", "text",
               "Starts with AC (from your Twilio Console dashboard).") +
        _field(settings, "TWILIO_AUTH_TOKEN", "Twilio Auth Token", "password",
               "Stored locally with 0600 permissions and never included in backups.", True) +
        '</div><div class="fields">' +
        _field(settings, "TWILIO_FROM_NUMBER", "Twilio business phone number", "tel",
               "Caller ID prospects see (e.g. +12315550100).") +
        _field(settings, "OUTREACH_DIALER_AGENT_PHONE", "Your phone number (live bridge)", "tel",
               "Your cell or office line that rings to bridge the live conversation.") +
        '</div><div class="fields">' +
        '<label>Bridge call order<select name="OUTREACH_DIALER_MODE">' + dialer_mode_options + '</select></label>' +
        _field(settings, "OUTREACH_DIALER_DAILY_CAP", "Daily call limit (1–500)", "number",
               "Safety cap on outbound bridged calls per day (default 40).") +
        '</div>' +
        '<label>Call whisper announcement<select name="OUTREACH_DIALER_WHISPER">' + whisper_options + '</select></label>' +
        '<label>Automatic campaign sending<select name="OUTREACH_AUTOSEND_ENABLED">' +
        options +
        '</select></label><button type="submit">Save email and outreach settings</button></form>'
        '<p><a href="/setup">Open guided first-run setup &amp; model template wizard</a></p>'
        '<p><a href="http://127.0.0.1:5050/prospects">Open prospects</a></p>'
        '<p><a href="http://127.0.0.1:5050/dialer">Open Power Dialer &amp; Live Bridge</a></p>'
        '<p><a href="http://127.0.0.1:5050/email-drafts">View Qwen controller gate results</a></p>'
        '<p><a href="http://127.0.0.1:5050/outreach/sender">Review email sends and test delivery</a></p>'
        '</details>'
        '<h3>Business logo (PNG)</h3>'
        '<p class="hint">Upload a PNG logo (max 512 KB) for your outgoing HTML emails. Leave empty to send clean text-only signatures.</p>'
        '<form method="post" action="/brand/upload-logo?next=/settings" enctype="multipart/form-data">'
        '<input type="file" name="logo" accept="image/png" required>'
        '<button type="submit">Upload PNG logo</button></form>'
        '<form method="post" action="/brand/remove-logo">'
        '<input type="hidden" name="next" value="/settings">'
        '<button type="submit">Remove custom logo</button></form>'
        '</section>'
    )
