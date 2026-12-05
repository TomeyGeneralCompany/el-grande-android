"""First-run onboarding wizard for business identity, email, logo, and Qwen outreach templates."""
import html
import re
import mavis_theme
import office_settings
import readiness
import trade_config

STARTER_TEMPLATE = {
    "OUTREACH_TEMPLATE_GREETING": "Hi, this is {sender} from {company}.",
    "OUTREACH_TEMPLATE_INTRO": (
        "We are a {tagline} based in {location}, serving the local area with {services}."
    ),
    "OUTREACH_TEMPLATE_RESEARCH_INTRO": (
        "We were looking at your website, and we believe that we would be able to help you out with:"
    ),
    "OUTREACH_TEMPLATE_INVITATION": (
        "If any of this interests you, and you would like to get in touch with us, feel free to choose from our many options: || You can reply to this email ({email}) || Call us at {phone} || Or get a hold of us through our website at {website}"
    ),
    "OUTREACH_TEMPLATE_CLOSING": (
        "Thank you, and have a blessed day."
    ),
    "OUTREACH_TEMPLATE_SUBJECTS": "a local service question | following up | closing the loop",
    "OUTREACH_REPLY_NOTE": (
        "Not a fit? Just reply UNSUBSCRIBE and we will remove your address immediately."
    ),
}


def _input(settings, key, label, kind="text", hint="", placeholder="", secret=False, required=False):
    defaults = {
        "SMTP_HOST": "smtp.gmail.com",
        "SMTP_PORT": "587",
        "IMAP_HOST": "imap.gmail.com",
        "IMAP_PORT": "993",
    }
    raw = settings.get(key, defaults.get(key, ""))
    shown = "" if secret else html.escape(str(raw), quote=True)
    ph = ("Saved — leave blank to keep" if secret and raw else placeholder)
    req = " required" if required else ""
    extra = f"<small>{html.escape(hint)}</small>" if hint else ""
    return (
        f"<label>{html.escape(label)}"
        f"<input name=\"{key}\" type=\"{kind}\" value=\"{shown}\" "
        f"placeholder=\"{html.escape(ph, quote=True)}\" autocomplete=\"off\"{req}>"
        f"{extra}</label>"
    )


def _textarea(settings, key, label, hint="", placeholder="", rows=3):
    raw = settings.get(key, "")
    shown = html.escape(str(raw))
    extra = f"<small>{html.escape(hint)}</small>" if hint else ""
    return (
        f"<label>{html.escape(label)}"
        f"<textarea name=\"{key}\" rows=\"{rows}\" "
        f"placeholder=\"{html.escape(placeholder, quote=True)}\">{shown}</textarea>"
        f"{extra}</label>"
    )


