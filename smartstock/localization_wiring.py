"""SS-17 (#53) localization/UX wiring: strict rows, fail-closed config.

Authored fresh for the wiring slice. Site config keys (all fail-closed):
- ``smartstock_supported_locales``: list of enabled locales (subset of
  ar/de/en); unconfigured or empty means no locale is offered, never a
  silent default. The business timezone is fixed to Europe/Berlin.
- ``smartstock_print_profiles``: {profile_id: {kind, width_mm, locale}};
  unknown profiles are refused, widths must match the profile kind.
- ``smartstock_scanner_prefixes``: list of accepted USB/camera scanner
  prefixes; unconfigured means bare codes only, unknown prefixes refused.

Previews/decisions only: no persistence, rendering or device I/O here.
Money is integer cents; localized entry is parsed strictly per locale
(de comma decimal, en dot decimal, ar Arabic-Indic digits) and ambiguous
or mixed-separator input is refused rather than guessed.
"""

import hashlib
import json
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("Europe/Berlin")
KNOWN_LOCALES = ("ar", "de", "en")
RTL_LOCALES = frozenset({"ar"})
SUPPORTED_WIDTHS = (320, 360, 390, 768, 1024, 1280, 1440, 1920)
PRINT_KINDS = {"a4": (210, 297), "thermal_58": (58, None),
               "thermal_80": (80, None), "label": (None, None)}
RESERVED_SHORTCUTS = frozenset({
    "ctrl+t", "ctrl+w", "ctrl+n", "ctrl+r", "ctrl+l", "ctrl+shift+t",
    "alt+f4", "ctrl+alt+delete",
})
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_TO_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,63}$")


class LocalizationError(ValueError):
    """Raised with a stable machine-readable code."""


def _row(row, allowed, required):
    if not isinstance(row, dict):
        raise LocalizationError("invalid_row")
    if set(row) - set(allowed):
        raise LocalizationError("unknown_row_fields")
    for field in required:
        if field not in row or row[field] is None:
            raise LocalizationError(f"missing_{field}")
    return row


def _config(config, key):
    if not isinstance(config, dict):
        raise LocalizationError("localization_not_configured")
    return config.get(key)


def supported_locales(config):
    """Fail-closed: only explicitly configured known locales are offered."""
    value = _config(config, "smartstock_supported_locales")
    if not isinstance(value, (list, tuple)) or not value:
        raise LocalizationError("localization_not_configured")
    locales = []
    for item in value:
        if item not in KNOWN_LOCALES:
            raise LocalizationError("unknown_locale")
        if item not in locales:
            locales.append(item)
    return tuple(locales)


def require_locale(config, locale):
    if locale not in supported_locales(config):
        raise LocalizationError("locale_not_supported")
    return locale


def text_direction(locale):
    if locale not in KNOWN_LOCALES:
        raise LocalizationError("unknown_locale")
    return "rtl" if locale in RTL_LOCALES else "ltr"


def isolate_identifier(value, locale):
    """Wrap identifiers/serials in bidi isolates inside RTL text so their
    internal order is preserved; LTR locales get the plain value."""
    if not isinstance(value, str) or not _IDENT_RE.match(value.strip()):
        raise LocalizationError("invalid_identifier")
    value = value.strip()
    if text_direction(locale) == "rtl":
        return "\u2066" + value + "\u2069"
    return value


