"""Single-app office settings, stored locally with strict file permissions.

Gmail credentials and bank display details stay on the workstation.
"""
import html
import imaplib
import smtplib
import os
from pathlib import Path
import re
import tempfile

# Load-bearing embedded scripture integrity anchor (5 of 7)
_COVENANT_ANCHOR = "Matthew 7:24 — Therefore whosoever heareth these sayings of mine, and doeth them, I will liken him unto a wise man, which built his house upon a rock:"

HOME_CONFIG=Path.home()/".config"/"el-grande"/"desk.env"
BRAND_DIR=Path.home()/".local"/"share"/"el-grande"/"brand"
EDITABLE=("ABD_OWNER_REPORT_TO","ABD_IMAP_USER","ABD_IMAP_APP_PASSWORD",
          "ABD_BANK_NAME","ABD_BANK_LABEL","ABD_BANK_LAST4",
          "SMTP_EMAIL","SMTP_APP_PASSWORD","TEST_SEND_ADDRESS",
          "SMTP_HOST","SMTP_PORT","IMAP_HOST","IMAP_PORT",
          "OUTREACH_FROM_NAME","OUTREACH_TITLE","OUTREACH_BUSINESS_NAME",
          "OUTREACH_PHONE","OUTREACH_CONTACT_EMAIL",
          "OUTREACH_WEBSITE","OUTREACH_BOOKING_URL","OUTREACH_REPLY_NOTE",
          "OUTREACH_WHAT_YOU_SELL","OUTREACH_ANGLE","OUTREACH_AUTOSEND_ENABLED",
          "OUTREACH_DAILY_SEND_CAP","OUTREACH_AUTODRAFT_BATCH",
          "OUTREACH_DISCOVERY_ENABLED","OUTREACH_DISCOVERY_INTERVAL_HOURS",
          "OUTREACH_DISCOVERY_QUERIES","GOOGLE_PLACES_API_KEY",
          "TWILIO_ACCOUNT_SID","TWILIO_AUTH_TOKEN","TWILIO_FROM_NUMBER",
          "OUTREACH_DIALER_AGENT_PHONE","OUTREACH_DIALER_MODE",
          "OUTREACH_DIALER_DAILY_CAP","OUTREACH_DIALER_WHISPER",
          "EL_GRANDE_SETUP_COMPLETE","OUTREACH_SERVICES",
          "OUTREACH_TEMPLATE_GREETING","OUTREACH_TEMPLATE_INTRO",
          "OUTREACH_TEMPLATE_RESEARCH_INTRO","OUTREACH_TEMPLATE_INVITATION",
          "OUTREACH_TEMPLATE_CLOSING","OUTREACH_TEMPLATE_SUBJECTS","OUTREACH_TEMPLATE_QWEN_PREFIX",
          "OUTREACH_MODEL_INSTRUCTIONS","OUTREACH_TAGLINE",
          "OUTREACH_LOCATION","OUTREACH_LOGO_PATH",
          "EL_GRANDE_PARENT_NAME","EL_GRANDE_PARENT_SPLIT_PCT",
          "EL_GRANDE_TRADE_PRESET","EL_GRANDE_ITEM_LABEL",
          "EL_GRANDE_SUPPLIER_LINKS","EL_GRANDE_BACKUP_DIR","EL_GRANDE_PAYMENT_URL","EL_GRANDE_PAYMENT_LABEL",
          "POS_TAX_RATE_PCT","POS_REGISTER_NAME","POS_RECEIPT_FOOTER",
          "POS_PRINTER_MODE","POS_PRINTER_TARGET","POS_DRAWER_KICK",
          "PAYMENT_GATEWAY_DEFAULT","PAYMENT_RETURN_URL",
          "STRIPE_SECRET_KEY","SQUARE_ACCESS_TOKEN","SQUARE_LOCATION_ID","SQUARE_ENV",
          "PAYPAL_CLIENT_ID","PAYPAL_CLIENT_SECRET","PAYPAL_ENV",
          "EL_GRANDE_AUTO_INVOICE_ENABLED","EL_GRANDE_AUTO_ORDER_ENABLED",
          "EL_GRANDE_AUTO_APPT_REMINDERS","EL_GRANDE_AUTO_OVERDUE_REMINDERS",
          "EL_GRANDE_AUTO_RECURRING_ENABLED","EL_GRANDE_PUBLIC_BASE_URL")
TEMPLATE_TEXT_KEYS=frozenset({
    "OUTREACH_WHAT_YOU_SELL","OUTREACH_ANGLE","OUTREACH_REPLY_NOTE",
    "OUTREACH_SERVICES","OUTREACH_TEMPLATE_GREETING","OUTREACH_TEMPLATE_INTRO",
    "OUTREACH_TEMPLATE_RESEARCH_INTRO","OUTREACH_TEMPLATE_INVITATION",
    "OUTREACH_TEMPLATE_CLOSING","OUTREACH_TEMPLATE_SUBJECTS","OUTREACH_TEMPLATE_QWEN_PREFIX",
    "OUTREACH_MODEL_INSTRUCTIONS",
    "OUTREACH_DISCOVERY_QUERIES",
    "EL_GRANDE_SUPPLIER_LINKS",
})
DEFAULT_OWNER="isaiztomey7@gmail.com"
DEFAULT_BUSINESS="allbydevoll@gmail.com"

def existing():
    values={}
    if HOME_CONFIG.exists():
        for line in HOME_CONFIG.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                key,value=line.split("=",1)
                values[key]=value
    return values

def needs_setup(settings=None):
    """Return True on a fresh install until first-run onboarding is saved or skipped."""
    current=existing() if settings is None else settings
    return current.get("EL_GRANDE_SETUP_COMPLETE")=="0"


