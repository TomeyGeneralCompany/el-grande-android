"""Trade presets, custom supplier links, and configurable revenue split."""
from decimal import Decimal, InvalidOperation
import os
import re
from urllib.parse import urlsplit

TRADE_PRESETS = {
    "auto_repair": {
        "label": "Auto / Mobile Repair",
        "item_label": "Vehicle or equipment",
        "item_short": "Equipment",
        "item_placeholder": "Year / make / model",
        "service_placeholder": "Repair, scrap, removal",
        "mobility_placeholder": "At shop, mobile, roadside",
        "part_placeholder": "Starter, brakes, alternator",
        "suppliers": [
            ("Detroit Axle", "https://detroitaxle.com/parts"),
            ("AutoZonePro", "https://www.autozonepro.com/"),
        ],
    },
    "plumbing_hvac": {
        "label": "Plumbing & HVAC",
        "item_label": "System or fixture",
        "item_short": "System",
        "item_placeholder": "Boiler, furnace, water heater, drain",
        "service_placeholder": "Leak repair, install, drain clearing",
        "mobility_placeholder": "Residential, commercial, rooftop",
        "part_placeholder": "Valve, circulator pump, thermostat",
        "suppliers": [
            ("SupplyHouse", "https://www.supplyhouse.com/"),
            ("Ferguson", "https://www.ferguson.com/"),
        ],
    },
    "electrical": {
        "label": "Electrical Services",
        "item_label": "Panel or circuit",
        "item_short": "Panel / Circuit",
        "item_placeholder": "200A panel, lighting, subpanel",
        "service_placeholder": "Troubleshooting, panel upgrade, wiring",
        "mobility_placeholder": "Home, shop, commercial site",
        "part_placeholder": "Breaker, GFCI, conduit",
        "suppliers": [
            ("Platt Electric", "https://www.platt.com/"),
            ("Grainger", "https://www.grainger.com/"),
        ],
    },
    "construction": {
        "label": "Construction & Remodeling",
        "item_label": "Project or structure",
        "item_short": "Project",
        "item_placeholder": "Roof, deck, framing, interior remodel",
        "service_placeholder": "Build, repair, remodel, haul-off",
        "mobility_placeholder": "Job site, exterior, interior",
        "part_placeholder": "Lumber, flashing, fasteners",
        "suppliers": [
            ("Home Depot Pro", "https://www.homedepot.com/"),
            ("Lowe's Pro", "https://www.lowes.com/"),
        ],
    },
    "cleaning_maintenance": {
        "label": "Property Maintenance & Cleaning",
        "item_label": "Property or area",
        "item_short": "Property",
        "item_placeholder": "Storefront, lot, office, warehouse",
        "service_placeholder": "Cleanout, upkeep, snow, waste pickup",
        "mobility_placeholder": "On-site, exterior lot, interior",
        "part_placeholder": "Supplies, bags, salt, hardware",
        "suppliers": [
            ("Grainger", "https://www.grainger.com/"),
            ("Uline", "https://www.uline.com/"),
        ],
    },
    "general_services": {
        "label": "General Local Services",
        "item_label": "Job item or site",
        "item_short": "Item / Site",
        "item_placeholder": "Equipment, property, or job scope",
        "service_placeholder": "Service, maintenance, installation",
        "mobility_placeholder": "On-site, shop, customer location",
        "part_placeholder": "Replacement part or supply",
        "suppliers": [
            ("Grainger", "https://www.grainger.com/"),
            ("McMaster-Carr", "https://www.mcmaster.com/"),
        ],
    },
}


def _lookup(key, settings=None):
    if settings is not None and key in settings:
        return str(settings.get(key) or "").strip()
    env_val = os.environ.get(key)
    if env_val is not None:
        return str(env_val).strip()
    try:
        import office_settings
        return str(office_settings.existing().get(key) or "").strip()
    except Exception:
        return ""


def parse_supplier_links(raw):
    """Parse 'Name|https://url; Name 2|https://url2' into safe (name, url) tuples."""
    links = []
    for entry in re.split(r"[;\n]+", str(raw or "")):
        entry = entry.strip()
        if not entry:
            continue
        if "|" in entry:
            name, url = entry.split("|", 1)
        else:
            url = entry
            name = ""
        name = name.strip()[:60]
        url = url.strip()[:300]
        if not url or any(ch.isspace() for ch in url):
            continue
        # Reject explicit non-http(s) schemes such as javascript:, data:, file:
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url):
            if not url.lower().startswith(("https://", "http://")):
                continue
        else:
            url = "https://" + url
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
            continue
        if not name:
            name = parsed.hostname.removeprefix("www.")
        links.append((name or parsed.netloc, url))
    return links[:8]


