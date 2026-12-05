"""Saved email template library for El Grande outreach campaigns.

Stores user-created outreach templates alongside built-in starter presets in
``~/.config/el-grande/email_templates.json`` (derived dynamically from
``office_settings.HOME_CONFIG`` so tests stay isolated). Activating any
template writes the corresponding ``OUTREACH_TEMPLATE_*`` settings into
``desk.env`` via ``office_settings.save()`` without touching owner-locked keys.
"""
from __future__ import annotations

import html
import json
import os
import re
import tempfile
import time
from pathlib import Path

import mavis_theme
import office_settings

TEMPLATE_FIELD_MAP = (
    ("greeting", "OUTREACH_TEMPLATE_GREETING"),
    ("intro", "OUTREACH_TEMPLATE_INTRO"),
    ("research_intro", "OUTREACH_TEMPLATE_RESEARCH_INTRO"),
    ("invitation", "OUTREACH_TEMPLATE_INVITATION"),
    ("closing", "OUTREACH_TEMPLATE_CLOSING"),
    ("subjects", "OUTREACH_TEMPLATE_SUBJECTS"),
    ("model_instructions", "OUTREACH_MODEL_INSTRUCTIONS"),
    ("reply_note", "OUTREACH_REPLY_NOTE"),
    ("qwen_prefix", "OUTREACH_TEMPLATE_QWEN_PREFIX"),
)

_FORBIDDEN_CHARS = ("'", '"', "\\", "%")
_MULTILINE_FIELDS = frozenset(("intro", "invitation", "closing"))
_BARE_QWEN_TAGS = frozenset((
    "qwen",
    "qwen_paragraph",
    "qwen paragraph",
    "qwen_benefit",
    "qwen benefit",
    "benefit",
    "tailored_benefit",
    "tailored benefit",
    "ai",
    "ai_paragraph",
    "ai paragraph",
))
_BRACKET_SLOT_RE = re.compile(r"\[([^\[\]]+)\]")

BUILTIN_TEMPLATES: tuple[dict, ...] = (
    {
        "id": "first-contact-local",
        "name": "Standard First-Contact Outreach",
        "category": "Local Services",
        "description": "Direct neighborly first contact with greeting, company intro, Qwen service fit, contact options, and closing.",
        "greeting": "Hi, this is {sender} from {company}.",
        "intro": "We are a {tagline} based in {location}, serving the local area with {services}.",
        "research_intro": "We were looking at your website, and we believe that we would be able to help you out with:",
        "invitation": (
            "If any of this interests you, and you would like to get in touch with us, "
            "feel free to choose from our many options: || "
            "You can reply to this email ({email}) || "
            "Call us at {phone} || "
            "Or get a hold of us through our website at {website}"
        ),
        "closing": "Thank you, and have a blessed day.",
        "subjects": "a local service question | following up | closing the loop",
        "model_instructions": "",
        "reply_note": "Not a fit? Just reply UNSUBSCRIBE and we will remove your address immediately.",
        "qwen_prefix": "For {prospect_name},",
        "builtin": True,
    },
    {
        "id": "contractors-trades",
        "name": "Contractors, Builders & Trade Shops",
        "category": "Trades & Contractors",
        "description": "Straight-shooting outreach for builders, mechanics, shops, and commercial crews.",
        "greeting": "Hi, this is {sender} with {company}.",
        "intro": "We are a {tagline} serving {location} with {services} for local contractors, crews, and job sites.",
        "research_intro": "We took a look at your website, and we believe we could support your crew and projects with:",
        "invitation": (
            "If you ever want an extra local hand or a straightforward quote, reach us whichever way is easiest: || "
            "Reply to this email ({email}) || "
            "Call us at {phone} || "
            "Visit our website at {website}"
        ),
        "closing": "Thank you for your time, and have a blessed day.",
        "subjects": "local support for your crew | quick follow-up | here whenever you need a hand",
        "model_instructions": "Focus on practical job-site, shop, or fleet support in plain, direct language.",
        "reply_note": "Not a fit? Just reply UNSUBSCRIBE and we will remove your address immediately.",
        "qwen_prefix": "For {prospect_name},",
        "builtin": True,
    },
    {
        "id": "retail-storefronts",
        "name": "Retail Stores, Offices & Local Shops",
        "category": "Retail & Storefronts",
        "description": "Friendly outreach built for customer-facing stores, offices, and small businesses.",
        "greeting": "Hello, this is {sender} from {company}.",
        "intro": "We are a {tagline} right here in {location}, helping local storefronts and offices with {services}.",
        "research_intro": "We were looking through your website, and we believe we could help your team out with:",
        "invitation": (
            "If any of this could be helpful for your location, feel free to get in touch whenever convenient: || "
            "Reply directly to this email ({email}) || "
            "Call us at {phone} || "
            "Message us through our website at {website}"
        ),
        "closing": "Thank you, and have a blessed day.",
        "subjects": "local help for your storefront | checking back in | closing the loop",
        "model_instructions": "Keep the tone warm and emphasize reliable scheduling that will not disrupt customers or staff.",
        "reply_note": "Not a fit? Just reply UNSUBSCRIBE and we will remove your address immediately.",
        "qwen_prefix": "For {prospect_name},",
        "builtin": True,
    },
    {
        "id": "property-facilities",
        "name": "Property Managers & Commercial Facilities",
        "category": "Property & Facilities",
        "description": "Tailored for landlords, multi-unit properties, warehouses, and facility managers.",
        "greeting": "Hello, this is {sender} from {company}.",
        "intro": "We are a {tagline} based in {location}, providing {services} for commercial properties and local facilities.",
        "research_intro": "We reviewed your website, and we believe our team could help keep your properties running smoothly with:",
        "invitation": (
            "If you would like to keep us on file as a local vendor or request an estimate, you can reach us here: || "
            "Reply to this email ({email}) || "
            "Call us at {phone} || "
            "Reach us online at {website}"
        ),
        "closing": "Thank you for your time, and have a blessed day.",
        "subjects": "local vendor support for your properties | following up on vendor info | closing the loop",
        "model_instructions": "Highlight dependable upkeep, clear scheduling, and single-point local reliability for facilities.",
        "reply_note": "Not a fit? Just reply UNSUBSCRIBE and we will remove your address immediately.",
        "qwen_prefix": "For {prospect_name},",
        "builtin": True,
    },
    {
        "id": "warm-neighbor",
        "name": "Short Neighborly Introduction",
        "category": "General / Quick Intro",
        "description": "Compact, low-pressure local introduction for broad community outreach.",
        "greeting": "Hi, this is {sender} over at {company}.",
        "intro": "We are a local {tagline} in {location} offering {services}.",
        "research_intro": "We came across your website, and we believe we could help you out with:",
        "invitation": (
            "No pressure at all, and if you would ever like to talk or get a quote: || "
            "Just reply to this email ({email}) || "
            "Give us a call at {phone} || "
            "Stop by our website at {website}"
        ),
        "closing": "Thank you, and have a blessed day.",
        "subjects": "quick hello from a local neighbor | following up | closing the loop",
        "model_instructions": "Keep the paragraph extra brief (two short sentences) and conversational.",
        "reply_note": "Not a fit? Just reply UNSUBSCRIBE and we will remove your address immediately.",
        "qwen_prefix": "For {prospect_name},",
        "builtin": True,
    },
)