def _atomic_write_env(values):
    HOME_CONFIG.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(HOME_CONFIG.parent,0o700)
    fd,tmp=tempfile.mkstemp(prefix=".desk-",dir=HOME_CONFIG.parent)
    try:
        with os.fdopen(fd,"w") as out:
            for k,v in sorted(values.items()):
                if not re.fullmatch(r"[A-Z][A-Z0-9_]*",k):
                    raise ValueError("Invalid settings name")
                if any(c in v for c in ("\r","\n","'","\"","\\","%")):
                    raise ValueError("Invalid settings value")
                out.write(k+"="+v+"\n")
        os.chmod(tmp,0o600)
        os.replace(tmp,HOME_CONFIG)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    if os.environ.get("EL_GRANDE_ANDROID")=="1":
        try:
            import config as _outreach_cfg
            _outreach_cfg.reload_runtime_settings()
        except Exception:
            pass


def custom_logo_path(settings=None):
    """Return the user-uploaded PNG logo path if configured and present."""
    current=existing() if settings is None else settings
    configured=str(current.get("OUTREACH_LOGO_PATH") or os.environ.get("OUTREACH_LOGO_PATH") or "").strip()
    if configured:
        candidate=Path(configured)
        if candidate.is_file():
            return candidate
    default_logo=BRAND_DIR/"logo.png"
    if default_logo.is_file():
        return default_logo
    return None


def save_logo(png_bytes):
    """Validate and save a PNG logo locally with restrictive permissions."""
    if not isinstance(png_bytes,(bytes,bytearray)) or len(png_bytes)<24:
        raise ValueError("Choose a valid PNG image file")
    if len(png_bytes)>512*1024:
        raise ValueError("Logo PNG must be 512 KB or smaller")
    if not bytes(png_bytes).startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Only PNG images are supported for logos")
    BRAND_DIR.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(BRAND_DIR,0o700)
    target=BRAND_DIR/"logo.png"
    fd,tmp=tempfile.mkstemp(prefix=".logo-",suffix=".png",dir=BRAND_DIR)
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(png_bytes)
        os.chmod(tmp,0o600)
        os.replace(tmp,target)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    old=existing()
    old["OUTREACH_LOGO_PATH"]=str(target)
    _atomic_write_env(old)
    os.environ["OUTREACH_LOGO_PATH"]=str(target)
    return target


def remove_logo():
    """Remove any custom uploaded PNG logo and clear OUTREACH_LOGO_PATH."""
    target=BRAND_DIR/"logo.png"
    if target.exists():
        target.unlink()
    old=existing()
    if old.pop("OUTREACH_LOGO_PATH",None) is not None or HOME_CONFIG.exists():
        _atomic_write_env(old)
    os.environ.pop("OUTREACH_LOGO_PATH",None)