def parse_money_cents(text, locale):
    """Strict localized money entry -> integer cents. Refuses floats,
    mixed separators, wrong-locale separators and >2 decimal places."""
    if locale not in KNOWN_LOCALES:
        raise LocalizationError("unknown_locale")
    if not isinstance(text, str) or not text.strip():
        raise LocalizationError("invalid_amount")
    s = text.strip().replace("\u00a0", "").replace(" ", "")
    negative = s.startswith("-")
    if negative:
        s = s[1:]
    if locale == "ar":
        s = s.translate(_AR_DIGITS).replace("٫", ".").replace("٬", ",")
        decimal, thousands = ".", ","
    elif locale == "de":
        decimal, thousands = ",", "."
    else:
        decimal, thousands = ".", ","
    if s.count(decimal) > 1:
        raise LocalizationError("invalid_amount")
    whole, dot, frac = s.partition(decimal)
    if dot and (not frac.isdigit() or len(frac) > 2):
        raise LocalizationError("invalid_amount")
    if thousands in whole:
        groups = whole.split(thousands)
        if not groups[0].isdigit() or not (1 <= len(groups[0]) <= 3):
            raise LocalizationError("invalid_amount")
        if any(len(g) != 3 or not g.isdigit() for g in groups[1:]):
            raise LocalizationError("invalid_amount")
        whole = "".join(groups)
    if not whole.isdigit():
        raise LocalizationError("invalid_amount")
    cents = int(whole) * 100 + int((frac + "00")[:2] or 0)
    return -cents if negative else cents


def format_money(cents, locale, currency="EUR"):
    if type(cents) is not int:
        raise LocalizationError("invalid_amount")
    if locale not in KNOWN_LOCALES:
        raise LocalizationError("unknown_locale")
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    if locale == "de":
        grouped = f"{whole:,}".replace(",", ".")
        return f"{sign}{grouped},{frac:02d} €" if currency == "EUR" \
            else f"{sign}{grouped},{frac:02d} {currency}"
    if locale == "ar":
        grouped = f"{whole:,}".translate(_TO_AR_DIGITS)
        frac_s = f"{frac:02d}".translate(_TO_AR_DIGITS)
        symbol = "€" if currency == "EUR" else currency
        return f"{sign}{grouped}٫{frac_s} {symbol}"
    grouped = f"{whole:,}"
    return f"{sign}€{grouped}.{frac:02d}" if currency == "EUR" \
        else f"{sign}{currency} {grouped}.{frac:02d}"


def business_date(instant):
    """Europe/Berlin business date for an aware instant (DST-safe)."""
    if not isinstance(instant, datetime) or instant.tzinfo is None:
        raise LocalizationError("invalid_instant")
    return instant.astimezone(BUSINESS_TZ).date()


def format_date(value, locale):
    if not isinstance(value, date) or isinstance(value, datetime):
        raise LocalizationError("invalid_date")
    if locale == "de":
        return value.strftime("%d.%m.%Y")
    if locale == "ar":
        return value.strftime("%d/%m/%Y").translate(_TO_AR_DIGITS)
    if locale == "en":
        return value.isoformat()
    raise LocalizationError("unknown_locale")


def parse_date(text, locale):
    if not isinstance(text, str):
        raise LocalizationError("invalid_date")
    s = text.strip().translate(_AR_DIGITS)
    fmt = {"de": "%d.%m.%Y", "ar": "%d/%m/%Y", "en": "%Y-%m-%d"}.get(locale)
    if fmt is None:
        raise LocalizationError("unknown_locale")
    try:
        return datetime.strptime(s, fmt).date()
    except ValueError:
        raise LocalizationError("invalid_date") from None


def language_switch_preview(config, row):
    """Switching language must preserve company, currency, pending
    operation, legal context and draft fields; a switch that would drop
    any of them is refused."""
    _row(row, ("from_locale", "to_locale", "company_id", "currency",
               "pending_operation_id", "legal_context", "draft_fields"),
         ("from_locale", "to_locale", "company_id", "currency"))
    require_locale(config, row["from_locale"])
    require_locale(config, row["to_locale"])
    draft = row.get("draft_fields") or {}
    if not isinstance(draft, dict):
        raise LocalizationError("invalid_draft")
    return {
        "locale": row["to_locale"],
        "direction": text_direction(row["to_locale"]),
        "company_id": row["company_id"],
        "currency": row["currency"],
        "pending_operation_id": row.get("pending_operation_id"),
        "legal_context": row.get("legal_context"),
        "draft_fields": dict(draft),
        "preserved": True,
    }