BUILTIN_IDS = frozenset(t["id"] for t in BUILTIN_TEMPLATES)


def _store_path() -> Path:
    return office_settings.HOME_CONFIG.parent / "email_templates.json"


def _normalize_text(field: str, value: str) -> str:
    raw = str(value or "").strip()
    if field in _MULTILINE_FIELDS:
        raw = re.sub(r"\s*[\r\n]+\s*", " || ", raw).strip()
    else:
        raw = re.sub(r"\s*[\r\n]+\s*", " ", raw).strip()
    return raw


def _to_multiline(value: str) -> str:
    return "\n".join(
        part.strip()
        for part in re.split(r"\s*\|\|\s*|\r?\n", str(value or ""))
        if part.strip()
    )


def _validate_field(field: str, value: str, *, required: bool = False) -> str:
    clean = _normalize_text(field, value)
    if required and not clean:
        raise ValueError(f"Template {field.replace('_', ' ')} is required")
    if any(ch in clean for ch in _FORBIDDEN_CHARS):
        raise ValueError("Template text cannot contain quotes, backslashes, or percent signs")
    max_len = 160 if field == "qwen_prefix" else (320 if field == "reply_note" else 800)
    if len(clean) > max_len:
        raise ValueError(f"Template {field.replace('_', ' ')} is too long (max {max_len} characters)")
    return clean


