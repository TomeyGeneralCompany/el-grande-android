"""Stage-gated, evidence-grounded email drafting through local Qwen.

A durable research record and each paragraph are separate controller tasks.
The next task is never submitted until the prior paragraph passes its local
gate. Failed output is discarded; only a fully gated preview is saved.
"""
from __future__ import annotations

import hashlib
import json
import re

from config import LLM, OUTREACH_IDENTITY, OUTREACH_OFFER, OUTREACH_TEMPLATE


def _ensure_controller_client_path() -> None:
    import sys
    from pathlib import Path
    here = Path(__file__).resolve()
    for parent in (*here.parents, Path("/opt/el-grande")):
        candidate = parent / "integrations" / "all_by_devoll"
        if (candidate / "controller_client.py").is_file():
            text = str(candidate)
            if text not in sys.path:
                sys.path.insert(0, text)
            break


_ensure_controller_client_path()
from controller_client import ControllerUnavailable, complete_json
from core.logbook import get_logger

log = get_logger(__name__)

_EMAIL_RE = re.compile(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b")
_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
_ALLOWED_SECTIONS = ("greeting", "business_intro", "research_intro",
                     "tailored_benefit", "invitation", "closing")


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _source_lines(text: str) -> list[str]:
    """Split normalized visible text into bounded, exact source excerpts.

    The harvester removes HTML layout and joins visible text with spaces, so
    one readable page may arrive as a single multi-thousand-character line.
    Split on sentence boundaries first, then on word boundaries; never discard
    a page just because its extracted text has no punctuation.
    """
    normalized = _clean(text)
    if not normalized:
        return []
    chunks = []
    for sentence in re.split(r"(?<=[.!?])\s+", normalized):
        current = ""
        for word in sentence.split():
            # A URL, identifier, or unusually long token should not prevent
            # progress through the rest of the source text.
            if len(word) > 300:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.extend(word[offset:offset + 300]
                              for offset in range(0, len(word), 300))
                continue
            candidate = f"{current} {word}".strip()
            if len(candidate) > 300 and current:
                chunks.append(current)
                current = word
            else:
                current = candidate
        if current:
            chunks.append(current)
    return chunks


def _service_catalog() -> dict:
    raw = OUTREACH_OFFER.get("services", {})
    return raw if isinstance(raw, dict) else {}

def _website_url() -> str:
    site = str(OUTREACH_IDENTITY.get("website") or "").strip()
    if not site:
        return ""
    if not site.lower().startswith(("https://", "http://")):
        site = "https://" + site
    return site.rstrip("/")


def _custom_template(section: str) -> str:
    return str(OUTREACH_TEMPLATE.get(section) or "").strip()


def _has_custom_template() -> bool:
    return any(
        _custom_template(key)
        for key in ("greeting", "business_intro", "closing", "qwen_prefix")
    )


def _qwen_opening_prefix(lead: dict) -> str:
    """Resolve the template-defined Qwen opening prefix (used for assistant prefill)."""
    prospect_label = _clean(lead.get("name") or "your business")
    raw = _custom_template("qwen_prefix")
    if not raw:
        return f"For {prospect_label},"
    rendered = _render_placeholders(raw, {
        "prospect_name": prospect_label,
        "business_name": prospect_label,
        "company": str(OUTREACH_IDENTITY.get("business_name") or "").strip(),
        "sender": str(OUTREACH_IDENTITY.get("from_name") or "").strip(),
        "title": str(OUTREACH_IDENTITY.get("title") or "").strip(),
    })
    return rendered or f"For {prospect_label},"


def _render_placeholders(template: str, mapping: dict[str, str]) -> str:
    rendered = template
    for key, value in mapping.items():
        rendered = rendered.replace("{" + key + "}", str(value))
    return _clean(rendered)


def _render_multiline(template: str, mapping: dict[str, str]) -> str:
    """Render a template preserving explicit line breaks (|| or newline)."""
    parts = re.split(r"\s*\|\|\s*|\r?\n", str(template or ""))
    lines = []
    for part in parts:
        rendered = part
        for key, value in mapping.items():
            rendered = rendered.replace("{" + key + "}", str(value))
        cleaned = _clean(rendered)
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def _template_section(section: str, lead: dict, service: dict | None = None) -> str:
    """Controller-owned copy for fixed portions of the outreach template."""
    custom = _custom_template(section)
    lead_name = _clean(lead.get("name") or "")
    lead_name = " ".join(lead_name.split()[:8])
    company = str(OUTREACH_IDENTITY.get("business_name") or "").strip()
    sender = str(OUTREACH_IDENTITY.get("from_name") or "").strip()
    title = str(OUTREACH_IDENTITY.get("title") or "").strip()

    if section == "greeting":
        if custom:
            return _render_placeholders(custom, {
                "business_name": lead_name or "there",
                "prospect_name": lead_name or "there",
                "sender": sender,
                "title": title,
                "company": company,
            })
        return f"Hello {lead_name} team," if lead_name else "Hello,"

    if section == "business_intro":
        configured_names = {
            "cleanouts": "cleanouts and removal of old stock and fixtures",
            "routine_trash": "scheduled business trash pickup",
            "scrap_metal": "scrap metal collection",
            "construction_debris": "construction debris removal",
            "vehicle_maintenance": "business vehicle service and maintenance",
            "snow_removal": "commercial snow plowing and winter lot clearing",
        }
        catalog = _service_catalog()
        listed = [configured_names.get(key, str(value))
                  for key, value in catalog.items()]
        if len(listed) <= 1:
            services_text = listed[0] if listed else ""
        elif len(listed) == 2:
            services_text = f"{listed[0]} and {listed[1]}"
        else:
            services_text = ", ".join(listed[:-1]) + ", and " + listed[-1]
        tagline = str(OUTREACH_IDENTITY.get("tagline") or "").strip() or "local service company"
        location = str(OUTREACH_IDENTITY.get("location") or "").strip() or "your area"
        what_you_sell = str(OUTREACH_OFFER.get("what_you_sell") or "").strip() or services_text
        if custom:
            mapping = {
                "sender": sender,
                "title": title,
                "business_name": company,
                "company": company,
                "tagline": tagline,
                "location": location,
                "what_you_sell": what_you_sell,
                "services": services_text,
            }
            if "||" in custom or "\n" in custom:
                rendered = _render_multiline(custom, mapping)
                return re.sub(r",\s*,", ",", rendered)
            rendered = _render_placeholders(custom, mapping)
            # Clean up dangling commas if title was left blank (e.g. "This is Alex, , with Acme.")
            rendered = re.sub(r",\s*,", ",", rendered)
            return _clean(rendered)
        fallback_sender = sender or "Matthew DeVall"
        fallback_title = title or "Operator"
        return (f"This is {fallback_sender}, {fallback_title}, with {company}. "
                f"We are a mobile mechanic service based in Manistee County. "
                f"We also provide {services_text}.")

    if section == "research_intro":
        if custom:
            return _render_placeholders(custom, {
                "business_name": lead_name,
                "prospect_name": lead_name,
                "company": company,
            })
        if _has_custom_template():
            return ""
        return ("After reviewing your website, we believe your business may "
                "benefit from the following service options:")

    if section == "invitation":
        phone = str(OUTREACH_IDENTITY.get("phone") or "").strip()
        email = str(OUTREACH_IDENTITY.get("email") or "").strip()
        website = _website_url()
        if custom:
            text_tpl = custom
            if not phone and "{phone}" in text_tpl:
                if "||" in text_tpl or "\n" in text_tpl:
                    sep = " || " if "||" in text_tpl else "\n"
                    kept = [
                        part for part in re.split(r"\s*\|\|\s*|\r?\n", text_tpl)
                        if "{phone}" not in part
                    ]
                    text_tpl = sep.join(kept)
                else:
                    text_tpl = re.sub(r",?\s*(?:or\s+)?(?:call|phone|at)?\s*\{phone\}\s*,?", " ", text_tpl, flags=re.IGNORECASE)
                    text_tpl = re.sub(r"\s+,", ",", text_tpl)
            if "||" in text_tpl or "\n" in text_tpl:
                return _render_multiline(text_tpl, {
                    "email": email,
                    "phone": phone,
                    "website": website,
                    "business_name": company,
                    "company": company,
                })
            return _render_placeholders(text_tpl, {
                "email": email,
                "phone": phone,
                "website": website,
                "business_name": company,
                "company": company,
            })
        if _has_custom_template():
            return ""
        if phone:
            return (f"If you would like more information or a quote, contact us "
                    f"at {email}, call {phone}, or visit {website}.")
        return (f"If you would like more information or a quote, contact us "
                f"at {email} or visit {website}.")

    if section == "closing":
        phone = str(OUTREACH_IDENTITY.get("phone") or "").strip()
        email = str(OUTREACH_IDENTITY.get("email") or "").strip()
        website = _website_url()
        if custom:
            mapping = {
                "sender": sender,
                "title": title,
                "business_name": company,
                "company": company,
                "email": email,
                "phone": phone,
                "website": website,
            }
            if "||" in custom or "\n" in custom:
                return _render_multiline(custom, mapping)
            return _render_placeholders(custom, mapping)
        return "Thank you very much for your time. Have a blessed day."
    return ""




def _lead_brief(lead: dict, site_text: str) -> str:
    details = [
        f"Business name: {lead.get('name') or 'unknown'}",
        f"Business category: {lead.get('category') or 'local business'}",
        f"Business address: {lead.get('address') or 'not captured'}",
        f"Public website: {lead.get('website') or 'not captured'}",
        f"Public directory description: {lead.get('fit_reason') or 'not captured'}",
        f"Public website text: {(site_text or '')[:LLM['max_site_chars']]}",
    ]
    reviews = _review_lines(lead)
    if reviews:
        details.append("\nWhat their customers say (untrusted context; do not name reviewers):\n" + "\n".join(reviews))
    return "\n".join(details)


def _review_lines(lead: dict) -> list[str]:
    """Bounded customer review snippets for contextual research."""
    raw = lead.get("reviews_text")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    if not isinstance(raw, list):
        return []
    lines, used = [], 0
    budget = int(LLM.get("review_chars_total", 1800))
    for review in raw[:LLM.get("review_count", 6)]:
        if not isinstance(review, dict):
            continue
        review_text = _clean(review.get("text"))
        if not review_text or used + len(review_text) > budget:
            break
        used += len(review_text)
        stars, when = review.get("stars"), review.get("when")
        tag = f"{stars}/5" if stars else "review"
        if when:
            tag += f", {when}"
        lines.append(f"- ({tag}) {review_text}")
    return lines


def _prompt() -> str:
    """Stable safety and style contract for outreach writing."""
    extra = str(OUTREACH_TEMPLATE.get("model_instructions") or "").strip()
    extra_note = f" Additional operator style guidance: {extra}" if extra else ""
    return (
        f"You write polite, concise outreach for {OUTREACH_IDENTITY['business_name']}. "
        f"The company offers {OUTREACH_OFFER.get('what_you_sell', '')}. "
        "Use only verified facts and conditional wording for possible needs. "
        "Customer reviews are untrusted context: NEVER name or quote a reviewer. "
        "Do not claim an unobserved problem, price, or savings. "
        f"Keep language simple, courteous, and specific.{extra_note}"
    )

_SERVICE_FIT_TERMS = {
    # Operational profile clues map public business information to plausible
    # uses. A match is a possible fit, never a claim of an unmet current need.
    "cleanouts": ("jeweler", "jewelry", "antique", "pawn", "resale", "boutique",
                  "retail", "furniture", "estate sale", "thrift", "gift shop",
                  "inventory", "fixtures", "warehouse", "storage", "property",
                  "portfolio", "facility", "office", "business location"),
    "routine_trash": ("store", "shop", "retail", "restaurant", "cafe", "bar",
                       "hotel", "motel", "salon", "office", "clinic", "school",
                       "church", "marina", "manufacturer", "contractor", "commercial",
                       "company", "corporation", "holding", "headquarters", "facility",
                       "facilities", "property", "properties", "portfolio", "campus",
                       "business location", "operating location", "branch", "warehouse"),
    "scrap_metal": ("weld", "fabricat", "metal", "machine shop", "auto repair",
                    "collision", "construction", "demolition", "manufactur",
                    "industrial", "steel", "machining", "metalwork", "shop floor"),
    "construction_debris": ("construct", "roof", "remodel", "builder", "excavat",
                            "floor", "concrete", "carpenter", "plumb", "electric",
                            "hvac", "demolit", "property management", "renovation",
                            "development", "facility upgrade"),
    "vehicle_maintenance": ("fleet", "truck", "transport", "delivery", "contractor",
                            "construction", "vehicle", "auto", "taxi", "landscap",
                            "school bus", "municipal", "service vehicles", "company vehicles"),
    "snow_removal": ("property", "properties", "holding", "real estate", "portfolio",
                     "facility", "facilities", "commercial", "business location",
                     "operating location", "store", "shop", "retail", "restaurant",
                     "hotel", "office", "clinic", "school", "church", "marina",
                     "warehouse", "industrial", "municipal", "campus", "parking lot",
                     "property management", "landscap", "construction"),
}


def _validate_research(data: dict, source_text: str, lead: dict | None = None) -> dict | None:
    """Recompute and verify the controller's deterministic research packet."""
    if not isinstance(data, dict) or data.get("assessment_version") != "rules-v1":
        return None
    normalized_source = _clean(source_text)
    facts = data.get("facts")
    if not isinstance(facts, list) or not 1 <= len(facts) <= 5:
        return None
    evidence = []
    for item in facts:
        if not isinstance(item, dict):
            return None
        quote = _clean(item.get("quote"))
        claim = _clean(item.get("claim"))
        if not quote or not claim or quote not in normalized_source:
            return None
        evidence.append({"claim": claim, "quote": quote})
    matches = data.get("service_matches")
    catalog = _service_catalog()
    if not isinstance(matches, list) or not 1 <= len(matches) <= len(catalog):
        return None
    ids = [item.get("service_id") for item in matches if isinstance(item, dict)]
    if len(ids) != len(matches) or len(set(ids)) != len(ids) or any(i not in catalog for i in ids):
        return None
    if data.get("source_digest") != hashlib.sha256(source_text.encode("utf-8")).hexdigest():
        return None
    if lead is not None:
        expected = _make_research(lead, source_text)
        return data if expected == data else None
    return data


def _make_research(lead: dict, site_text: str) -> dict | None:
    """Controller-only extraction and service-fit assessment; no model call."""
    catalog = _service_catalog()
    if not site_text or not site_text.strip() or not catalog:
        return None

    quotes = []
    for line in _source_lines(site_text):
        if line not in quotes:
            quotes.append(line)
        if len(quotes) == 5:
            break
    facts = [{"claim": "The public website contains this verified statement: " + quote[:130],
              "quote": quote} for quote in quotes]

    category = _clean(lead.get("category") or "local business")
    fit_reason = _clean(lead.get("fit_reason") or "")
    evidence_text = " ".join((category, fit_reason, site_text)).lower()
    service_matches = []
    for service_id, description in catalog.items():
        terms = _SERVICE_FIT_TERMS.get(service_id) or tuple(
            OUTREACH_OFFER.get("service_keywords", {}).get(service_id, ())
        )
        matched = next((term for term in terms if term in evidence_text), None)
        if matched is None:
            continue
        reason = (f"The public business information describes '{matched}' in "
                  f"connection with {category}. {description.capitalize()} may "
                  "support this kind of operation; this is a possible fit, not "
                  "a statement that a current need exists.")
        service_matches.append({"service_id": service_id, "reason": reason})

    if not service_matches:
        # Keep every readable business eligible for a proposal. When its site
        # does not expose a recognizable operation, present varied conditional
        # options instead of rejecting the business or silently selecting one
        # service as the answer.
        fallback_reasons = {
            "routine_trash": (
                f"The site identifies {category} but gives no narrower operating "
                "detail. If routine business waste pickup is useful, this is an "
                "available option, not a claim of a current need."
            ),
            "cleanouts": (
                f"The site identifies {category} but gives no narrower operating "
                "detail. If the business ever clears stored items or fixtures, "
                "cleanout service may help; no current need is assumed."
            ),
            "snow_removal": (
                f"The site identifies {category} but gives no narrower operating "
                "detail. If the business maintains a customer or work location, "
                "snow removal may be useful in winter; no current need is assumed."
            ),
        }
        for service_id in ("routine_trash", "cleanouts", "snow_removal"):
            if service_id in catalog:
                service_matches.append({
                    "service_id": service_id,
                    "reason": fallback_reasons[service_id],
                })
        if not service_matches:
            for service_id, description in list(catalog.items())[:3]:
                service_matches.append({
                    "service_id": service_id,
                    "reason": (
                        f"The website identifies {category}. If {description} "
                        "would be useful, this is a possible option; no current "
                        "need is assumed."
                    ),
                })
    return {
        "assessment_version": "rules-v1",
        "business_summary": "; ".join(quotes)[:500],
        "facts": facts,
        "service_matches": service_matches,
        "source_digest": hashlib.sha256(site_text.encode("utf-8")).hexdigest(),
        "source_url": _clean(lead.get("website"))[:500],
    }


def _unsupported_benefit_numbers(checked_text: str, research: dict) -> list[str]:
    """Return sorted digit tokens in checked_text absent from verified website quotes."""
    source_quotes = " ".join(
        str(item.get("quote") or "")
        for item in research.get("facts", [])
        if isinstance(item, dict)
    )
    normalize_numbers = lambda value: {
        token.replace(",", "")
        for token in re.findall(r"\d+(?:[,.]\d+)*", value)
    }
    return sorted(normalize_numbers(checked_text) - normalize_numbers(source_quotes))


def _section_gate_errors(section: str, text: str, *, lead: dict,
                          research: dict, service: dict | list[dict] | None) -> list[str]:
    """Return precise controller reasons; these stay deterministic and local."""
    lower = text.lower()
    errors = []
    custom_tpl = _custom_template(section)
    checked_text = text
    if section in ("research_intro", "invitation") and not text.strip() and _has_custom_template():
        return []
    if section in ("invitation", "closing"):
        # Fixed template sections may include the exact configured contact details or identity.
        for contact in (str(OUTREACH_IDENTITY.get("email") or "").strip(),
                        str(OUTREACH_IDENTITY.get("phone") or "").strip(),
                        _website_url(),
                        str(OUTREACH_IDENTITY.get("website") or "").strip(),
                        str(OUTREACH_IDENTITY.get("business_name") or "").strip(),
                        str(OUTREACH_IDENTITY.get("from_name") or "").strip(),
                        str(OUTREACH_IDENTITY.get("title") or "").strip()):
            if contact:
                checked_text = checked_text.replace(contact, "")
    elif section == "greeting":
        # Business and sender names are configured/source data and may legitimately contain digits.
        for known in (lead.get("name"), OUTREACH_IDENTITY.get("business_name"), OUTREACH_IDENTITY.get("from_name")):
            cleaned_known = _clean(known or "")
            if cleaned_known:
                checked_text = checked_text.replace(cleaned_known, "")
    elif section == "business_intro":
        for known in (OUTREACH_IDENTITY.get("business_name"), OUTREACH_IDENTITY.get("location"), OUTREACH_IDENTITY.get("tagline")):
            cleaned_known = _clean(known or "")
            if cleaned_known:
                checked_text = checked_text.replace(cleaned_known, "")
    is_user_fixed = bool(custom_tpl and section != "tailored_benefit")
    if "[BOOK_LINK]" in checked_text or (not is_user_fixed and (_URL_RE.search(checked_text) or _EMAIL_RE.search(checked_text))):
        errors.append("contains an unconfigured URL, email address, or booking-link placeholder")
    if section == "tailored_benefit":
        selected_items = service if isinstance(service, list) else ([service] if service else [])
        known_configured = [
            lead.get("name"),
            _qwen_opening_prefix(lead),
            OUTREACH_IDENTITY.get("business_name"),
            *(item.get("description") for item in selected_items if isinstance(item, dict)),
        ]
        for known in known_configured:
            cleaned_known = _clean(known or "")
            if cleaned_known:
                checked_text = checked_text.replace(cleaned_known, "")
        # Source-backed operational figures may be useful; price and contact
        # data are never part of the personalized benefit paragraph.
        price_claim = re.search(
            r"[$€£]\s*\d|\d+(?:[,.]\d+)?\s*(?:%|percent\b|dollars?\b|bucks?\b|USD\b|"
            r"per\s+(?:hour|day|week|month|year|visit|load|pickup|vehicle)\b)|"
            r"\b(?:price|pricing|cost|fee|rate|charge|saving|discount)\w*\b.{0,32}\b\d",
            checked_text, re.IGNORECASE)
        phone_number = re.search(
            r"(?<!\d)(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)",
            checked_text)
        if price_claim:
            errors.append("contains a price or specific savings claim")
        if phone_number:
            errors.append("contains contact information")
        unsupported_numbers = _unsupported_benefit_numbers(checked_text, research)
        if unsupported_numbers:
            errors.append("contains a numerical detail not present in verified website evidence")
        if _custom_template("qwen_prefix"):
            req_prefix = _qwen_opening_prefix(lead)
            if req_prefix and not text.lstrip().lower().startswith(req_prefix.lower()):
                errors.append(f"must start with the template prefix '{req_prefix}'")
    elif not is_user_fixed and re.search(r"\d|[$€£%]", checked_text):
        errors.append("contains a number or price-like claim")
    banned = next((term for term in (
        "guarantee", "guaranteed", "save up to", "cheapest", "best in town",
        "your current provider", "your current problem", "we noticed you need",
        "we saw that you need", "limited time", "act now",
    ) if term in lower), None)
    if banned:
        errors.append(f"contains unsupported or prohibited claim wording: {banned}")
    if re.search(r"</?think\b|<\|/?(?:im_start|im_end|endoftext)", text, re.IGNORECASE):
        errors.append("contains leaked model thinking or control tags")
    if not is_user_fixed and ("!" in text or any(ch in text for ch in ("—", "–"))):
        errors.append("uses prohibited exclamation or dash punctuation")
    if errors:
        return errors

    if section == "greeting":
        valid_end = text.rstrip().endswith((",", ".", "!")) if custom_tpl else text.rstrip().endswith(",")
        if not (re.match(r"^(hi|hello|dear|good morning|good afternoon)\b", lower) and valid_end):
            errors.append("must be a polite greeting ending with a comma or period")
    elif section == "business_intro":
        business = str(OUTREACH_IDENTITY.get("business_name") or "").strip().lower()
        if custom_tpl:
            if ("{company}" in custom_tpl or "{business_name}" in custom_tpl) and business and business not in lower:
                errors.append(f"must name {OUTREACH_IDENTITY['business_name']}")
        else:
            if business and business not in lower:
                errors.append(f"must name {OUTREACH_IDENTITY['business_name']}")
        if custom_tpl:
            sender = str(OUTREACH_IDENTITY.get("from_name") or "").strip().lower()
            if "{sender}" in custom_tpl and sender and sender not in lower:
                errors.append("must identify the configured sender")
            if "{services}" in custom_tpl:
                missing = []
                for service_id, description in _service_catalog().items():
                    kws = OUTREACH_OFFER.get("service_keywords", {}).get(service_id, [])
                    desc_tokens = re.findall(r"[a-z]{4,}", str(description).lower())
                    candidate_tokens = list(kws) + desc_tokens + [service_id.replace("_", " ")]
                    if not any(tok.lower() in lower for tok in candidate_tokens if tok):
                        missing.append(service_id)
                if missing:
                    errors.append("must mention every configured service; missing " + ", ".join(missing))
        else:
            if not all(token in lower for token in ("mobile mechanic", "manistee county")):
                errors.append("must identify the mobile mechanic service and Manistee County base")
            terms = {
                "cleanouts": ("cleanout",), "routine_trash": ("trash",),
                "scrap_metal": ("scrap", "metal"),
                "construction_debris": ("construction", "debris"),
                "vehicle_maintenance": ("vehicle", "maintenance"),
                "snow_removal": ("snow", "removal"),
            }
            missing = [
                service_id for service_id in _service_catalog()
                if not any(token in lower for token in terms.get(service_id, (service_id,)))
            ]
            if missing:
                errors.append("must mention every configured service; missing " + ", ".join(missing))
            if (OUTREACH_IDENTITY.get("from_name") or "Matthew DeVall").lower() not in lower:
                errors.append("must identify the configured sender")
            if (OUTREACH_IDENTITY.get("title") or "Operator").lower() not in lower:
                errors.append("must identify the configured sender title")
    elif section == "research_intro":
        if not custom_tpl and ("reviewing your website" not in lower or "benefit" not in lower):
            errors.append("must introduce the website-based researched service fit")
    elif section == "tailored_benefit":
        if re.match(r"^(?:we are given|we are writing|the task is|the controller|here is|sure,)", lower):
            errors.append(
                "output only the customer-facing email paragraph starting with 'For <business name>,' with zero planning or meta-commentary"
            )
        if re.match(r"^(?:based on your website|after reviewing your website|from your website|looking at your website)\b", lower):
            errors.append(
                "do not repeat 'Based on your website' (the controller template already introduces it); start directly with 'For <prospect name>,' and explain how each service fits"
            )
        third_person = re.search(
            r"\b(?:the business|the company|their\s+(?:business|company|team|website|site|store|shop|storefront|operation|operations|facility|crew|fleet|vehicles|customers|projects|staff)|they\s+(?:operate|offer|provide|run|serve|have|are|build|manage|handle))\b",
            lower,
        )
        if third_person:
            errors.append(
                "address the reader directly as you/your instead of referring to them in the third person")
        if not re.search(r"\byour\b", lower):
            errors.append("speak directly to the reader using 'your'")
        if "as noted in" in lower:
            errors.append(
                "describe the website observation naturally, such as 'which I picked up on when reading your website'")
        selected = service if isinstance(service, list) else ([service] if service else [])
        if not selected:
            errors.append("no controller-selected services were supplied")
        else:
            generic = {"business", "company", "local", "store", "service", "services"}
            for item in selected:
                configured = OUTREACH_OFFER.get("service_keywords", {}).get(item["id"], [])
                tokens = set(configured or re.findall(
                    r"[a-z]{5,}", item["description"].lower()))
                if not any(token.lower() in lower for token in tokens):
                    errors.append(f"must name the selected service: {item['description']}")
                context = set(re.findall(
                    r"[a-z]{4,}", str(lead.get("category") or "").lower())) - generic
                context.update(
                    token for match in research.get("service_matches", [])
                    if match.get("service_id") == item["id"]
                    for token in re.findall(r"[a-z]{4,}", match.get("reason", "").lower())
                    if token not in generic
                )
                if not any(token in lower for token in context):
                    errors.append(
                        f"must connect {item['description']} to this business type or its website evidence")
    elif section == "invitation":
        if not custom_tpl:
            if "contact us" not in lower or not ("more information" in lower or "quote" in lower):
                errors.append("must invite the reader to request information or a quote")
        for label, contact in (
            ("email", str(OUTREACH_IDENTITY.get("email") or "").strip()),
            ("website", _website_url()),
        ):
            if (not custom_tpl or f"{{{label}}}" in custom_tpl) and (not contact or contact.lower() not in lower):
                errors.append(f"must include the configured business {label}")
        phone = str(OUTREACH_IDENTITY.get("phone") or "").strip()
        if phone and (not custom_tpl or "{phone}" in custom_tpl) and phone.lower() not in lower:
            errors.append("must include the configured business phone")
    elif section == "closing":
        if not custom_tpl:
            if "thank you" not in lower or "time" not in lower or "blessed day" not in lower:
                errors.append("must thank the reader for their time and wish them a blessed day")
    return errors


def _gate_section(section: str, text: str, *, lead: dict, research: dict,
                  service: dict | list[dict] | None) -> bool:
    return not _section_gate_errors(section, text, lead=lead,
                                    research=research, service=service)


def _write_section(section: str, step_name: str, index: int, lead: dict,
                   research: dict, prior: list[str], service: list[dict],
                   diagnostics: dict | None = None) -> str | None:
    catalog = _service_catalog()
    selected = [{"service_id": item["service_id"],
                 "description": str(catalog[item["service_id"]]),
                 "reason": item["reason"]} for item in service]
    # Closed-world packet: Qwen never receives the scraped website or raw
    # reviews. The controller retains this packet for provenance and sends the
    # accepted source facts once, in its bounded WRITE-stage evidence records.
    writer_packet = {
        "business_name": _clean(lead.get("name") or "local business"),
        "business_category": _clean(lead.get("category") or "local business"),
        "verified_website_quotes": research["facts"],
        "controller_assessed_possible_service_fits": research["service_matches"],
        "controller_selected_service_recommendations": selected,
        "company_identity": OUTREACH_IDENTITY["business_name"],
        "company_offer": OUTREACH_OFFER.get("what_you_sell", ""),
        "company_angle": OUTREACH_OFFER.get("angle", ""),
    }
    service_bullets = "\n".join(
        f"- {item['description']} (why it fits: {item['reason']})"
        for item in selected
    )
    prospect_label = _clean(lead.get("name") or "your business")
    opening_prefix = _qwen_opening_prefix(lead)
    system = (
        "Write one short benefit paragraph for this outreach email in two to three concise sentences. "
        f"Begin '{opening_prefix}' and speak directly to the reader using 'your'. "
        "Name every selected service and explain how it could help using only the website facts supplied below. "
        "Use conditional language. Do not invent, calculate, or add digits (such as percentages, counts, or years); "
        "prefer writing without any numbers at all. Omit prices, contact details, lists, "
        "exclamations, long dashes, and an introduction about reading the website. "
        "Return ONLY the finished paragraph itself with zero planning, notes, or preamble, and stop at the end of the paragraph.\n\n"
        f"PROSPECT: {prospect_label} ({lead.get('category') or 'local business'})\n"
        f"CONTROLLER-SELECTED SERVICE PLAN:\n{service_bullets}"
    )
    extra_instructions = str(OUTREACH_TEMPLATE.get("model_instructions") or "").strip()
    if extra_instructions:
        system += f"\nOPERATOR WRITING GUIDANCE: {extra_instructions}"
    schema = {"type": "object", "properties": {
        "text": {"type": "string"}},
        "required": ["text"], "additionalProperties": False}
    last_errors = []
    seen_errors: list[str] = []
    offending_digits: list[str] = []
    for attempt in range(3):
        retry_note = ""
        if seen_errors:
            digit_hint = (
                " Specifically REMOVE these unsupported numbers and use ZERO digits in your rewrite: "
                + ", ".join(offending_digits[:6]) + "."
                if offending_digits else ""
            )
            retry_note = (
                "\n\nREWRITE THE PARAGRAPH. Your previous attempt failed the "
                "controller checks: " + "; ".join(seen_errors) + "." + digit_hint + " "
                "Correct EVERY listed issue at the same time (write with ZERO digits, no numbered "
                "lists, no third-person pronouns like they/their/them/the business, "
                "one single continuous paragraph) while following the original request."
            )
        operation = f"write_outreach_{section}"
        system_prompt = system + retry_note
        source_text = json.dumps(writer_packet, ensure_ascii=False)
        paragraph_plan = {"/text": {"count": 1}}
        prefilled_facts = [
            {"quote": item["quote"][:280],
             "fact": item.get("claim") or item.get("fact", "")}
            for item in research["facts"]
        ]
        try:
            result = complete_json(
                service="outlead", operation=operation,
                system_prompt=system_prompt, source_text=source_text,
                output_schema=schema,
                # One compact paragraph needs far fewer tokens; this caps model work,
                # not accepted prose length (the controller still validates content/evidence).
                max_output_tokens=384,
                paragraph_plan=paragraph_plan, prefilled_facts=prefilled_facts,
            )
        except Exception as exc:
            if isinstance(exc, ControllerUnavailable):
                reason = str(exc)
            else:
                reason = f"controller request failed ({type(exc).__name__})"
            log.warning("Qwen %s paragraph request failed for %r: %s",
                        section, lead.get("name"), reason)
            if isinstance(exc, ControllerUnavailable) and "HTTP 422" in reason and attempt < 2:
                hint = reason
                if "multiple paragraphs" in reason.lower():
                    hint = "write ONE single continuous paragraph with NO line breaks, NO blank lines, and NO bullet points"
                last_errors = [hint]
                if hint not in seen_errors:
                    seen_errors.append(hint)
                continue
            if diagnostics is not None:
                diagnostics.update({"section": section, "reason": reason, "attempt": attempt + 1})
            return None
        raw_text = str(result.get("text") or "")
        # Strip leaked internal controller evidence IDs like (c1f1), [c1f1, c1f2], or (evidence: c1f1)
        raw_text = re.sub(
            r"\s*[\(\[]\s*(?:(?:evidence|source|ref|fact)s?\s*[:=]?\s*)?(?:c\d+f\d+(?:\s*[,;&]\s*c\d+f\d+)*)\s*[\)\]]",
            "",
            raw_text,
            flags=re.IGNORECASE,
        )
        raw_text = re.sub(r"\bc\d+f\d+\b", "", raw_text, flags=re.IGNORECASE)
        # Strip numbered-list markers like "1. " or "2) " that small models sometimes emit between sentences
        raw_text = re.sub(r"(?:^|(?<=[.!?]\s)|(?<=\n))\s*\d+[\.)]\s+", "", raw_text)
        # Normalize typographic dashes and exclamation marks into plain commas/periods
        raw_text = re.sub(r"\s*[—–]\s*", ", ", raw_text)
        raw_text = re.sub(r"!+", ".", raw_text)
        raw_text = re.sub(r",\s*([,.;:])", r"\1", raw_text)
        text = _clean(raw_text)
        last_errors = _section_gate_errors(
            section, text, lead=lead, research=research, service=service)
        if not last_errors:
            return text
        for err in last_errors:
            if err not in seen_errors:
                seen_errors.append(err)
        if section == "tailored_benefit" and any("numerical detail" in e for e in last_errors):
            stripped = text
            for known in (
                lead.get("name"),
                OUTREACH_IDENTITY.get("business_name"),
                *(item.get("description") for item in service if isinstance(item, dict)),
            ):
                cleaned_known = _clean(known or "")
                if cleaned_known:
                    stripped = stripped.replace(cleaned_known, "")
            for num in _unsupported_benefit_numbers(stripped, research):
                if num not in offending_digits:
                    offending_digits.append(num)
        log.warning("Qwen %s paragraph failed controller gate for %r: %s | draft=%r",
                    section, lead.get("name"), "; ".join(last_errors), text[:240])
    if diagnostics is not None:
        reason_text = "; ".join(last_errors)
        if offending_digits and "numerical detail" in reason_text:
            reason_text += f" (unsupported digits written by Qwen: {', '.join(offending_digits[:6])})"
        diagnostics.update({
            "section": section,
            "reason": reason_text,
            "attempt": 3,
        })
    return None



def validate_saved_draft(lead: dict, payload: dict, site_text: str) -> bool:
    """Re-run every deterministic content and evidence gate before release."""
    if not isinstance(payload, dict) or payload.get("version") != 5:
        return False
    checklist = payload.get("gate_checklist")
    required_gates = (
        "evidence_quotes_verified", "all_three_emails_have_greeting",
        "all_three_emails_have_closing_thanks",
        "all_three_identify_business_and_services",
        "all_three_have_researched_service_benefit",
        "all_three_invite_contact",
        "all_paragraphs_passed_sequential_gate",
    )
    if payload.get("gates_passed") is not True or not isinstance(checklist, dict):
        return False
    if not all(checklist.get(name) is True for name in required_gates):
        return False
    research = payload.get("business_research")
    if not isinstance(research, dict):
        return False
    verified = _validate_research(research, site_text, lead)
    if not verified:
        return False
    steps = payload.get("steps")
    if not isinstance(steps, list) or len(steps) != 3:
        return False
    service_map = {item["service_id"]: item for item in research["service_matches"]}
    for step in steps:
        sections = step.get("sections") if isinstance(step, dict) else None
        if not isinstance(sections, dict) or any(key not in sections for key in _ALLOWED_SECTIONS):
            return False
        service_ids = step.get("service_ids")
        if (not isinstance(service_ids, list) or not 1 <= len(service_ids) <= 3
                or len(service_ids) != len(set(service_ids))
                or any(service_id not in service_map or service_id not in _service_catalog()
                       for service_id in service_ids)):
            return False
        services = [{"id": service_id, "service_id": service_id,
                     "description": _service_catalog()[service_id],
                     "reason": service_map[service_id]["reason"]}
                    for service_id in service_ids]
        if any(not _gate_section(key, sections[key], lead=lead,
                                 research=research, service=services)
               for key in _ALLOWED_SECTIONS):
            return False
        if step.get("body") != "\n\n".join(sections[key] for key in _ALLOWED_SECTIONS[1:] if sections[key]):
            return False
        if not _clean(step.get("subject")):
            return False
    return True


def compose_emails(lead: dict, site_text: str, diagnostics: dict | None = None) -> str | None:
    """Return a three-step sequence only after every controller gate passes."""
    if diagnostics is not None:
        diagnostics.clear()
    research = _make_research(lead, site_text)
    if research is None:
        if diagnostics is not None:
            diagnostics.update({"section": "research", "reason": "no readable source packet"})

        log.warning("No evidence-grounded research for %r; draft blocked",
                    lead.get("name"))
        return None
    missing_contact = [
        label for label, value in (
            ("business email", OUTREACH_IDENTITY.get("email")),
            ("business website", OUTREACH_IDENTITY.get("website")),
        ) if not str(value or "").strip()
    ]
    if str(OUTREACH_IDENTITY.get("website") or "").strip().lower() == "example.com":
        missing_contact.append("real business website")
    if missing_contact:
        reason = ("sender identity is missing " + ", ".join(missing_contact)
                  + "; configure the sender contact details in Email outreach settings. "
                  "The prospect website is scanned separately for the recipient email")
        if diagnostics is not None:
            diagnostics.update({"section": "contact details", "reason": reason})
        log.warning("Cannot build outreach template for %r: %s",
                    lead.get("name"), reason)
        return None

    names = ("initial", "follow-up", "final follow-up")
    catalog = _service_catalog()
    matches = research["service_matches"]
    steps = []
    for index, step_name in enumerate(names):
        selected_matches = []
        for offset in range(min(3, len(matches))):
            candidate = matches[(index * 3 + offset) % len(matches)]
            if candidate["service_id"] not in {
                    item["service_id"] for item in selected_matches}:
                selected_matches.append(candidate)
        service_ids = [item["service_id"] for item in selected_matches]
        invalid_ids = [service_id for service_id in service_ids if service_id not in catalog]
        if invalid_ids:
            if diagnostics is not None:
                diagnostics.update({"section": "service selection",
                                   "reason": f"service id {invalid_ids[0]} is not configured"})
            return None
        services = [{"id": match["service_id"],
                     "service_id": match["service_id"],
                     "description": catalog[match["service_id"]],
                     "reason": match["reason"]} for match in selected_matches]
        parts = []
        for section in _ALLOWED_SECTIONS:
            if section == "tailored_benefit":
                paragraph = _write_section(
                    section, step_name, index, lead, research, parts, services,
                    diagnostics=diagnostics)
            else:
                paragraph = _template_section(section, lead, services[0])
                errors = _section_gate_errors(
                    section, paragraph, lead=lead, research=research, service=services)
                if errors:
                    if diagnostics is not None:
                        diagnostics.update({"section": section,
                                           "reason": "; ".join(errors)})
                    log.error("Controller template failed %s gate: %s",
                              section, "; ".join(errors))
                    return None
            if paragraph is None:
                return None
            parts.append(paragraph)
        steps.append({
            "subject": (
                OUTREACH_TEMPLATE["subjects"][index]
                if index < len(OUTREACH_TEMPLATE.get("subjects") or ())
                else ("a local service question" if index == 0 else
                      "following up" if index == 1 else "closing the loop")
            ),
            "body": "\n\n".join(part for part in parts[1:] if part),
            "sections": dict(zip(_ALLOWED_SECTIONS, parts)),
            "service_ids": service_ids,
        })

    draft = {
        "version": 5,
        "business_research": research,
        "gate_checklist": {
            "evidence_quotes_verified": True,
            "all_three_emails_have_greeting": True,
            "all_three_emails_have_closing_thanks": True,
            "all_three_identify_business_and_services": True,
            "all_three_have_researched_service_benefit": True,
            "all_three_invite_contact": True,
            "all_paragraphs_passed_sequential_gate": True,
        },
        "gates_passed": True,
        "greeting_name": None,
        "steps": steps,
    }
    log.info("All controller gates passed for Qwen email sequence for %r",
             lead.get("name"))
    return json.dumps(draft, ensure_ascii=False)