def current_trade(settings=None):
    """Return active trade labels and supplier links."""
    preset_key = _lookup("EL_GRANDE_TRADE_PRESET", settings) or "auto_repair"
    if preset_key not in TRADE_PRESETS:
        preset_key = "auto_repair"
    cfg = dict(TRADE_PRESETS[preset_key])
    cfg["preset"] = preset_key
    custom_item = _lookup("EL_GRANDE_ITEM_LABEL", settings)
    if custom_item:
        cfg["item_label"] = custom_item[:60]
        cfg["item_short"] = custom_item[:40]
    custom_suppliers = parse_supplier_links(_lookup("EL_GRANDE_SUPPLIER_LINKS", settings))
    if custom_suppliers:
        cfg["suppliers"] = custom_suppliers
    return cfg


def parse_split_pct(raw):
    """Parse and validate a percentage between 0 and 100 inclusive."""
    text = str(raw if raw is not None else "").strip()
    if text == "":
        return Decimal("15")
    try:
        pct = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("Revenue split percentage must be a number between 0 and 100") from exc
    if not pct.is_finite() or pct < 0 or pct > 100:
        raise ValueError("Revenue split percentage must be between 0 and 100")
    return pct.quantize(Decimal("0.01"))


def format_pct(pct):
    """Format Decimal percentage without ugly trailing zeros (e.g. 15, 12.5, 0)."""
    value = Decimal(pct).normalize()
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def revenue_split(settings=None):
    """Return configured parent-company split details (0% disables split)."""
    locked = {}
    try:
        import owner_vault
        locked = owner_vault.get_locked_settings_from_default_db()
    except Exception:
        locked = {}
    raw_pct = locked.get("EL_GRANDE_PARENT_SPLIT_PCT") if locked else _lookup("EL_GRANDE_PARENT_SPLIT_PCT", settings)
    try:
        pct = parse_split_pct(raw_pct)
    except ValueError:
        pct = Decimal("15")
    parent_name = (locked.get("EL_GRANDE_PARENT_NAME") if locked else None) or _lookup("EL_GRANDE_PARENT_NAME", settings) or "Tomey General"
    operator_pct = (Decimal("100") - pct).quantize(Decimal("0.01"))
    return {
        "parent_name": parent_name[:80],
        "parent_pct": pct,
        "operator_pct": operator_pct,
        "parent_pct_label": format_pct(pct),
        "operator_pct_label": format_pct(operator_pct),
        "enabled": pct > 0,
    }
def validate_payment_url(raw):
    """Validate an optional HTTPS online payment link (Stripe, Square, PayPal, etc.)."""
    url = str(raw or "").strip()
    if not url:
        return ""
    if len(url) > 300:
        raise ValueError("Payment link is too long (max 300 characters)")
    if any(ch.isspace() for ch in url):
        raise ValueError("Payment link cannot contain spaces")
    # Temporarily replace allowed placeholders so urlsplit validates the real host/path
    probe = url.replace("{invoice}", "ABD-000001").replace("{amount}", "100.00")
    parsed = urlsplit(probe)
    if parsed.scheme.lower() != "https" or not parsed.netloc or not parsed.hostname:
        raise ValueError("Online payment link must start with https:// and include a valid domain")
    return url


def payment_link(ticket_id=None, amount=None, settings=None):
    """Return {'url': ..., 'label': ...} when an online payment link is configured, else None."""
    raw = _lookup("EL_GRANDE_PAYMENT_URL", settings)
    if not raw:
        return None
    try:
        url = validate_payment_url(raw)
    except ValueError:
        return None
    if not url:
        return None
    if ticket_id is not None:
        inv = f"ABD-{int(ticket_id):06d}"
        url = url.replace("{invoice}", inv)
    if amount is not None:
        try:
            amt = f"{Decimal(str(amount)):.2f}"
        except (InvalidOperation, ValueError):
            amt = ""
        url = url.replace("{amount}", amt)
    label = _lookup("EL_GRANDE_PAYMENT_LABEL", settings) or "Pay online by card"
    return {"url": url, "label": label[:80]}