def _slugify(name: str, existing_ids: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "template"
    candidate = base
    suffix = 2
    while candidate in existing_ids or candidate in BUILTIN_IDS:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _load_custom() -> list[dict]:
    path = _store_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    items: list[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        tid = str(entry.get("id") or "").strip()
        name = str(entry.get("name") or "").strip()
        if not tid or not name or tid in BUILTIN_IDS:
            continue
        item = {
            "id": tid,
            "name": name,
            "category": str(entry.get("category") or "Custom").strip(),
            "description": str(entry.get("description") or "").strip(),
            "builtin": False,
            "updated_at": str(entry.get("updated_at") or ""),
        }
        for field, _ in TEMPLATE_FIELD_MAP:
            item[field] = str(entry.get(field) or "")
        items.append(item)
    return items


def _save_custom(items: list[dict]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=".templates-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(items, out, indent=2, ensure_ascii=False)
            out.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _matches_settings(tpl: dict, settings: dict) -> bool:
    for field, env_key in TEMPLATE_FIELD_MAP[:6]:
        if _normalize_text(field, settings.get(env_key, "")) != _normalize_text(field, tpl.get(field, "")):
            return False
    cur_prefix = _normalize_text("qwen_prefix", settings.get("OUTREACH_TEMPLATE_QWEN_PREFIX", ""))
    tpl_prefix = _normalize_text("qwen_prefix", tpl.get("qwen_prefix", ""))
    if cur_prefix and tpl_prefix and cur_prefix != tpl_prefix:
        return False
    return True


def list_templates(settings: dict | None = None) -> list[dict]:
    """Return built-in starter templates plus user-saved custom templates."""
    current = office_settings.existing() if settings is None else settings
    combined = [dict(t) for t in BUILTIN_TEMPLATES] + _load_custom()
    matched_any = False
    for tpl in combined:
        is_active = _matches_settings(tpl, current)
        tpl["active"] = is_active
        if is_active:
            matched_any = True
    if not matched_any and not any(str(current.get(k) or "").strip() for _, k in TEMPLATE_FIELD_MAP[:5]):
        combined[0]["active"] = True
    return combined


def active_template_name(settings: dict | None = None) -> str:
    for tpl in list_templates(settings):
        if tpl.get("active"):
            return tpl["name"]
    return "Custom (edited in Settings)"


def get_template(template_id: str) -> dict | None:
    tid = str(template_id or "").strip()
    if not tid:
        return None
    for tpl in BUILTIN_TEMPLATES:
        if tpl["id"] == tid:
            return dict(tpl)
    for tpl in _load_custom():
        if tpl["id"] == tid:
            return dict(tpl)
    return None


def _parse_qwen_slot(slot_text: str) -> tuple[str, str]:
    """Extract (qwen_prefix, model_instructions) from a [bracketed] Qwen slot."""
    clean = re.sub(r"\s+", " ", str(slot_text or "")).strip()
    if not clean or clean.lower() in _BARE_QWEN_TAGS:
        return "For {prospect_name},", ""
    if "|" in clean:
        left, right = clean.split("|", 1)
        prefix = left.strip() or "For {prospect_name},"
        return prefix, right.strip()
    lead_match = re.match(r"^([^,:]{2,120}[,:])\s*(.*)$", clean)
    if lead_match:
        candidate = lead_match.group(1).strip()
        rest = lead_match.group(2).strip()
        if "{prospect_name}" in candidate or "{business_name}" in candidate or candidate.lower().startswith("for "):
            return candidate, rest
    if "{prospect_name}" in clean and len(clean) <= 120:
        return clean, ""
    return "For {prospect_name},", clean


def parse_bracketed_template(raw_text: str) -> dict:
    """Parse a full email template with one [bracketed] Qwen slot into structured fields.

    Everything outside the single ``[...]`` block stays locked verbatim for the
    deterministic controller; the text inside ``[...]`` configures Qwen's
    assistant-prefilled opening prefix and optional writing instructions.
    """
    text = str(raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ValueError("Paste or upload an email template with one [bracketed] paragraph for Qwen.")

    matches = [
        m for m in _BRACKET_SLOT_RE.finditer(text)
        if m.group(1).strip().upper() != "BOOK_LINK"
    ]
    if not matches:
        raise ValueError(
            "Include exactly one [bracketed] paragraph slot where Qwen should write "
            "(for example: [For {prospect_name}, explain how our services fit their website])."
        )
    if len(matches) > 1:
        raise ValueError(
            "Use only one [bracketed] slot for Qwen. Everything outside those brackets is filled verbatim by the controller."
        )

    slot = matches[0]
    before = text[:slot.start()].strip()
    after = text[slot.end():].strip()
    qwen_prefix, model_instructions = _parse_qwen_slot(slot.group(1))

    before_paras = [p.strip() for p in re.split(r"\n\s*\n+", before) if p.strip()]
    if len(before_paras) == 1:
        lines = [ln.strip() for ln in before_paras[0].splitlines() if ln.strip()]
        if len(lines) < 2:
            raise ValueError(
                "Include both a greeting line and a company introduction paragraph above the [bracketed] Qwen slot."
            )
        greeting = lines[0]
        intro = " || ".join(lines[1:])
        research_intro = ""
    elif len(before_paras) == 2:
        greeting = re.sub(r"\s*\n+\s*", " ", before_paras[0]).strip()
        intro = _normalize_text("intro", before_paras[1])
        research_intro = ""
    elif len(before_paras) >= 3:
        greeting = re.sub(r"\s*\n+\s*", " ", before_paras[0]).strip()
        intro = " || ".join(_normalize_text("intro", p) for p in before_paras[1:-1] if p.strip())
        research_intro = re.sub(r"\s*\n+\s*", " ", before_paras[-1]).strip()
    else:
        raise ValueError(
            "Include a greeting line and a company introduction paragraph above the [bracketed] Qwen slot."
        )

    after_paras = [p.strip() for p in re.split(r"\n\s*\n+", after) if p.strip()]
    if not after_paras:
        raise ValueError("Include a closing paragraph below the [bracketed] Qwen slot.")
    if len(after_paras) == 1:
        invitation = ""
        closing = _normalize_text("closing", after_paras[0])
    else:
        invitation = " || ".join(_normalize_text("invitation", p) for p in after_paras[:-1] if p.strip())
        closing = _normalize_text("closing", after_paras[-1])

    return {
        "greeting": greeting,
        "intro": intro,
        "research_intro": research_intro,
        "invitation": invitation,
        "closing": closing,
        "qwen_prefix": qwen_prefix,
        "model_instructions": model_instructions,
    }


def import_bracketed_template(payload: dict) -> dict:
    """Parse an uploaded or pasted bracketed template and save it to the library."""
    parsed = parse_bracketed_template(str(payload.get("bracketed_text") or ""))
    merged = {
        "id": payload.get("id", ""),
        "name": payload.get("name", ""),
        "category": payload.get("category") or "Uploaded Template",
        "description": payload.get("description") or "Imported bracketed template (controller-locked outside [Qwen] slot).",
        "subjects": payload.get("subjects", ""),
        "reply_note": payload.get("reply_note", ""),
        **parsed,
    }
    return save_template(merged)


def save_template(payload: dict) -> dict:
    """Validate and create or update a custom email template."""
    name = re.sub(r"\s+", " ", str(payload.get("name") or "")).strip()
    if not name or len(name) > 80:
        raise ValueError("Template name must be between 1 and 80 characters")
    category = re.sub(r"\s+", " ", str(payload.get("category") or "Custom")).strip()
    if len(category) > 60:
        raise ValueError("Template category must be 60 characters or fewer")
    description = re.sub(r"\s+", " ", str(payload.get("description") or "")).strip()
    if len(description) > 200:
        raise ValueError("Template description must be 200 characters or fewer")

    validated = {}
    required_fields = {"greeting", "intro", "closing"}
    for field, _ in TEMPLATE_FIELD_MAP:
        validated[field] = _validate_field(
            field, payload.get(field, ""), required=(field in required_fields)
        )
    if not validated["subjects"]:
        validated["subjects"] = "a local service question | following up | closing the loop"
    if not validated["reply_note"]:
        validated["reply_note"] = (
            "Not a fit? Just reply UNSUBSCRIBE and we will remove your address immediately."
        )

    greeting_lower = validated["greeting"].lower()
    if not (
        re.match(r"^(hi|hello|dear|good morning|good afternoon)\b", greeting_lower)
        and validated["greeting"].rstrip().endswith((",", "."))
    ):
        raise ValueError(
            "Greeting must start with Hi, Hello, Dear, Good morning, or Good afternoon and end with a comma or period"
        )

    custom_items = _load_custom()
    existing_ids = {item["id"] for item in custom_items}
    requested_id = str(payload.get("id") or "").strip()
    now = time.strftime("%Y-%m-%d %H:%M")

    if requested_id and requested_id in existing_ids:
        updated = {
            "id": requested_id,
            "name": name,
            "category": category or "Custom",
            "description": description,
            "builtin": False,
            "updated_at": now,
            **validated,
        }
        custom_items = [updated if item["id"] == requested_id else item for item in custom_items]
        _save_custom(custom_items)
        return updated

    new_id = _slugify(name, existing_ids)
    created = {
        "id": new_id,
        "name": name,
        "category": category or "Custom",
        "description": description,
        "builtin": False,
        "updated_at": now,
        **validated,
    }
    custom_items.append(created)
    _save_custom(custom_items)
    return created


def duplicate_template(template_id: str) -> dict:
    """Create a new editable custom copy of any built-in or custom template."""
    source = get_template(template_id)
    if source is None:
        raise ValueError("Template was not found")
    copy_name = source["name"]
    if not copy_name.endswith("(Copy)"):
        copy_name = f"{copy_name[:72].rstrip()} (Copy)"
    payload = {
        "name": copy_name,
        "category": source.get("category") or "Custom",
        "description": source.get("description") or "",
        **{field: source.get(field, "") for field, _ in TEMPLATE_FIELD_MAP},
    }
    return save_template(payload)


def delete_template(template_id: str) -> None:
    """Delete a custom template. Built-in starter templates are preserved."""
    tid = str(template_id or "").strip()
    if tid in BUILTIN_IDS:
        raise ValueError("Built-in starter templates cannot be deleted")
    custom_items = _load_custom()
    remaining = [item for item in custom_items if item["id"] != tid]
    if len(remaining) == len(custom_items):
        raise ValueError("Template was not found")
    _save_custom(remaining)


def activate_template(template_id: str) -> dict:
    """Apply a saved template to El Grande's active outreach settings."""
    tpl = get_template(template_id)
    if tpl is None:
        raise ValueError("Template was not found")
    updates = {env_key: tpl.get(field, "") for field, env_key in TEMPLATE_FIELD_MAP}
    office_settings.save(updates)
    return tpl


def _join_natural(items: list[str]) -> str:
    clean = [item.strip() for item in items if item.strip()]
    if not clean:
        return "your listed services"
    if len(clean) == 1:
        return clean[0]
    if len(clean) == 2:
        return f"{clean[0]} and {clean[1]}"
    return ", ".join(clean[:-1]) + ", and " + clean[-1]


def render_preview_parts(tpl: dict, settings: dict) -> dict:
    """Render sample controller-filled sections for live preview."""
    sender = str(settings.get("OUTREACH_FROM_NAME") or "Your Name").strip()
    title = str(settings.get("OUTREACH_TITLE") or "Owner").strip()
    company = str(settings.get("OUTREACH_BUSINESS_NAME") or "Your Company").strip()
    tagline = str(settings.get("OUTREACH_TAGLINE") or "local service and repair company").strip()
    location = str(settings.get("OUTREACH_LOCATION") or "your service area").strip()
    raw_services = str(settings.get("OUTREACH_SERVICES") or "").strip()
    services = _join_natural(re.split(r"[;\n]+", raw_services)) if raw_services else "cleanouts, scheduled trash pickup, and commercial maintenance"
    phone = str(settings.get("OUTREACH_PHONE") or "(555) 234-5678").strip()
    email = str(settings.get("OUTREACH_CONTACT_EMAIL") or settings.get("SMTP_EMAIL") or "hello@yourcompany.com").strip()
    website = str(settings.get("OUTREACH_WEBSITE") or "https://yourcompany.com").strip()
    if website and not website.lower().startswith(("http://", "https://")):
        website = "https://" + website
    prospect = "Oak Street Hardware"

    def sub(text: str, mapping: dict[str, str]) -> str:
        out = str(text or "")
        for k, v in mapping.items():
            out = out.replace("{" + k + "}", v)
        return out.strip()

    def sub_lines(text: str, mapping: dict[str, str]) -> str:
        lines = [
            sub(part, mapping)
            for part in re.split(r"\s*\|\|\s*|\r?\n", str(text or ""))
            if part.strip()
        ]
        return "\n".join(lines)

    subjects = [s.strip() for s in str(tpl.get("subjects") or "").split("|") if s.strip()]
    greeting = sub(tpl.get("greeting", ""), {
        "sender": sender, "title": title, "company": company,
        "business_name": prospect, "prospect_name": prospect,
    })
    intro = re.sub(r",\s*,", ",", sub_lines(tpl.get("intro", ""), {
        "sender": sender, "title": title, "company": company, "business_name": company,
        "tagline": tagline, "location": location, "services": services,
    }))
    research_intro = sub(tpl.get("research_intro", ""), {
        "company": company, "business_name": prospect, "prospect_name": prospect,
    })
    invitation = sub_lines(tpl.get("invitation", ""), {
        "email": email, "phone": phone, "website": website,
        "company": company, "business_name": company,
    })
    closing = sub_lines(tpl.get("closing", ""), {
        "sender": sender, "title": title, "company": company, "business_name": company,
        "email": email, "phone": phone, "website": website,
    })
    raw_prefix = str(tpl.get("qwen_prefix") or "").strip() or "For {prospect_name},"
    qwen_prefix = sub(raw_prefix, {
        "prospect_name": prospect, "business_name": prospect,
        "company": company, "sender": sender, "title": title,
    }) or f"For {prospect},"
    return {
        "subject": subjects[0] if subjects else "a local service question",
        "greeting": greeting,
        "intro": intro,
        "research_intro": research_intro,
        "qwen_prefix": qwen_prefix,
        "qwen_sample": (
            f"{qwen_prefix} scheduled business trash pickup could take routine storefront "
            "and back-room waste off your plate, and cleanouts for old stock or fixtures could "
            "help keep your aisles and storage areas organized whenever displays change."
        ),
        "invitation": invitation,
        "closing": closing,
        "reply_note": str(tpl.get("reply_note") or "").strip(),
    }


def render_page(
    settings: dict,
    *,
    edit_id: str = "",
    clone_id: str = "",
    status: str = "",
    error: str = "",
    nonce: str = "",
) -> str:
    """Render the Email Template Library management page."""
    esc = lambda v: html.escape(str(v or ""), quote=True)
    templates = list_templates(settings)

    status_messages = {
        "saved": "Email template saved to your library.",
        "saved-activated": "Email template saved and set as your active outreach template.",
        "activated": "Active outreach email template updated.",
        "duplicated": "Created an editable copy of the template.",
        "deleted": "Custom email template deleted.",
    }
    notice_html = ""
    if error:
        notice_html = f'<p class="notice" role="alert"><strong>Could not complete request:</strong> {esc(error)}</p>'
    elif status in status_messages:
        notice_html = f'<p class="notice" role="status">{esc(status_messages[status])}</p>'

    editing_custom = None
    editor_seed = dict(BUILTIN_TEMPLATES[0])
    editor_heading = "Add a new custom email template"
    editor_id = ""
    if edit_id:
        found = get_template(edit_id)
        if found and not found.get("builtin"):
            editing_custom = found
            editor_seed = dict(found)
            editor_id = found["id"]
            editor_heading = f"Edit custom template: {found['name']}"
        elif found:
            editor_seed = dict(found)
            editor_seed["name"] = f"{found['name'][:68].rstrip()} (Custom)"
            editor_heading = f"Customize from starter: {found['name']}"
    elif clone_id:
        found = get_template(clone_id)
        if found:
            editor_seed = dict(found)
            editor_seed["name"] = f"{found['name'][:68].rstrip()} (Custom)"
            editor_heading = f"New custom template from: {found['name']}"
    else:
        editor_seed["name"] = ""
        editor_seed["category"] = "Custom"
        editor_seed["description"] = ""

    intro_multiline = _to_multiline(editor_seed.get("intro", ""))
    invitation_multiline = _to_multiline(editor_seed.get("invitation", ""))
    closing_multiline = _to_multiline(editor_seed.get("closing", ""))
    preview = render_preview_parts(editor_seed, settings)

    cards_html = []
    for tpl in templates:
        tid = esc(tpl["id"])
        is_active = bool(tpl.get("active"))
        is_builtin = bool(tpl.get("builtin"))
        badges = []
        if is_active:
            badges.append('<span class="pill done">Active template</span>')
        badges.append(
            '<span class="pill">Starter preset</span>' if is_builtin else '<span class="pill">Custom</span>'
        )
        if tpl.get("category"):
            badges.append(f'<span class="pill">{esc(tpl["category"])}</span>')
        desc = f'<p class="muted">{esc(tpl["description"])}</p>' if tpl.get("description") else ""
        edit_label = "Customize copy" if is_builtin else "Edit"
        edit_href = f"/settings/templates?clone={tid}#template-editor" if is_builtin else f"/settings/templates?edit={tid}#template-editor"
        delete_btn = (
            ""
            if is_builtin
            else (
                f'<form method="post" action="/settings/templates/delete" class="inline-form">'
                f'<input type="hidden" name="id" value="{tid}">'
                f'<button type="submit" class="secondary">Delete</button></form>'
            )
        )
        activate_btn = (
            '<span class="muted"><strong>Currently active</strong></span>'
            if is_active
            else (
                f'<form method="post" action="/settings/templates/activate" class="inline-form">'
                f'<input type="hidden" name="id" value="{tid}">'
                f'<button type="submit">Use as active template</button></form>'
            )
        )
        transition_line = (
            f'<p class="small"><strong>Transition:</strong> {esc(tpl["research_intro"])}</p>'
            if tpl.get("research_intro")
            else ""
        )
        prefix_line = (
            f'<p class="small"><strong>Qwen opening:</strong> {esc(tpl["qwen_prefix"])}</p>'
            if tpl.get("qwen_prefix")
            else ""
        )
        cards_html.append(
            '<article class="tpl-card">'
            f'<div class="tpl-head"><h3>{esc(tpl["name"])}</h3><div class="tpl-badges">{"".join(badges)}</div></div>'
            f'{desc}'
            f'<p class="small"><strong>Greeting:</strong> {esc(tpl["greeting"])}</p>'
            f'{transition_line}'
            f'{prefix_line}'
            f'<p class="small"><strong>Closing:</strong> {esc(tpl["closing"].replace(" || ", " / "))}</p>'
            '<div class="tpl-actions">'
            f'{activate_btn}'
            f'<a class="action-link" href="{edit_href}">{edit_label}</a>'
            f'<form method="post" action="/settings/templates/duplicate" class="inline-form">'
            f'<input type="hidden" name="id" value="{tid}">'
            f'<button type="submit" class="secondary">Duplicate</button></form>'
            f'{delete_btn}'
            '</div>'
            '</article>'
        )

    sender_js = json.dumps(str(settings.get("OUTREACH_FROM_NAME") or "Your Name").strip())
    title_js = json.dumps(str(settings.get("OUTREACH_TITLE") or "Owner").strip())
    company_js = json.dumps(str(settings.get("OUTREACH_BUSINESS_NAME") or "Your Company").strip())
    tagline_js = json.dumps(str(settings.get("OUTREACH_TAGLINE") or "local service and repair company").strip())
    location_js = json.dumps(str(settings.get("OUTREACH_LOCATION") or "your service area").strip())
    raw_srv = str(settings.get("OUTREACH_SERVICES") or "").strip()
    services_js = json.dumps(
        _join_natural(re.split(r"[;\n]+", raw_srv)) if raw_srv else "cleanouts, scheduled trash pickup, and commercial maintenance"
    )
    phone_js = json.dumps(str(settings.get("OUTREACH_PHONE") or "(555) 234-5678").strip())
    email_js = json.dumps(str(settings.get("OUTREACH_CONTACT_EMAIL") or settings.get("SMTP_EMAIL") or "hello@yourcompany.com").strip())
    site_val = str(settings.get("OUTREACH_WEBSITE") or "https://yourcompany.com").strip()
    if site_val and not site_val.lower().startswith(("http://", "https://")):
        site_val = "https://" + site_val
    website_js = json.dumps(site_val)

    bracket_placeholder = (
        "Hi, this is {sender}, {title} of {company}.\n\n"
        "Write your company story, values, and what your team handles here.\n\n"
        "[For {prospect_name}, write two brief sentences connecting our services to their website.]\n\n"
        "Well, we thank you for your time and we hope to hear back from you soon. Have a blessed day,\n"
        "{sender}\n"
        "{title}, {company}"
    )

    script_tag = f'<script nonce="{esc(nonce)}">' if nonce else "<script>"
    preview_script = (
        script_tag + "(function(){"
        f"var cfg={{sender:{sender_js},title:{title_js},company:{company_js},tagline:{tagline_js},"
        f"location:{location_js},services:{services_js},phone:{phone_js},email:{email_js},website:{website_js}}};"
        "function val(n){var e=document.querySelector('#template-editor [name=\"'+n+'\"]');return e?e.value.trim():'';}"
        "function sub(s,m){return String(s||'').replace(/\\{([a-z_]+)\\}/g,function(a,k){return m[k]!==undefined?m[k]:a;});}"
        "function subLines(s,m){return String(s||'').split(/\\s*\\|\\|\\s*|\\r?\\n/).map(function(p){return sub(p,m).trim();}).filter(Boolean).join('\\n');}"
        "function set(id,t){var e=document.getElementById(id);if(e)e.textContent=t;}"
        "function refresh(){"
        "var subjs=val('subjects').split('|').map(function(s){return s.trim();}).filter(Boolean);"
        "set('pv-subject',subjs[0]||'a local service question');"
        "set('pv-greeting',sub(val('greeting'),{sender:cfg.sender,title:cfg.title,company:cfg.company,business_name:'Oak Street Hardware',prospect_name:'Oak Street Hardware'}));"
        "set('pv-intro',subLines(val('intro'),{sender:cfg.sender,title:cfg.title,company:cfg.company,business_name:cfg.company,tagline:cfg.tagline,location:cfg.location,services:cfg.services}).replace(/,\\s*,/g,','));"
        "set('pv-research',sub(val('research_intro'),{company:cfg.company,business_name:'Oak Street Hardware',prospect_name:'Oak Street Hardware'}));"
        "var pfx=sub(val('qwen_prefix')||'For {prospect_name},',{prospect_name:'Oak Street Hardware',business_name:'Oak Street Hardware',company:cfg.company,sender:cfg.sender,title:cfg.title})||'For Oak Street Hardware,';"
        "set('pv-qwen',pfx+' scheduled business trash pickup could take routine storefront and back-room waste off your plate, and cleanouts for old stock or fixtures could help keep your aisles and storage areas organized whenever displays change.');"
        "set('pv-invitation',subLines(val('invitation'),{email:cfg.email,phone:cfg.phone,website:cfg.website,company:cfg.company,business_name:cfg.company}));"
        "set('pv-closing',subLines(val('closing'),{sender:cfg.sender,title:cfg.title,company:cfg.company,business_name:cfg.company,email:cfg.email,phone:cfg.phone,website:cfg.website}));"
        "set('pv-reply',val('reply_note'));"
        "}"
        "['greeting','intro','research_intro','qwen_prefix','invitation','closing','subjects','reply_note'].forEach(function(n){"
        "var e=document.querySelector('#template-editor [name=\"'+n+'\"]');if(e)e.addEventListener('input',refresh);});"
        "var fIn=document.getElementById('bracket-file');"
        "var fTxt=document.getElementById('bracket-text');"
        "var fName=document.getElementById('bracket-name');"
        "if(fIn&&fTxt){fIn.addEventListener('change',function(){"
        "var file=fIn.files&&fIn.files[0];if(!file)return;"
        "var rd=new FileReader();"
        "rd.onload=function(){fTxt.value=String(rd.result||'');if(fName&&!fName.value.trim()){fName.value=file.name.replace(/\\.[^.]+$/,'').replace(/[_-]+/g,' ').trim().slice(0,80);}};"
        "rd.readAsText(file);"
        "});}"
        "refresh();"
        "})();</script>"
    )

    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Email Templates | El Grande</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;font:15px/1.5 system-ui,sans-serif}}
header{{padding:22px max(24px,calc((100% - 1040px)/2));font-weight:700;font-size:20px}}
main{{max-width:1040px;margin:24px auto;padding:0 20px 40px}}
section{{border-radius:12px;padding:22px;margin:18px 0}}
label{{display:block;font-weight:600;font-size:13px;margin:12px 0 4px}}
input[type=text],input[type=file],textarea{{display:block;width:100%;border-radius:8px;padding:10px;font:inherit}}
textarea{{min-height:76px;resize:vertical}}
button,.action-link{{border-radius:8px;padding:9px 15px;cursor:pointer;font-weight:700;text-decoration:none;display:inline-block}}
.tpl-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:14px;margin-top:14px}}
.tpl-card{{border:1px solid rgba(255,255,255,.45);border-radius:10px;padding:16px;background:rgba(0,0,0,.08)}}
.tpl-head{{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap}}
.tpl-head h3{{margin:0;font-size:17px}}
.tpl-badges{{display:flex;gap:6px;flex-wrap:wrap}}
.tpl-actions{{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px}}
.inline-form{{display:inline;margin:0}}
.editor-layout{{display:grid;grid-template-columns:1.2fr 1fr;gap:20px;align-items:start}}
@media(max-width:860px){{.editor-layout{{grid-template-columns:1fr}}}}
.preview-box{{border:1px solid rgba(255,255,255,.55);border-radius:10px;padding:16px;background:rgba(0,0,0,.12)}}
.preview-box pre{{white-space:pre-wrap;font-family:inherit;margin:8px 0}}
.qwen-slot{{border:2px dashed rgba(255,255,255,.85);border-radius:8px;padding:10px 12px;margin:10px 0;background:rgba(0,0,0,.14)}}
.slot-tag{{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;opacity:.9;display:block;margin-bottom:4px}}
.check-row{{display:flex;align-items:center;gap:8px;margin-top:14px;font-weight:600}}
.check-row input{{width:auto;display:inline-block}}
.fields-2{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}
@media(max-width:640px){{.fields-2{{grid-template-columns:1fr}}}}
{mavis_theme.CSS}
</style></head><body>
<header>EL GRANDE</header>
<main>
<p><a href="/">← Back to dashboard</a> &middot; <a href="/settings">Settings</a> &middot; <a href="/setup">Setup wizard</a> &middot; <a href="http://127.0.0.1:5050/prospects">Prospects &amp; Outreach</a></p>
<h1>Outreach Email Templates</h1>
{notice_html}
<section>
<h2>How the controller and Qwen split each email</h2>
<p><strong>Controller fills automatically:</strong> your greeting, your company introduction and values, optional transition and contact lines, and your full closing with name and title.</p>
<p><strong>Qwen fills ONLY one slot:</strong> the single <code>[bracketed]</code> paragraph, locked to its opening prefix and grounded strictly in verified website evidence.</p>
<p class="small">Upload a <code>.txt</code>/<code>.md</code> template below or edit any section by hand, and switch active templates with one click.</p>
</section>