def _preview_parts(merged):
    """Build deterministic initial server-side preview strings from form values."""
    def sub(tpl, mapping):
        out = str(tpl or "")
        for k, v in mapping.items():
            out = out.replace("{" + k + "}", str(v))
        return re.sub(r"\s+", " ", out).strip()

    company = (merged.get("OUTREACH_BUSINESS_NAME") or "Your Business").strip()
    sender = (merged.get("OUTREACH_FROM_NAME") or "Your Name").strip()
    title = (merged.get("OUTREACH_TITLE") or "Owner").strip()
    tagline = (merged.get("OUTREACH_TAGLINE") or "local service company").strip()
    location = (merged.get("OUTREACH_LOCATION") or "your area").strip()
    email = (merged.get("OUTREACH_CONTACT_EMAIL") or merged.get("SMTP_EMAIL") or "hello@yourbusiness.com").strip()
    phone = (merged.get("OUTREACH_PHONE") or "").strip()
    raw_site = (merged.get("OUTREACH_WEBSITE") or "yourbusiness.com").strip()
    website = raw_site if raw_site.lower().startswith(("http://", "https://")) else "https://" + raw_site
    raw_services = (merged.get("OUTREACH_SERVICES") or "your listed services").strip()
    services = ", ".join(s.split(":", 1)[-1].strip() for s in re.split(r"[;\n]+", raw_services) if s.strip()) or "your listed services"

    subjects = [s.strip() for s in str(merged.get("OUTREACH_TEMPLATE_SUBJECTS") or "").split("|") if s.strip()]
    subject = subjects[0] if subjects else "a local service question"
    greeting = sub(merged.get("OUTREACH_TEMPLATE_GREETING"), {
        "business_name": "Oak Street Bistro", "prospect_name": "Oak Street Bistro",
        "sender": sender, "title": title, "company": company,
    })
    intro = re.sub(r",\s*,", ",", sub(merged.get("OUTREACH_TEMPLATE_INTRO"), {
        "sender": sender, "title": title, "business_name": company, "company": company,
        "tagline": tagline, "location": location, "services": services,
    }))
    research = sub(merged.get("OUTREACH_TEMPLATE_RESEARCH_INTRO"), {
        "business_name": "Oak Street Bistro", "prospect_name": "Oak Street Bistro", "company": company,
    })
    inv_tpl = str(merged.get("OUTREACH_TEMPLATE_INVITATION") or "")
    if not phone and "{phone}" in inv_tpl:
        if "||" in inv_tpl or "\n" in inv_tpl:
            sep = " || " if "||" in inv_tpl else "\n"
            inv_tpl = sep.join(
                part for part in re.split(r"\s*\|\|\s*|\r?\n", inv_tpl)
                if "{phone}" not in part
            )
        else:
            inv_tpl = re.sub(r",?\s*(?:or\s+)?(?:call|phone|at)?\s*\{phone\}\s*,?", " ", inv_tpl, flags=re.IGNORECASE)
            inv_tpl = re.sub(r"\s+,", ",", inv_tpl)
    if "||" in inv_tpl or "\n" in inv_tpl:
        invitation = "\n".join(
            sub(part, {"email": email, "phone": phone, "website": website, "business_name": company, "company": company})
            for part in re.split(r"\s*\|\|\s*|\r?\n", inv_tpl)
            if sub(part, {"email": email, "phone": phone, "website": website, "business_name": company, "company": company})
        )
    else:
        invitation = sub(inv_tpl, {"email": email, "phone": phone, "website": website, "business_name": company, "company": company})
    closing = sub(merged.get("OUTREACH_TEMPLATE_CLOSING"), {"sender": sender, "title": title, "business_name": company, "company": company})
    footer = str(merged.get("OUTREACH_REPLY_NOTE") or "").strip()
    signature = f"{sender} — {title}, {company}"
    return {
        "subject": subject,
        "greeting": greeting,
        "intro": intro,
        "research": research,
        "invitation": invitation,
        "closing": closing,
        "signature": signature,
        "footer": footer,
    }


def save_setup(data):
    """Validate and persist first-run onboarding settings and mark setup complete."""
    payload = dict(data)
    smtp_email = str(payload.get("SMTP_EMAIL", "")).strip()
    smtp_password = str(payload.get("SMTP_APP_PASSWORD", "")).strip()
    if smtp_email:
        if not str(payload.get("ABD_IMAP_USER", "")).strip():
            payload["ABD_IMAP_USER"] = smtp_email
        if not str(payload.get("OUTREACH_CONTACT_EMAIL", "")).strip():
            payload["OUTREACH_CONTACT_EMAIL"] = smtp_email
        import owner_vault
        if not owner_vault.is_sealed_from_default_db() and not str(payload.get("ABD_OWNER_REPORT_TO", "")).strip():
            payload["ABD_OWNER_REPORT_TO"] = smtp_email
    if smtp_password and not str(payload.get("ABD_IMAP_APP_PASSWORD", "")).strip():
        payload["ABD_IMAP_APP_PASSWORD"] = smtp_password
    payload["EL_GRANDE_SETUP_COMPLETE"] = "1"
    return office_settings.save(payload)