def draft_snapshot(row):
    """Checksum-sealed interrupted-draft snapshot; restore refuses a
    tampered or foreign-version snapshot instead of guessing."""
    _row(row, ("draft_id", "locale", "fields", "saved_at"),
         ("draft_id", "locale", "fields"))
    if row["locale"] not in KNOWN_LOCALES:
        raise LocalizationError("unknown_locale")
    if not isinstance(row["fields"], dict):
        raise LocalizationError("invalid_draft")
    payload = {"version": 1, "draft_id": row["draft_id"],
               "locale": row["locale"], "fields": row["fields"]}
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    payload["checksum"] = hashlib.sha256(canonical.encode()).hexdigest()
    return payload


def draft_restore(snapshot):
    _row(snapshot, ("version", "draft_id", "locale", "fields", "checksum"),
         ("version", "draft_id", "locale", "fields", "checksum"))
    if snapshot["version"] != 1:
        raise LocalizationError("unsupported_draft_version")
    payload = {k: snapshot[k] for k in ("version", "draft_id", "locale",
                                         "fields")}
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    if hashlib.sha256(canonical.encode()).hexdigest() != snapshot["checksum"]:
        raise LocalizationError("draft_checksum_mismatch")
    return {"draft_id": snapshot["draft_id"], "locale": snapshot["locale"],
            "fields": dict(snapshot["fields"]), "restored": True}


_ERRORS = {
    "insufficient_stock": {
        "en": ("Not enough stock.", "Check another shelf or reduce quantity."),
        "de": ("Nicht genug Bestand.", "Anderes Regal prüfen oder Menge senken."),
        "ar": ("المخزون غير كافٍ.", "تحقق من رف آخر أو قلّل الكمية."),
    },
    "network_unavailable": {
        "en": ("Connection lost; draft preserved.", "Reconnect, then retry."),
        "de": ("Verbindung verloren; Entwurf gesichert.", "Neu verbinden und erneut versuchen."),
        "ar": ("انقطع الاتصال؛ تم حفظ المسودة.", "أعد الاتصال ثم حاول مجدداً."),
    },
    "permission_denied": {
        "en": ("You cannot do this.", "Ask a supervisor for approval."),
        "de": ("Das ist nicht erlaubt.", "Vorgesetzte um Freigabe bitten."),
        "ar": ("لا يمكنك تنفيذ هذا.", "اطلب موافقة المشرف."),
    },
}


def actionable_error(code, locale):
    """Known codes get a localized what+recovery; unknown codes get a
    generic message that never leaks internal detail."""
    if locale not in KNOWN_LOCALES:
        raise LocalizationError("unknown_locale")
    entry = _ERRORS.get(code)
    if entry is None:
        generic = {"en": ("Something went wrong.", "Retry or contact support."),
                   "de": ("Etwas ist schiefgelaufen.", "Erneut versuchen oder Support kontaktieren."),
                   "ar": ("حدث خطأ ما.", "حاول مجدداً أو تواصل مع الدعم.")}
        message, recovery = generic[locale]
        return {"code": "unknown_error", "message": message,
                "recovery": recovery}
    message, recovery = entry[locale]
    return {"code": code, "message": message, "recovery": recovery}


def shortcut_registry_preview(rows):
    """Keyboard shortcuts: duplicates and browser/OS-reserved combos are
    refused so checkout shortcuts never fight the browser."""
    if not isinstance(rows, (list, tuple)) or not rows:
        raise LocalizationError("invalid_shortcuts")
    seen = {}
    for row in rows:
        _row(row, ("action", "shortcut"), ("action", "shortcut"))
        combo = row["shortcut"].strip().lower().replace(" ", "") \
            if isinstance(row["shortcut"], str) else ""
        if not combo or "+" not in combo:
            raise LocalizationError("invalid_shortcut")
        if combo in RESERVED_SHORTCUTS:
            raise LocalizationError("reserved_shortcut")
        if combo in seen:
            raise LocalizationError("duplicate_shortcut")
        seen[combo] = row["action"]
    return {"shortcuts": dict(seen), "count": len(seen)}