<section id="bracket-import">
<h2>Upload or paste a bracketed email template</h2>
<p class="small">Write your full email exactly as you want it sent, and put <strong>one</strong> <code>[...]</code> bracketed paragraph where Qwen should write. Everything outside the brackets is locked verbatim by the controller. Inside the brackets you can put <code>[QWEN]</code>, <code>[For {{prospect_name}}, keep it brief]</code>, or <code>[Custom opening, | extra instructions]</code>.</p>
<form method="post" action="/settings/templates/import">
<div class="fields-2">
<label>Template name *
<input id="bracket-name" name="name" type="text" maxlength="80" required placeholder="e.g. Tomey General Company Intro">
</label>
<label>Category / industry
<input name="category" type="text" maxlength="60" placeholder="e.g. Holding Company, Local Services" value="Uploaded Template">
</label>
</div>
<label>Upload a .txt or .md template file (optional — loads into the box below)
<input id="bracket-file" type="file" accept=".txt,.md,text/plain">
</label>
<label>Full email template with one [bracketed] Qwen paragraph *
<textarea id="bracket-text" name="bracketed_text" rows="10" required placeholder="{esc(bracket_placeholder)}"></textarea>
<small>Use blank lines between paragraphs. Multi-line closings (name, title, company) keep their line breaks automatically. Avoid quotes, apostrophes, backslashes, or percent signs.</small>
</label>
<label>3-step email subject lines (optional, separated by |)
<input name="subjects" type="text" maxlength="800" placeholder="introduction from our team | quick follow-up | closing the loop">
</label>
<label class="check-row"><input type="checkbox" name="activate_now" value="1" checked> Set as active outreach template immediately after importing</label>
<div class="tpl-actions">
<button type="submit">Import &amp; save bracketed template</button>
</div>
</form>
</section>