def page(settings, error="", notice="", nonce=""):
    """Render the first-run onboarding and model-template setup page."""
    import owner_vault
    vault_sealed = owner_vault.is_sealed_from_default_db()
    is_first_run = office_settings.needs_setup(settings)
    heading = "Welcome to El Grande — First-Run Setup" if is_first_run else "Business & Model Template Setup"
    subtitle = (
        "Configure your business identity, email account, services, and the outreach "
        "template Qwen uses to draft proposals. You can update any of these later in Settings."
    )
    merged = {**STARTER_TEMPLATE, **{k: v for k, v in settings.items() if str(v).strip()}}
    preview = _preview_parts(merged)
    has_logo = office_settings.custom_logo_path(settings) is not None
    banner = ""
    if error:
        banner = f"<p class=\"notice\" style=\"border-color:#c0392b;color:#922b21\">{html.escape(error)}</p>"
    elif notice:
        banner = f"<p class=\"notice\">{html.escape(notice)}</p>"
    back_link = (
        "<p><a href=\"/\">← Dashboard</a> · <a href=\"/settings\">All settings</a> · "
        "<a href=\"http://127.0.0.1:5050/prospects\">Prospects &amp; Outreach</a></p>"
        if not is_first_run else ""
    )

    logo_preview_html = (
        "<p><img src=\"/brand/custom-logo.png\" alt=\"Uploaded business logo\" "
        "style=\"max-width:160px;height:auto;border:1px solid #d5e0de;border-radius:6px;padding:6px;background:#fff\"></p>"
        if has_logo else ""
    )
    remove_logo_html = (
        "<form method=\"post\" action=\"/brand/remove-logo\" style=\"margin-top:8px\">"
        "<input type=\"hidden\" name=\"next\" value=\"/setup\">"
        "<button type=\"submit\" class=\"secondary\">Remove custom logo</button></form>"
        if has_logo else ""
    )
    sig_logo_html = (
        "<div style=\"margin-top:10px\"><img src=\"/brand/custom-logo.png\" alt=\"Business logo\" style=\"max-width:130px;height:auto\"></div>"
        if has_logo else ""
    )

    live_script = ""
    if nonce:
        live_script = (
            f"<script nonce=\"{html.escape(nonce, quote=True)}\">"
            "(function(){"
            "var form=document.getElementById('setup-form');if(!form)return;"
            "function val(name,fb){var el=form.elements[name];return (el&&el.value.trim())||fb;}"
            "function sub(tpl,map){var out=String(tpl||'');"
            "Object.keys(map).forEach(function(k){out=out.split('{'+k+'}').join(map[k]);});"
            "return out.replace(/\s+/g,' ').trim();}"
            "function set(id,txt){var el=document.getElementById(id);if(el)el.textContent=txt;}"
            "function refresh(){"
            "var company=val('OUTREACH_BUSINESS_NAME','Your Business');"
            "var sender=val('OUTREACH_FROM_NAME','Your Name');"
            "var title=val('OUTREACH_TITLE','Owner');"
            "var tagline=val('OUTREACH_TAGLINE','local service company');"
            "var loc=val('OUTREACH_LOCATION','your area');"
            "var email=val('OUTREACH_CONTACT_EMAIL',val('SMTP_EMAIL','hello@yourbusiness.com'));"
            "var phone=val('OUTREACH_PHONE','');"
            "var rawSite=val('OUTREACH_WEBSITE','yourbusiness.com');"
            "var website=/^https?:\/\//i.test(rawSite)?rawSite:'https://'+rawSite;"
            "var rawSrv=val('OUTREACH_SERVICES','your listed services');"
            "var services=rawSrv.split(/[;\n]+/).map(function(s){var i=s.indexOf(':');return (i>=0?s.slice(i+1):s).trim();}).filter(Boolean).join(', ')||'your listed services';"
            "var subjs=val('OUTREACH_TEMPLATE_SUBJECTS','a local service question').split('|').map(function(s){return s.trim();}).filter(Boolean);"
            "set('pv-subject',subjs[0]||'a local service question');"
            "set('pv-greeting',sub(val('OUTREACH_TEMPLATE_GREETING','Hi, this is {sender} from {company}.'),{business_name:'Oak Street Bistro',prospect_name:'Oak Street Bistro',sender:sender,title:title,company:company}));"
            "set('pv-intro',sub(val('OUTREACH_TEMPLATE_INTRO',''),{sender:sender,title:title,business_name:company,company:company,tagline:tagline,location:loc,services:services}).replace(/,\s*,/g,','));"
            "set('pv-research',sub(val('OUTREACH_TEMPLATE_RESEARCH_INTRO',''),{business_name:'Oak Street Bistro',prospect_name:'Oak Street Bistro',company:company}));"
            "var invTpl=val('OUTREACH_TEMPLATE_INVITATION','');"
            "if(!phone&&invTpl.indexOf('{phone}')>=0){invTpl=(invTpl.indexOf('||')>=0||invTpl.indexOf('\n')>=0)?invTpl.split(/\s*\|\|\s*|\r?\n/).filter(function(p){return p.indexOf('{phone}')<0;}).join(' || '):invTpl.replace(/,?\s*(?:or\s+)?(?:call|phone|at)?\s*\{phone\}\s*,?/ig,' ').replace(/\s+,/g,',');}"
            "var invRendered=(invTpl.indexOf('||')>=0||invTpl.indexOf('\n')>=0)?invTpl.split(/\s*\|\|\s*|\r?\n/).map(function(p){return sub(p,{email:email,phone:phone,website:website,business_name:company,company:company});}).filter(Boolean).join('\n'):sub(invTpl,{email:email,phone:phone,website:website,business_name:company,company:company});"
            "set('pv-invitation',invRendered);"
            "set('pv-closing',sub(val('OUTREACH_TEMPLATE_CLOSING',''),{sender:sender,title:title,business_name:company,company:company}));"
            "set('pv-signature',sender+' — '+title+', '+company);"
            "set('pv-footer',val('OUTREACH_REPLY_NOTE',''));"
            "}"
            "form.addEventListener('input',refresh);"
            "refresh();"
            "})();"
            "</script>"
        )

    html_doc = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{html.escape(heading)}</title>"
        "<style>"
        "body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f4f7f6;color:#142423}"
        "main{max-width:840px;margin:28px auto;padding:0 18px 40px}"
        "section{background:#fff;border:1px solid #d5e0de;border-radius:10px;padding:18px 20px;margin:16px 0}"
        "h1{margin:0 0 8px}h2{margin:0 0 8px;font-size:1.15rem}"
        "label{display:block;margin:10px 0;font-weight:600}"
        "input,textarea,select{width:100%;box-sizing:border-box;padding:9px 10px;margin-top:4px;"
        "border:1px solid #b9cac7;border-radius:6px;font:inherit;font-weight:400}"
        "small{display:block;font-weight:400;color:#4f6462;margin-top:3px}"
        ".fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}"
        ".actions{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-top:16px}"
        ".secondary{background:transparent;color:#142423;border:1px solid #8ea7a3}"
        ".muted{color:#4f6462;margin-top:0}"
        ".notice{padding:10px 14px;border:1px solid #2b7a78;border-radius:8px;background:#eef8f7}"
        ".email-preview{border:1px solid #cbd8d5;border-radius:8px;padding:16px 18px;background:#ffffff;color:#111}"
        ".email-preview .subj{font-weight:700;padding-bottom:8px;margin-bottom:12px;border-bottom:1px solid #e5e7eb}"
        ".email-preview .qwen-slot{background:#f0f9f8;border-left:3px solid #2b7a78;padding:10px 12px;margin:12px 0;color:#1f4f4c;font-style:italic}"
        ".email-preview .footer{margin-top:14px;padding-top:10px;border-top:1px solid #e5e7eb;font-size:12px;color:#6b7280}"
        "</style><style>" + mavis_theme.CSS + "</style></head><body><main>"
        + back_link +
        f"<h1>{html.escape(heading)}</h1>"
        f"<p class=\"muted\">{html.escape(subtitle)}</p>"
        + banner
        + readiness.render_html(settings) +
        "<form id=\"setup-form\" method=\"post\" action=\"/setup/save\">"
        "<section><h2>1. Your business &amp; sender identity</h2>"
        "<p class=\"muted\">Used in email signatures, PDF invoices, and your local desk.</p>"
        + _input(settings, "OUTREACH_BUSINESS_NAME", "Business name", placeholder="Acme Services LLC", required=True)
        + "<div class=\"fields\">"
        + _input(settings, "OUTREACH_TAGLINE", "Business tagline (invoices)", placeholder="Commercial plumbing & repair")
        + _input(settings, "OUTREACH_LOCATION", "Service area / city", placeholder="Grand Rapids, Michigan")
        + "</div><div class=\"fields\">"
        + _input(settings, "OUTREACH_FROM_NAME", "Your name", placeholder="Alex Rivera", required=True)
        + _input(settings, "OUTREACH_TITLE", "Your title", placeholder="Owner")
        + "</div><div class=\"fields\">"
        + _input(settings, "OUTREACH_WEBSITE", "Business website", placeholder="acmeservices.com", required=True)
        + _input(settings, "OUTREACH_PHONE", "Business phone (optional)", "tel", placeholder="(555) 234-5678")
        + "</div><div class=\"fields\">"
        + _input(settings, "OUTREACH_CONTACT_EMAIL", "Public business email", "email",
                 hint="Defaults to your sending email if left blank.", placeholder="hello@acmeservices.com")
        + (
            "<p class=\"muted\"><strong>Owner summary email:</strong> Locked by <a href=\"/owner-vault\">Owner Vault</a>.</p>"
            if vault_sealed else
            _input(settings, "ABD_OWNER_REPORT_TO", "Owner summary email", "email",
                   hint="Where completed-job reports go; defaults to your sending email.", placeholder="owner@acmeservices.com")
        )
        + "</div><div class=\"fields\">"
        + "<label>Trade / business type<select name=\"EL_GRANDE_TRADE_PRESET\">"
        + "".join(
            "<option value=\"" + html.escape(k) + "\"" + (" selected" if k == (settings.get("EL_GRANDE_TRADE_PRESET") or "auto_repair") else "") + ">" + html.escape(v["label"]) + "</option>"
            for k, v in trade_config.TRADE_PRESETS.items()
        )
        + "</select><small>Sets job labels and supplier links for your trade.</small></label>"
        + (
            "<p class=\"muted\"><strong>Parent company &amp; revenue split:</strong> Locked by <a href=\"/owner-vault\">Owner Vault</a>.</p>"
            if vault_sealed else (
                _input(settings, "EL_GRANDE_PARENT_SPLIT_PCT", "Parent revenue split % (0 = standalone)", "number",
                       hint="Set 0 if you keep 100% with no parent-company split.", placeholder="0")
                + _input(settings, "EL_GRANDE_PARENT_NAME", "Parent company name (optional)",
                         hint="Only shown when split % is above 0.", placeholder="Optional")
            )
        )
        + "</div><div class=\"fields\">"
        + _input(settings, "EL_GRANDE_PAYMENT_URL", "Online Pay Now link (optional)", "url",
                 hint="Paste your Stripe, Square, or PayPal link to put a Pay Now link on every invoice.",
                 placeholder="https://buy.stripe.com/...")
        + "</div></section>"
        "<section><h2>2. Email account</h2>"
        "<p class=\"muted\">Connect the mailbox used for incoming desk requests and outgoing outreach.</p>"
        "<div class=\"fields\">"
        + _input(settings, "SMTP_EMAIL", "Sending email address", "email", placeholder="hello@acmeservices.com", required=True)
        + _input(settings, "SMTP_APP_PASSWORD", "Email app password", "password",
                 hint="Use an app password (not your regular login password). Leave blank to keep a saved password.",
                 secret=True)
        + "</div><div class=\"fields\">"
        + _input(settings, "SMTP_HOST", "SMTP server")
        + _input(settings, "SMTP_PORT", "SMTP port", "number")
        + _input(settings, "IMAP_HOST", "IMAP server")
        + _input(settings, "IMAP_PORT", "IMAP port", "number")
        + "</div>"
        + _input(settings, "TEST_SEND_ADDRESS", "Test email address (optional)", "email",
                 hint="Test drafts can only be sent to this address.", placeholder="you@acmeservices.com")
        + "<div class=\"actions\">"
        "<button type=\"submit\" formaction=\"/setup/test-email\" formnovalidate class=\"secondary\">Test email connection</button>"
        "</div></section>"
        "<section><h2>3. Services &amp; model writing brief</h2>"
        "<p class=\"muted\">Tell the local Qwen model what you offer and how to write the personalized benefit paragraph.</p>"
        + _textarea(settings, "OUTREACH_SERVICES", "Services you offer (semicolon-separated)",
                    hint="List each service separated by semicolons, e.g. commercial plumbing; emergency leak repair; drain maintenance. You can also write id: description.",
                    placeholder="commercial plumbing; emergency leak repair; preventive maintenance", rows=2)
        + _textarea(settings, "OUTREACH_WHAT_YOU_SELL", "Business &amp; offer summary",
                    hint="Two concrete sentences describing your business and services.",
                    placeholder="Acme Services is a commercial plumbing contractor serving Metro County. We handle emergency repairs and preventive maintenance.", rows=3)
        + _textarea(settings, "OUTREACH_ANGLE", "Value angle for prospects",
                    hint="Why a prospect might consider you (avoid invented prices or guarantees).",
                    placeholder="Offer a reliable, responsive local option for routine maintenance without claiming fixed savings.", rows=2)
        + _textarea(settings, "OUTREACH_MODEL_INSTRUCTIONS", "Extra instructions for Qwen (optional)",
                    hint="Tone, style, or constraints for the personalized paragraph Qwen generates.",
                    placeholder="Keep it practical, polite, and concise. Focus on minimizing downtime.", rows=2)
        + "</section>"
        "<section><h2>4. Email template for the model</h2>"
        "<p class=\"hint\">The controller fills your greeting, company intro, transition, contact options, and closing verbatim. Qwen fills only the prospect company name and why your services fit based on their website. You can also save and switch multiple templates anytime in the <a href=\"/settings/templates\">Email Template Library</a>.</p>"
        "<p class=\"muted\">The controller fills these sections verbatim and asks Qwen to write only the personalized benefit paragraph between the research transition and contact invitation. Avoid quotes, backslashes, and percent signs.</p>"
        + _input(merged, "OUTREACH_TEMPLATE_GREETING", "Greeting line",
                 hint="Available placeholders: {business_name} or {prospect_name}")
        + _textarea(merged, "OUTREACH_TEMPLATE_INTRO", "Business introduction paragraph",
                    hint="Available placeholders: {sender}, {title}, {business_name}, {services}", rows=2)
        + _textarea(merged, "OUTREACH_TEMPLATE_RESEARCH_INTRO", "Transition before Qwen paragraph",
                    hint="Introduces the personalized paragraph Qwen writes from the prospect website.", rows=2)
        + _textarea(merged, "OUTREACH_TEMPLATE_INVITATION", "Contact / call-to-action paragraph",
                    hint="Available placeholders: {email}, {phone}, {website} ({phone} is omitted automatically if blank)", rows=2)
        + _input(merged, "OUTREACH_TEMPLATE_CLOSING", "Closing line")
        + _input(merged, "OUTREACH_TEMPLATE_SUBJECTS", "3-step subject lines (separated by |)",
                 hint="Initial email | first follow-up | final follow-up")
        + _input(merged, "OUTREACH_REPLY_NOTE", "Opt-out footer note")
        + "</section>"
        "<section id=\"live-email-preview\"><h2>Live email preview</h2>"
        "<p class=\"muted\">Updates as you type above using a sample prospect (Oak Street Bistro). Nothing is sent.</p>"
        "<div class=\"email-preview\">"
        f"<div class=\"subj\">Subject: <span id=\"pv-subject\">{html.escape(preview['subject'])}</span></div>"
        f"<p id=\"pv-greeting\">{html.escape(preview['greeting'])}</p>"
        f"<p id=\"pv-intro\">{html.escape(preview['intro'])}</p>"
        f"<p id=\"pv-research\">{html.escape(preview['research'])}</p>"
        "<div class=\"qwen-slot\">[Local Qwen writes one concise, website-grounded paragraph here connecting your selected services to the prospect.]</div>"
        f"<p id=\"pv-invitation\">{html.escape(preview['invitation'])}</p>"
        f"<p id=\"pv-closing\">{html.escape(preview['closing'])}</p>"
        f"<p><strong id=\"pv-signature\">{html.escape(preview['signature'])}</strong></p>"
        + sig_logo_html +
        f"<div class=\"footer\" id=\"pv-footer\">{html.escape(preview['footer'])}</div>"
        "</div></section>"
        "<div class=\"actions\">"
        "<button type=\"submit\">Save setup &amp; open dashboard</button>"
        "</div></form>"
        "<section id=\"brand-logo\"><h2>Optional business logo (PNG)</h2>"
        "<p class=\"muted\">Upload a PNG logo (max 512 KB) to include in your outgoing HTML emails and dashboard sidebar. If omitted, emails send cleanly with text signature only.</p>"
        + logo_preview_html +
        "<form method=\"post\" action=\"/brand/upload-logo?next=/setup\" enctype=\"multipart/form-data\">"
        "<input type=\"file\" name=\"logo\" accept=\"image/png\" required>"
        "<div class=\"actions\"><button type=\"submit\" class=\"secondary\">Upload PNG logo</button></div></form>"
        + remove_logo_html +
        "</section>"
        "<form method=\"post\" action=\"/setup/skip\" style=\"margin-top:10px\">"
        "<button type=\"submit\" class=\"secondary\">Skip for now and open dashboard</button>"
        "</form>"
        + live_script +
        "</main></body></html>"
    )
    return html_doc