def scan_preview(config, raw):
    """USB/camera scanner input: optional configured prefix, strict code
    charset, control characters (scanner wedges gone wrong) refused."""
    if not isinstance(raw, str) or not raw.strip():
        raise LocalizationError("invalid_scan")
    code = raw.strip()
    if any(ord(ch) < 32 for ch in code):
        raise LocalizationError("invalid_scan")
    prefixes = _config(config, "smartstock_scanner_prefixes") or []
    if not isinstance(prefixes, (list, tuple)):
        raise LocalizationError("invalid_scanner_config")
    matched = None
    for prefix in prefixes:
        if isinstance(prefix, str) and prefix and code.startswith(prefix):
            matched = prefix
            code = code[len(prefix):]
            break
    if not _CODE_RE.match(code):
        raise LocalizationError("invalid_scan")
    return {"code": code, "prefix": matched, "accepted": True}


def print_profile_preview(config, profile_id):
    profiles = _config(config, "smartstock_print_profiles")
    if not isinstance(profiles, dict) or profile_id not in profiles:
        raise LocalizationError("print_profile_not_configured")
    profile = profiles[profile_id]
    _row(profile, ("kind", "width_mm", "locale"), ("kind", "locale"))
    kind = profile["kind"]
    if kind not in PRINT_KINDS:
        raise LocalizationError("unknown_print_kind")
    if profile["locale"] not in KNOWN_LOCALES:
        raise LocalizationError("unknown_locale")
    expected_width, _ = PRINT_KINDS[kind]
    width = profile.get("width_mm", expected_width)
    if expected_width is not None and width != expected_width:
        raise LocalizationError("print_width_mismatch")
    if type(width) is not int or not (20 <= width <= 297):
        raise LocalizationError("invalid_print_width")
    return {"profile_id": profile_id, "kind": kind, "width_mm": width,
            "locale": profile["locale"],
            "direction": text_direction(profile["locale"])}


def _luminance(hex_color):
    if not isinstance(hex_color, str) or \
            not re.match(r"^#[0-9a-fA-F]{6}$", hex_color):
        raise LocalizationError("invalid_color")
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
              for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_preview(foreground, background):
    """WCAG contrast ratio; AA normal text needs >= 4.5."""
    lum_fg, lum_bg = _luminance(foreground), _luminance(background)
    lighter, darker = max(lum_fg, lum_bg), min(lum_fg, lum_bg)
    ratio = (lighter + 0.05) / (darker + 0.05)
    return {"ratio": round(ratio, 2), "aa_normal": ratio >= 4.5,
            "aa_large": ratio >= 3.0}


def accessibility_preview(rows):
    """Every interactive control needs an accessible name and a unique,
    positive focus order; violations are listed, not silently passed."""
    if not isinstance(rows, (list, tuple)) or not rows:
        raise LocalizationError("invalid_controls")
    violations, orders = [], set()
    for row in rows:
        _row(row, ("control_id", "aria_label", "focus_order"),
             ("control_id",))
        if not isinstance(row.get("aria_label"), str) or \
                not row["aria_label"].strip():
            violations.append(f"missing_aria_label:{row['control_id']}")
        order = row.get("focus_order")
        if type(order) is not int or order < 1:
            violations.append(f"invalid_focus_order:{row['control_id']}")
        elif order in orders:
            violations.append(f"duplicate_focus_order:{row['control_id']}")
        else:
            orders.add(order)
    return {"accessible": not violations, "violations": violations}


def responsive_preview(width_px):
    if type(width_px) is not int or width_px < 320:
        raise LocalizationError("unsupported_width")
    if width_px < 768:
        layout = "phone"
    elif width_px < 1024:
        layout = "tablet"
    else:
        layout = "desktop"
    return {"width_px": width_px, "layout": layout,
            "in_test_matrix": width_px in SUPPORTED_WIDTHS}