<section>
<h2>Saved Templates ({len(templates)})</h2>
<div class="tpl-grid">{"".join(cards_html)}</div>
</section>

<section id="template-editor">
<h2>{esc(editor_heading)}</h2>
<div class="editor-layout">
<form method="post" action="/settings/templates/save">
<input type="hidden" name="id" value="{esc(editor_id)}">
<div class="fields-2">
<label>Template name *
<input name="name" type="text" maxlength="80" required placeholder="e.g. Commercial Snow &amp; Hauling" value="{esc(editor_seed.get('name', ''))}">
</label>
<label>Category / industry
<input name="category" type="text" maxlength="60" placeholder="e.g. Contractors, Retail, Property" value="{esc(editor_seed.get('category', ''))}">
</label>
</div>
<label>Short note about when to use this template
<input name="description" type="text" maxlength="200" placeholder="Optional note for your team" value="{esc(editor_seed.get('description', ''))}">
</label>
<label>1. Greeting line (controller-filled) *
<input name="greeting" type="text" maxlength="800" required value="{esc(editor_seed.get('greeting', ''))}">
<small>Placeholders: {{sender}}, {{title}}, {{company}}, {{prospect_name}}</small>
</label>
<label>2. Company &amp; values introduction (controller-filled) *
<textarea name="intro" maxlength="800" required>{esc(intro_multiline)}</textarea>
<small>Placeholders: {{sender}}, {{title}}, {{company}}, {{tagline}}, {{location}}, {{services}}. Line breaks are preserved.</small>
</label>
<label>3. Optional transition line before Qwen paragraph (controller-filled)
<textarea name="research_intro" maxlength="800" placeholder="Leave blank if your company intro flows straight into Qwen's paragraph.">{esc(editor_seed.get('research_intro', ''))}</textarea>
<small>Example: We were looking at your website, and we believe that we would be able to help you out with:</small>
</label>
<label>4. Qwen opening prefix (controller prefills this exact start for Qwen)
<input name="qwen_prefix" type="text" maxlength="160" placeholder="For {{prospect_name}}," value="{esc(editor_seed.get('qwen_prefix', ''))}">
<small>Locks how Qwen starts the bracketed paragraph (default: For {{prospect_name}},).</small>
</label>
<label>5. Optional contact options / call to action (controller-filled)
<textarea name="invitation" maxlength="800" placeholder="Optional: leave blank if your closing handles sign-off and contact details.">{esc(invitation_multiline)}</textarea>
<small>Placeholders: {{email}}, {{phone}}, {{website}}. Put each contact option on its own line. If phone is blank in Settings, the phone line is skipped automatically.</small>
</label>
<label>6. Closing &amp; signature block (controller-filled) *
<textarea name="closing" maxlength="800" required>{esc(closing_multiline)}</textarea>
<small>Multi-line closings (closing line, your name, title, company) keep their line breaks.</small>
</label>
<label>3-step email subject lines (separated by |)
<input name="subjects" type="text" maxlength="800" value="{esc(editor_seed.get('subjects', ''))}">
<small>First contact | first follow-up | final follow-up</small>
</label>
<label>Extra tone guidance for Qwen (optional)
<textarea name="model_instructions" maxlength="800" placeholder="Optional: e.g. Keep sentences brief and emphasize winter availability.">{esc(editor_seed.get('model_instructions', ''))}</textarea>
</label>
<label>Footer / opt-out line
<input name="reply_note" type="text" maxlength="320" value="{esc(editor_seed.get('reply_note', ''))}">
</label>
<label class="check-row"><input type="checkbox" name="activate_now" value="1"{" checked" if not editing_custom else ""}> Set as active outreach template immediately after saving</label>
<div class="tpl-actions">
<button type="submit">{"Update custom template" if editing_custom else "Save template to library"}</button>
{'<a class="action-link" href="/settings/templates">Cancel edit</a>' if (edit_id or clone_id) else ""}
</div>
</form>

<aside class="preview-box" aria-label="Live email preview">
<h3>Live Email Preview</h3>
<p class="small"><strong>Subject:</strong> <span id="pv-subject">{esc(preview["subject"])}</span></p>
<span class="slot-tag">Controller fills</span>
<p id="pv-greeting">{esc(preview["greeting"])}</p>
<pre id="pv-intro">{esc(preview["intro"])}</pre>
<p id="pv-research">{esc(preview["research_intro"])}</p>
<div class="qwen-slot">
<span class="slot-tag">Qwen fills ONLY: bracketed paragraph (prefilled opening + verified website fit)</span>
<p id="pv-qwen">{esc(preview["qwen_sample"])}</p>
</div>
<span class="slot-tag">Controller fills</span>
<pre id="pv-invitation">{esc(preview["invitation"])}</pre>
<pre id="pv-closing">{esc(preview["closing"])}</pre>
<p class="small" id="pv-reply">{esc(preview["reply_note"])}</p>
</aside>
</div>
</section>
</main>
{preview_script}
</body></html>"""
    return page