def test_email_connection(payload=None):
    """Verify SMTP STARTTLS and IMAP SSL login using submitted or saved credentials."""
    saved=existing()
    merged={**saved,**({k:v for k,v in (payload or {}).items() if str(v).strip()})}
    email_addr=str(merged.get("SMTP_EMAIL") or merged.get("ABD_IMAP_USER") or "").strip()
    password=str(merged.get("SMTP_APP_PASSWORD") or merged.get("ABD_IMAP_APP_PASSWORD") or "").replace(" ","").strip()
    if not email_addr or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email_addr):
        raise ValueError("Enter a valid email address before testing the connection")
    if not password:
        raise ValueError("Enter an email app password (or save one first) before testing")
    smtp_host=str(merged.get("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port_raw=str(merged.get("SMTP_PORT") or "587").strip()
    imap_host=str(merged.get("IMAP_HOST") or "imap.gmail.com").strip()
    imap_port_raw=str(merged.get("IMAP_PORT") or "993").strip()
    if not smtp_port_raw.isdecimal() or not 1<=int(smtp_port_raw)<=65535:
        raise ValueError("SMTP port must be between 1 and 65535")
    if not imap_port_raw.isdecimal() or not 1<=int(imap_port_raw)<=65535:
        raise ValueError("IMAP port must be between 1 and 65535")
    with smtplib.SMTP(smtp_host,int(smtp_port_raw),timeout=10) as client:
        client.ehlo()
        client.starttls()
        client.ehlo()
        client.login(email_addr,password)
    with imaplib.IMAP4_SSL(imap_host,int(imap_port_raw),timeout=10) as mailbox:
        mailbox.login(email_addr,password)
    return f"Verified SMTP ({smtp_host}) and IMAP ({imap_host}) login for {email_addr}."

def mark_setup_complete():
    """Mark first-run setup complete without requiring email fields first."""
    old=existing()
    old["EL_GRANDE_SETUP_COMPLETE"]="1"
    HOME_CONFIG.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(HOME_CONFIG.parent,0o700)
    fd,tmp=tempfile.mkstemp(prefix=".desk-",dir=HOME_CONFIG.parent)
    try:
        with os.fdopen(fd,"w") as out:
            for k,v in sorted(old.items()):
                if not re.fullmatch(r"[A-Z][A-Z0-9_]*",k):
                    raise ValueError("Invalid settings name")
                if any(c in v for c in ("\r","\n","'","\"","\\","%")):
                    raise ValueError("Invalid settings value")
                out.write(k+"="+v+"\n")
        os.chmod(tmp,0o600)
        os.replace(tmp,HOME_CONFIG)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    os.environ["EL_GRANDE_SETUP_COMPLETE"]="1"
    return old

def save(payload, *, _vault_authorized=False):
    """Update email fields while preserving other settings in the protected service file."""
    import owner_vault
    old=existing()
    vault_locked={}
    if not _vault_authorized and owner_vault.is_sealed_from_default_db():
        vault_locked=owner_vault.get_locked_settings_from_default_db()
        for lkey in owner_vault.OWNER_LOCKED_KEYS:
            if lkey in payload:
                submitted=str(payload.get(lkey,"") or "").strip()
                sealed_val=str(vault_locked.get(lkey,"") or "").strip()
                if submitted and submitted != sealed_val:
                    owner_vault.log_tamper_to_default_db(
                        "owner_setting_tamper_blocked",
                        lkey,
                        f"Blocked unauthorized attempt to change {lkey} via Settings/Setup",
                    )
                    raise PermissionError(
                        "Owner-locked settings can only be changed inside the Owner Vault (/owner-vault)."
                    )
    updates={}
    for key in EDITABLE:
        if key not in payload:continue
        v=str(payload[key]).strip()
        if key=="ABD_IMAP_APP_PASSWORD":
            v=v.replace(" ","") if v else old.get(key,"")
        elif key=="SMTP_APP_PASSWORD":
            v=v.replace(" ","") if v else old.get(key,"")
        elif key=="GOOGLE_PLACES_API_KEY":
            v=v if v else old.get(key,"")
        elif key in ("TWILIO_AUTH_TOKEN","STRIPE_SECRET_KEY","SQUARE_ACCESS_TOKEN","PAYPAL_CLIENT_SECRET"):
            v=v if v else old.get(key,"")
        elif key=="PAYMENT_GATEWAY_DEFAULT":
            if v and v not in ("stripe","square","paypal"):
                raise ValueError("Choose Stripe, Square, or PayPal as the default payment gateway")
        elif key=="EL_GRANDE_PUBLIC_BASE_URL":
            if value:
                u=urlsplit(value)
                if u.scheme not in ("http","https") or not u.netloc:
                    raise ValueError("Enter a valid public base URL starting with https:// or http://.")
                value=f"{u.scheme}://{u.netloc}"
        elif key in ("SQUARE_ENV","PAYPAL_ENV"):
            if v and v not in ("production","sandbox"):
                raise ValueError("Environment must be production or sandbox")
        elif key in ("EL_GRANDE_AUTO_INVOICE_ENABLED","EL_GRANDE_AUTO_ORDER_ENABLED","EL_GRANDE_AUTO_APPT_REMINDERS","EL_GRANDE_AUTO_OVERDUE_REMINDERS","EL_GRANDE_AUTO_RECURRING_ENABLED"):
            if v and v not in ("0","1"):
                raise ValueError("Automation toggle must be enabled or disabled")
        elif key=="PAYMENT_RETURN_URL":
            if v and not v.startswith("https://"):
                raise ValueError("Payment return URL must start with https://")
        elif key=="TWILIO_ACCOUNT_SID":
            if v and not re.fullmatch(r"AC[0-9a-fA-F]{32}",v):
                raise ValueError("Twilio Account SID must start with AC followed by 32 hex characters")
        elif key in ("TWILIO_FROM_NUMBER","OUTREACH_DIALER_AGENT_PHONE"):
            if v:
                digits=re.sub(r"\D","",v)
                if len(digits)<10 or len(digits)>15:
                    raise ValueError("Enter a valid 10-digit US phone number or E.164 (+1...) number")
        elif key=="OUTREACH_DIALER_MODE":
            if v and v not in ("prospect_first","agent_first"):
                raise ValueError("Dialer bridge mode must be prospect_first or agent_first")
        elif key=="OUTREACH_DIALER_DAILY_CAP":
            if v and (not v.isdecimal() or not 1<=int(v)<=500):
                raise ValueError("Daily call limit must be between 1 and 500")
        elif key=="OUTREACH_DIALER_WHISPER":
            if v and v not in ("0","1"):
                raise ValueError("Dialer call whisper must be enabled or disabled")
        elif key=="ABD_BANK_LAST4":
            if v and not re.fullmatch(r"[0-9]{4}",v):
                raise ValueError("Enter only the last four account digits")
        elif key in ("ABD_BANK_NAME","ABD_BANK_LABEL"):
            if len(v)>100:raise ValueError("Bank name or nickname is too long")
        elif key in ("SMTP_PORT","IMAP_PORT"):
            if not v.isdecimal() or not 1<=int(v)<=65535:
                raise ValueError("Mail server ports must be between 1 and 65535")
        elif key=="OUTREACH_AUTOSEND_ENABLED" and v not in ("0","1"):
            raise ValueError("Automatic email sending must be enabled or disabled")
        elif key=="OUTREACH_DAILY_SEND_CAP":
            if v and (not v.isdecimal() or not 1<=int(v)<=500):
                raise ValueError("Daily send limit must be between 1 and 500")
        elif key=="OUTREACH_AUTODRAFT_BATCH":
            if v and (not v.isdecimal() or not 1<=int(v)<=50):
                raise ValueError("Auto-draft batch size must be between 1 and 50")
        elif key=="OUTREACH_DISCOVERY_ENABLED" and v and v not in ("0","1"):
            raise ValueError("Automatic business discovery must be enabled or disabled")
        elif key=="OUTREACH_DISCOVERY_INTERVAL_HOURS":
            if v and (not v.isdecimal() or not 1<=int(v)<=168):
                raise ValueError("Discovery refresh interval must be between 1 and 168 hours")
        elif key=="EL_GRANDE_SETUP_COMPLETE" and v not in ("0","1"):
            raise ValueError("Setup completion flag must be 0 or 1")
        elif key=="EL_GRANDE_PARENT_SPLIT_PCT":
            import trade_config
            v=trade_config.format_pct(trade_config.parse_split_pct(v)) if v!="" else ""
        elif key=="EL_GRANDE_TRADE_PRESET":
            import trade_config
            if v and v not in trade_config.TRADE_PRESETS:
                raise ValueError("Choose a valid trade preset")
        elif key=="EL_GRANDE_PAYMENT_URL":
            import trade_config
            v=trade_config.validate_payment_url(v)
        elif key=="POS_TAX_RATE_PCT":
            if v:
                import pos_store
                pos_store.parse_tax_rate_bps(v)
        elif key=="POS_PRINTER_MODE":
            if v and v not in ("none","network","usb_device","usb_escpos"):
                raise ValueError("Choose none, network, usb_device, or usb_escpos for POS printer mode")
        elif key=="POS_DRAWER_KICK":
            if v and v not in ("0","1"):
                raise ValueError("POS cash drawer kick must be enabled or disabled")
        if key in TEMPLATE_TEXT_KEYS:
            sep="; " if key in ("EL_GRANDE_SUPPLIER_LINKS","OUTREACH_DISCOVERY_QUERIES") else (" || " if key in ("OUTREACH_TEMPLATE_INVITATION","OUTREACH_TEMPLATE_INTRO","OUTREACH_TEMPLATE_CLOSING") else " ")
            v=re.sub(r"\s*[\r\n]+\s*",sep,v).strip()
            if any(c in v for c in ("'","\"","\\","%")):
                raise ValueError("Template text cannot contain quotes, backslashes, or percent signs")
            if len(v)>800:raise ValueError("Template setting is too long (max 800 characters)")
        else:
            if any(c in v for c in ("\r","\n","'","\"","\\","%")):
                raise ValueError("Invalid characters in settings")
            if len(v)>320:raise ValueError("Setting too long")
        updates[key]=v
    if vault_locked:
        for lkey in owner_vault.ENV_MIRRORED_OWNER_KEYS:
            updates.pop(lkey, None)
            if vault_locked.get(lkey, "") != "":
                old[lkey] = vault_locked[lkey]
    owner=(vault_locked.get("ABD_OWNER_REPORT_TO") if vault_locked else None) or updates.get("ABD_OWNER_REPORT_TO") or old.get("ABD_OWNER_REPORT_TO") or updates.get("SMTP_EMAIL") or DEFAULT_OWNER
    business=updates.get("ABD_IMAP_USER") or old.get("ABD_IMAP_USER") or updates.get("SMTP_EMAIL") or DEFAULT_BUSINESS
    for address in (owner,business):
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",address):
            raise ValueError("Enter a valid email address")
    for key in ("SMTP_EMAIL","TEST_SEND_ADDRESS","OUTREACH_CONTACT_EMAIL"):
        address=updates.get(key,old.get(key,""))
        if address and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",address):
            raise ValueError("Enter a valid outreach email address")
    phone=updates.get("OUTREACH_PHONE",old.get("OUTREACH_PHONE",""))
    if phone and (not re.fullmatch(r"\+?[0-9(][0-9 .()\-]{5,24}",phone) or sum(c.isdigit() for c in phone)<7):
        raise ValueError("Enter the business phone with digits, spaces, parentheses, or hyphens")
    old.update(updates)
    old["ABD_OWNER_REPORT_TO"]=owner
    old["ABD_IMAP_USER"]=business
    old["ABD_REPORT_SMTP_USER"]=business
    # The same authorized business Gmail credential is used for incoming
    # service requests and outgoing completed-job notifications.
    old["ABD_REPORT_SMTP_APP_PASSWORD"]=old.get("ABD_IMAP_APP_PASSWORD","")
    HOME_CONFIG.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(HOME_CONFIG.parent,0o700)
    # Atomic replacement with restrictive permissions to avoid truncated settings
    fd,tmp=tempfile.mkstemp(prefix=".desk-",dir=HOME_CONFIG.parent)
    try:
        with os.fdopen(fd,"w") as out:
            for k,v in sorted(old.items()):
                if not re.fullmatch(r"[A-Z][A-Z0-9_]*",k):
                    raise ValueError("Invalid settings name")
                if any(c in v for c in ("\r","\n","'","\"","\\","%")):
                    raise ValueError("Invalid settings value")
                out.write(k+"="+v+"\n")
        os.chmod(tmp,0o600)
        os.replace(tmp,HOME_CONFIG)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    for key in ("ABD_OWNER_REPORT_TO","ABD_IMAP_USER","ABD_IMAP_APP_PASSWORD",
                "ABD_REPORT_SMTP_USER","ABD_REPORT_SMTP_APP_PASSWORD",
                "ABD_BANK_NAME","ABD_BANK_LABEL","ABD_BANK_LAST4",*EDITABLE):
        os.environ[key]=old.get(key,"")
    return old

def save_bank(payload):
    updates = {key:payload[key] for key in ("ABD_BANK_NAME","ABD_BANK_LABEL","ABD_BANK_LAST4") if key in payload}
    if not updates:raise ValueError("No bank settings supplied")
    return save(updates)

def test_gmail(email=None,credential=None):
    username=email or os.getenv("ABD_IMAP_USER","")
    secret=credential or os.getenv("ABD_IMAP_APP_PASSWORD","")
    if not username or not secret:raise ValueError("Connect the business Gmail account first")
    client=imaplib.IMAP4_SSL("imap.gmail.com",timeout=15)
    try:
        client.login(username,secret.replace(" ",""))
    finally:
        try:client.logout()
        except Exception:pass
    return True

def page(settings,status):
    import bank_connect
    import owner_vault
    vault_sealed = owner_vault.is_sealed_from_default_db()
    import mavis_theme
    provider_configured,provider_environment=bank_connect.ready()
    provider_options="".join('<option value="'+key+'"'+(' selected' if provider_environment==key else '')+'>'+label+'</option>' for key,label in (
       ("sandbox","Sandbox (testing)"),("development","Development"),("production","Production (real banks)")))
    escape=lambda v:html.escape(str(v or ""),quote=True)
    status_text={
        "saved":"Gmail connection settings saved.",
        "outreach-saved":"Email outreach settings saved; the local outreach service was restarted.",
        "outreach-failed":"Email settings could not be saved or the outreach service could not restart.",
        "connected":"Gmail login successful.",
        "failed":"Gmail login could not be verified.",
        "bank-saved":"Bank information saved.",
        "logo-saved":"Custom PNG logo saved.",
        "logo-removed":"Custom logo removed.",
        "logo-failed":"Logo upload failed. Choose a PNG image 512 KB or smaller.",
        "trade-saved":"Trade preset, supplier links, revenue split, and backup folder saved.",
        "pos-saved":"Point of Sale tax, receipt, and printer settings saved.",
        "pos-failed":"Could not save Point of Sale settings. Check tax rate (0-25%) and printer mode.",
        "gateways-saved":"Online payment gateway settings saved.",
        "gateways-failed":"Could not save payment gateway settings. Check return URL (must be https://) and fields.",
        "reminders-ran":("Checked and sent due appointment/overdue reminders.","ok"),
        "automation-saved":"Auto-invoicing and low-stock auto-ordering settings saved.",
        "automation-failed":"Could not save automation settings.",
        "trade-failed":"Could not save trade or split settings. Check that split percentage is between 0 and 100.",
        "backup-saved":"Local backup created successfully.",
        "backup-failed":"Could not create local backup. Check backup folder permissions.",
        "bank-failed":"Bank information could not be saved. Check the bank name and last four digits.",
        "plaid-saved":"Bank connection provider is configured.",
        "plaid-failed":"Bank connection needs valid provider credentials. You can still use the money ledger.",
    }.get(status,"")
    gmail_saved=bool(settings.get("ABD_IMAP_APP_PASSWORD"))
    bank_saved=bool(settings.get("ABD_BANK_NAME") or settings.get("ABD_BANK_LABEL"))
    gmail_label=("Gmail configured" if gmail_saved else "Add Gmail connection")
    bank_label=("Edit bank account" if bank_saved else "Add bank account")
    bank_display=escape(settings.get("ABD_BANK_NAME",""))
    if settings.get("ABD_BANK_LAST4"):
        bank_display+=(" •••• "+escape(settings["ABD_BANK_LAST4"]))
    page_html = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Settings | El Grande</title>
<style>
:root{color-scheme:light}
*{box-sizing:border-box}body{margin:0;background:#f5f7f6;color:#193634;font:15px/1.5 system-ui,sans-serif}
header{background:#123f3e;color:white;padding:22px max(24px,calc((100% - 800px)/2));font-weight:700;font-size:20px}
main{max-width:800px;margin:26px auto;padding:0 20px}a{color:#176961}
h1{font-size:25px}h2{font-size:19px;margin:0}
section{background:white;border:1px solid #dce6e2;border-radius:14px;padding:25px;margin:17px 0}
label{display:block;font-weight:600;font-size:13px;margin:14px 0 5px}
select{display:block;width:100%;padding:11px;border:1px solid #cbd8d5;border-radius:8px}input{display:block;width:100%;border:1px solid #cbd8d5;border-radius:8px;padding:11px;font:inherit}
button{background:#176961;color:white;border:0;border-radius:8px;padding:11px 17px;cursor:pointer;font-weight:700;margin-top:16px}
.muted{color:#647876}.notice{padding:12px;background:#e5f1ed;border-radius:8px}
p{line-height:1.6}.details{margin-top:10px}.details summary{cursor:pointer;padding:12px 16px;background:#176961;
border-radius:9px;color:white;font-weight:700;list-style:none;display:inline-block}
.details summary:focus-visible{outline:3px solid #e3ac40;outline-offset:3px}
.details[open] summary{margin-bottom:14px}.hint{font-size:13px;color:#647876}
</style></head><body>
<header>EL GRANDE</header><main><a href="/">← Back to dashboard</a> · <a href="/setup">Setup wizard</a> · <a href="/settings/templates">Email Templates</a> · <a href="/owner-vault">Owner Vault</a> · <a href="http://127.0.0.1:5050/prospects">Prospects &amp; Outreach</a><h1>Settings</h1>""" + (
        '<p class="notice">'+escape(status_text)+'</p>' if status_text else ""
    )+"""
<section><h2>Business Gmail</h2>
<p class="muted">Import customer requests and send completed-job reports. Optional; the shop works without Gmail.</p>
<details class="details"><summary>"""+escape(gmail_label)+"""</summary>
<form method="post" action="/settings/save">
<label>Business Gmail address<input name="ABD_IMAP_USER" type="email" required value=\""""+escape(settings.get("ABD_IMAP_USER",DEFAULT_BUSINESS))+""""></label>
"""+('<p class="hint"><strong>Owner report destination:</strong> Locked by <a href="/owner-vault">Owner Vault</a> (requires Owner Vault password and 48-character authorization key).</p>' if vault_sealed else '<label>Send completed-job reports to<input name="ABD_OWNER_REPORT_TO" type="email" required value="'+escape(settings.get("ABD_OWNER_REPORT_TO",DEFAULT_OWNER))+'"></label>')+"""
<label>Gmail app password<input name="ABD_IMAP_APP_PASSWORD" type="password" autocomplete="new-password" placeholder=\""""+("Saved — leave blank to keep" if gmail_saved else "Paste Gmail app password")+""""></label>
<p class="hint">Use a Google app password, not the normal Gmail password. <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener noreferrer">Google app passwords</a></p>
<button type="submit">Save Gmail connection</button></form>
<form method="post" action="/settings/test-gmail"><button type="submit">Test Gmail connection</button></form>
</details></section>
<section><h2>Bank account</h2>
<p class="muted">Keep the business bank's identifying details with the office settings.</p>
"""+('<p><strong>'+bank_display+'</strong></p>' if bank_saved else "")+"""
<details class="details"><summary>"""+escape(bank_label)+"""</summary>
<form method="post" action="/settings/save-bank">
<label>Bank name<input name="ABD_BANK_NAME" type="text" maxlength="100" value=\""""+escape(settings.get("ABD_BANK_NAME",""))+""""></label>
<label>Account nickname<input name="ABD_BANK_LABEL" type="text" maxlength="100" placeholder="Business checking" value=\""""+escape(settings.get("ABD_BANK_LABEL",""))+""""></label>
<label>Last four digits of account number<input name="ABD_BANK_LAST4" type="text" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" placeholder="1234" value=\""""+escape(settings.get("ABD_BANK_LAST4",""))+""""></label>

<p class="hint">No routing number or online banking password is required. This saves the bank account identity for office records; it is not an online bank sign-in.</p>
<button type="submit">Save bank account</button></form></details></section>
<section><h2>Connect to your bank</h2>
<p class="muted">Link an actual financial institution, view balances, and import money in and out. Existing manual cashbook entries remain available.</p>
"""+('<p><strong>Bank provider configured ('+escape(provider_environment)+')</strong></p>' if provider_configured else "")+"""
<details class="details"><summary>"""+("Edit connection" if provider_configured else "Set up bank connection")+"""</summary>
<form method="post" action="/bank/provider-settings">
<label>Plaid client ID<input name="client_id" type="text" autocomplete="off" placeholder="Provided by Plaid" maxlength="128"></label>
<label>Plaid secret<input name="secret" type="password" autocomplete="new-password" maxlength="256" placeholder="Enter secret, or leave blank to keep it"></label>
<label>Connection environment<select name="environment">
"""+provider_options+"""
</select></label><p class="hint">This connector needs a Plaid developer account. The bank password is entered only in the bank's authorization flow, never here.</p>
<button type="submit">Save provider connection</button></form></details>
<p><a href="/bank">Open money ledger and bank connections</a></p>
</section>
</main></body></html>"""
    import backup_manager
    import outreach_settings
    import readiness
    import trade_config
    split_cfg=trade_config.revenue_split(settings)
    trade_cfg=trade_config.current_trade(settings)
    bak_info=backup_manager.status_summary(settings=settings)
    preset_opts="".join(
        f'<option value="{escape(k)}"'+(" selected" if k==trade_cfg["preset"] else "")+f'>{escape(v["label"])}</option>'
        for k,v in trade_config.TRADE_PRESETS.items()
    )
    trade_and_backup_html=(
        '<section id="trade-and-split"><h2>Trade, supplier links &amp; revenue split</h2>'
        '<p class="muted">Tailor job labels and supplier shortcuts to your trade, and set an optional parent-company revenue split (set to 0 for a standalone business).</p>'
        '<form method="post" action="/settings/save-trade">'
        '<label>Trade preset<select name="EL_GRANDE_TRADE_PRESET">'+preset_opts+'</select></label>'
        '<label>Job item label override (optional)<input name="EL_GRANDE_ITEM_LABEL" type="text" placeholder="'+escape(trade_cfg["item_label"])+'" value="'+escape(settings.get("EL_GRANDE_ITEM_LABEL",""))+'"></label>'
        '<label>Custom supplier links (optional)<input name="EL_GRANDE_SUPPLIER_LINKS" type="text" placeholder="SupplyHouse|https://www.supplyhouse.com; Ferguson|https://www.ferguson.com" value="'+escape(settings.get("EL_GRANDE_SUPPLIER_LINKS",""))+'"></label>'
        '<p class="hint">Format: Name|https://url separated by semicolons. Leave blank to use the trade preset links.</p>'
        + ('<p class="hint"><strong>Parent company &amp; revenue split:</strong> Locked by <a href="/owner-vault">Owner Vault</a> (requires Owner Vault password and 48-character authorization key).</p>' if vault_sealed else '<label>Parent company name (optional)<input name="EL_GRANDE_PARENT_NAME" type="text" placeholder="Tomey General" value="'+escape(settings.get("EL_GRANDE_PARENT_NAME",""))+'"></label><label>Parent revenue split % (0 = standalone business)<input name="EL_GRANDE_PARENT_SPLIT_PCT" type="number" min="0" max="100" step="0.5" value="'+escape(settings.get("EL_GRANDE_PARENT_SPLIT_PCT",split_cfg["parent_pct_label"]))+'"></label>')
        + '<label>Online "Pay Now" link for invoices (optional)<input name="EL_GRANDE_PAYMENT_URL" type="url" placeholder="https://buy.stripe.com/... or https://square.link/... or https://paypal.me/..." value="'+escape(settings.get("EL_GRANDE_PAYMENT_URL",""))+'"></label>'
        '<p class="hint">Must start with https://. Added automatically to PDF invoices, invoice emails, and payment reminders. Optional placeholders: {invoice} and {amount}.</p>'
        '<label>Online payment link label (optional)<input name="EL_GRANDE_PAYMENT_LABEL" type="text" placeholder="Pay online by card" value="'+escape(settings.get("EL_GRANDE_PAYMENT_LABEL",""))+'"></label>'
        '<label>Automatic daily backup folder (optional)<input name="EL_GRANDE_BACKUP_DIR" type="text" placeholder="'+escape(str(backup_manager.DEFAULT_BACKUP_DIR))+'" value="'+escape(settings.get("EL_GRANDE_BACKUP_DIR",""))+'"></label>'
        '<p class="hint">Point this at a USB drive or cloud-synced folder for off-device safety. Passwords and secrets are never included in backup files.</p>'
        '<button type="submit">Save trade, payments &amp; backup settings</button></form></section>'
        '<section id="backups"><h2>Local backups &amp; year-end tax export</h2>'
        '<p class="muted">El Grande automatically backs up your jobs database, PDF invoices, logo, and non-secret settings once a day (keeping the last 14 copies).</p>'
        '<p><strong>Backup folder:</strong> '+escape(bak_info["dir"])+'<br>'
        '<strong>Saved backups:</strong> '+str(bak_info["count"])+' · <strong>Latest:</strong> '+escape(bak_info["latest_time"])+'</p>'
        '<form method="post" action="/backup/run" style="display:inline-block;margin-right:10px">'
        '<button type="submit">Run backup now</button></form>'
        '<a href="/backup/download" style="display:inline-block;padding:11px 17px;border:1px solid #176961;border-radius:8px;font-weight:700;text-decoration:none;margin-right:10px">Download full backup (.zip)</a>'
        '<a href="/reports/accountant" style="display:inline-block;padding:11px 17px;border:1px solid #176961;border-radius:8px;font-weight:700;text-decoration:none">Year-end accountant export</a>'
        '</section>'
    )
    page_html=page_html.replace("<section><h2>Business Gmail</h2>",readiness.render_html(settings)+"<section><h2>Business Gmail</h2>",1)
    import pos_store
    pos_cfg=pos_store.current_pos_settings(settings)
    printer_opts="".join(
        f'<option value="{escape(k)}"'+(" selected" if k==pos_cfg["printer_mode"] else "")+f'>{escape(lbl)}</option>'
        for k,lbl in (
            ("none","Browser print only (standard / 80mm thermal via OS print)"),
            ("network","Network ESC/POS thermal printer (TCP IP:9100)"),
            ("usb_device","Direct Linux USB thermal printer (/dev/usb/lp0)"),
            ("usb_escpos","USB ESC/POS via python-escpos (VendorID:ProductID)"),
        )
    )
    drawer_opts=(
        '<option value="0"'+("" if pos_cfg["drawer_kick"] else " selected")+'>Do not auto-open drawer</option>'
        '<option value="1"'+(" selected" if pos_cfg["drawer_kick"] else "")+'>Kick cash drawer on thermal receipt print</option>'
    )
    pos_settings_html=(
        '<section id="pos-settings"><h2>Point of Sale &amp; Thermal Printer</h2>'
        '<p class="muted">Configure local sales tax, register name, receipt footer, and optional ESC/POS thermal receipt printer / cash drawer.</p>'
        '<form method="post" action="/settings/save-pos">'
        '<label>Register name<input name="POS_REGISTER_NAME" type="text" maxlength="60" value="'+escape(pos_cfg["register_name"])+'"></label>'
        '<label>Sales tax rate (%)<input name="POS_TAX_RATE_PCT" type="number" min="0" max="25" step="0.01" value="'+escape(pos_cfg["tax_rate_pct"])+'"></label>'
        '<label>Receipt footer message<input name="POS_RECEIPT_FOOTER" type="text" maxlength="200" value="'+escape(pos_cfg["receipt_footer"])+'"></label>'
        '<label>Thermal receipt printer mode<select name="POS_PRINTER_MODE">'+printer_opts+'</select></label>'
        '<label>Printer address / device (optional)<input name="POS_PRINTER_TARGET" type="text" maxlength="120" placeholder="192.168.1.200:9100 or /dev/usb/lp0 or 0x04b8:0x0202" value="'+escape(pos_cfg["printer_target"])+'"></label>'
        '<label>Cash drawer kick<select name="POS_DRAWER_KICK">'+drawer_opts+'</select></label>'
        '<button type="submit">Save Point of Sale settings</button></form>'
        '<p style="margin-top:10px"><a href="/pos">Open Point of Sale register</a></p>'
        '</section>'
    )
    import payment_gateways
    gw_info=payment_gateways.configured_providers(settings)
    gw_default=settings.get("PAYMENT_GATEWAY_DEFAULT","")
    gw_def_opts="".join(
        f'<option value="{escape(k)}"'+(" selected" if k==gw_default else "")+f'>{escape(lbl)}</option>'
        for k,lbl in (("","Auto (first connected gateway)"),("stripe","Stripe"),("square","Square"),("paypal","PayPal"))
    )
    sq_env=settings.get("SQUARE_ENV","production")
    pp_env=settings.get("PAYPAL_ENV","production")
    env_opts=lambda cur: (
        '<option value="production"'+(" selected" if cur!="sandbox" else "")+'>Production (live charges)</option>'
        '<option value="sandbox"'+(" selected" if cur=="sandbox" else "")+'>Sandbox (testing)</option>'
    )
    gw_status_bits=[
        f'{payment_gateways.PROVIDER_LABELS[k]}: {"Connected" if gw_info["ready"][k] else "Not set"}'
        for k in payment_gateways.PROVIDERS
    ]
    gateways_html=(
        '<section id="payment-gateways"><h2>Online Payment Gateways (Stripe, Square &amp; PayPal)</h2>'
        '<p class="muted">Connect Stripe, Square, or PayPal to generate live per-invoice and POS checkout links and automatically mark invoices Paid when customers complete checkout.</p>'
        '<p><strong>Status:</strong> '+escape(" · ".join(gw_status_bits))+'</p>'
        '<form method="post" action="/settings/save-gateways">'
        '<label>Default gateway<select name="PAYMENT_GATEWAY_DEFAULT">'+gw_def_opts+'</select></label>'
        '<label>Return URL after payment (optional, https://)<input name="PAYMENT_RETURN_URL" type="url" placeholder="https://your-business-site.com/thank-you" value="'+escape(settings.get("PAYMENT_RETURN_URL",""))+'"></label>'
        '<label>Stripe Secret Key (sk_live_... or sk_test_...)<input name="STRIPE_SECRET_KEY" type="password" autocomplete="new-password" placeholder="'+("Saved — leave blank to keep" if settings.get("STRIPE_SECRET_KEY") else "Paste Stripe secret key")+'"></label>'
        '<label>Square Access Token<input name="SQUARE_ACCESS_TOKEN" type="password" autocomplete="new-password" placeholder="'+("Saved — leave blank to keep" if settings.get("SQUARE_ACCESS_TOKEN") else "Paste Square access token")+'"></label>'
        '<label>Square Location ID<input name="SQUARE_LOCATION_ID" type="text" placeholder="L..." value="'+escape(settings.get("SQUARE_LOCATION_ID",""))+'"></label>'
        '<label>Square Environment<select name="SQUARE_ENV">'+env_opts(sq_env)+'</select></label>'
        '<label>PayPal Client ID<input name="PAYPAL_CLIENT_ID" type="text" placeholder="PayPal REST app Client ID" value="'+escape(settings.get("PAYPAL_CLIENT_ID",""))+'"></label>'
        '<label>PayPal Client Secret<input name="PAYPAL_CLIENT_SECRET" type="password" autocomplete="new-password" placeholder="'+("Saved — leave blank to keep" if settings.get("PAYPAL_CLIENT_SECRET") else "Paste PayPal client secret")+'"></label>'
        '<label>PayPal Environment<select name="PAYPAL_ENV">'+env_opts(pp_env)+'</select></label>'
        '<button type="submit">Save payment gateway settings</button></form>'
        '<form method="post" action="/payments/sync" style="margin-top:10px"><button type="submit">Sync pending online payments now</button></form>'
        '</section>'
    )
    auto_inv_on=settings.get("EL_GRANDE_AUTO_INVOICE_ENABLED","0")=="1"
    auto_ord_on=settings.get("EL_GRANDE_AUTO_ORDER_ENABLED","0")=="1"
    auto_appt_on=settings.get("EL_GRANDE_AUTO_APPT_REMINDERS","0")=="1"
    auto_over_on=settings.get("EL_GRANDE_AUTO_OVERDUE_REMINDERS","0")=="1"
    auto_rec_on=settings.get("EL_GRANDE_AUTO_RECURRING_ENABLED","0")=="1"
    automation_html=(
        '<section id="automation-settings"><h2>Automatic Invoicing, Reminders &amp; Reordering</h2>'
        '<p class="muted">Put invoicing, 24-hour appointment reminders, 7/14/30-day overdue payment nudges, recurring maintenance plans, and low-stock vendor POs on autopilot.</p>'
        '<form method="post" action="/settings/save-automation">'
        '<label>Auto-send invoice when a job is finished (emails PDF, or texts SMS if no email)<select name="EL_GRANDE_AUTO_INVOICE_ENABLED">'
        '<option value="0"'+("" if auto_inv_on else " selected")+'>Manual (send on button click or per-job checkbox)</option>'
        '<option value="1"'+(" selected" if auto_inv_on else "")+'>Automatic (email PDF invoice, or text via Twilio SMS if no email)</option>'
        '</select></label>'
        '<label>24-hour upcoming appointment reminders (Email / SMS fallback)<select name="EL_GRANDE_AUTO_APPT_REMINDERS">'
        '<option value="0"'+("" if auto_appt_on else " selected")+'>Disabled</option>'
        '<option value="1"'+(" selected" if auto_appt_on else "")+'>Enabled (automatically remind customers the day before)</option>'
        '</select></label>'
        '<label>Overdue unpaid invoice reminders at 7, 14, and 30 days (Email / SMS fallback)<select name="EL_GRANDE_AUTO_OVERDUE_REMINDERS">'
        '<option value="0"'+("" if auto_over_on else " selected")+'>Disabled</option>'
        '<option value="1"'+(" selected" if auto_over_on else "")+'>Enabled (polite reminders with live pay link)</option>'
        '</select></label>'
        '<label>Auto-generate due Recurring Service Plan jobs daily<select name="EL_GRANDE_AUTO_RECURRING_ENABLED">'
        '<option value="0"'+("" if auto_rec_on else " selected")+'>Manual run</option>'
        '<option value="1"'+(" selected" if auto_rec_on else "")+'>Enabled (automatically create scheduled tickets when due)</option>'
        '</select></label>'
        '<label>Auto-order low stock when POS sales or adjustments drop inventory<select name="EL_GRANDE_AUTO_ORDER_ENABLED">'
        '<option value="0"'+("" if auto_ord_on else " selected")+'>Manual / Alerts only</option>'
        '<option value="1"'+(" selected" if auto_ord_on else "")+'>Automatic (create vendor Purchase Orders &amp; optionally email vendors)</option>'
        '</select></label>'
        '<label>Public shop URL for customer quote approval links (optional)<input name="EL_GRANDE_PUBLIC_BASE_URL" type="url" placeholder="https://shop.yourdomain.com" value="'+escape(settings.get("EL_GRANDE_PUBLIC_BASE_URL",""))+'"></label>'
        '<button type="submit">Save automation settings</button></form>'
        '<form method="post" action="/automation/reminders/run" style="margin-top:10px"><button type="submit" class="action secondary">Run due appointment &amp; overdue reminders now</button></form>'
        '<p style="margin-top:10px"><a href="/inventory/reorder">Manage item reorder levels</a> &middot; <a href="/recurring">Manage recurring service plans</a> &middot; <a href="/staff">Manage staff roles &amp; audit log</a></p>'
        '</section>'
    )
    page_html=page_html.replace("</main>",trade_and_backup_html+gateways_html+automation_html+pos_settings_html+outreach_settings.section(settings)+"</main>")
    return page_html.replace("</style>","</style><style>"+mavis_theme.CSS+"</style>")
