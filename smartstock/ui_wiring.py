"""UI view-model wiring for the SS preview console (#35).

Pure, preview-only view model the frontend renders for the endpoint
catalogue + persistence status.  It performs no dispatch, no
persistence, and no outbound calls: the caller injects the catalogue
(``api_wiring.list_endpoints``), the registry status
(``handler_registry.registry_status``), the actor's capabilities, and
the counts-only persistence health; anything missing or malformed is
treated fail-closed (endpoint shown disabled, status unknown) rather
than guessed.

Rules enforced here:
- only catalogue endpoints the actor may call are marked runnable;
  the rest stay visible but disabled with a stable reason code, so
  the UI never offers a call the dispatch layer would refuse;
- endpoints without a verified handler binding are disabled with
  ``not_configured`` even when the actor holds the capability;
- unknown/duplicate catalogue rows are dropped, never rendered;
- labels resolve en/ar/de with English fallback; direction is rtl
  only for Arabic, and identifiers stay bidi-isolated for the UI;
- the status summary carries counts only -- store contents, actor
  identity, and secret-looking values are never echoed.
"""

from __future__ import annotations

from typing import Any, Mapping

from smartstock import api_wiring

SUPPORTED_LOCALES = ("en", "ar", "de")
RTL_LOCALES = frozenset({"ar"})

# Stable UI strings; endpoint names themselves are identifiers and are
# never translated (the UI shows them bidi-isolated).
_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Preview console",
        "preview_only": "Preview only - nothing is saved or posted.",
        "runnable": "Runnable",
        "missing_capability": "Missing capability",
        "not_configured": "Not configured",
        "requires_idempotency": "Idempotency key required",
        "persistence_disabled": "Idempotency persistence is off.",
        "persistence_ready": "Idempotency persistence is ready.",
        "persistence_unavailable": "Idempotency persistence is unavailable.",
        "persistence_unknown": "Idempotency persistence status unknown.",
    },
    "ar": {
        "title": "وحدة المعاينة",
        "preview_only": "معاينة فقط - لا يتم حفظ أو ترحيل أي شيء.",
        "runnable": "قابل للتشغيل",
        "missing_capability": "صلاحية مفقودة",
        "not_configured": "غير مُهيأ",
        "requires_idempotency": "مفتاح عدم التكرار مطلوب",
        "persistence_disabled": "حفظ عدم التكرار متوقف.",
        "persistence_ready": "حفظ عدم التكرار جاهز.",
        "persistence_unavailable": "حفظ عدم التكرار غير متاح.",
        "persistence_unknown": "حالة حفظ عدم التكرار غير معروفة.",
    },
    "de": {
        "title": "Vorschau-Konsole",
        "preview_only": "Nur Vorschau - nichts wird gespeichert oder gebucht.",
        "runnable": "Ausführbar",
        "missing_capability": "Berechtigung fehlt",
        "not_configured": "Nicht konfiguriert",
        "requires_idempotency": "Idempotenzschlüssel erforderlich",
        "persistence_disabled": "Idempotenz-Speicherung ist aus.",
        "persistence_ready": "Idempotenz-Speicherung ist bereit.",
        "persistence_unavailable": "Idempotenz-Speicherung ist nicht verfügbar.",
        "persistence_unknown": "Status der Idempotenz-Speicherung unbekannt.",
    },
}


def normalize_locale(locale: Any) -> str:
    """Supported locale or English; accepts e.g. ``ar-EG``/``de_DE``."""
    if isinstance(locale, str):
        base = locale.strip().lower().replace("_", "-").split("-", 1)[0]
        if base in SUPPORTED_LOCALES:
            return base
    return "en"


def _strings(locale: str) -> dict[str, str]:
    return {**_STRINGS["en"], **_STRINGS.get(locale, {})}


def _capability_set(capabilities: Any) -> frozenset[str]:
    if isinstance(capabilities, (list, tuple, set, frozenset)):
        return frozenset(c for c in capabilities if isinstance(c, str) and c)
    return frozenset()


def _bound_names(registry_status: Any) -> frozenset[str] | None:
    """Bound endpoint names, or None when status is unusable.

    ``None`` (unknown) disables every endpoint: the UI must not offer
    a call whose binding it cannot verify.
    """
    if not isinstance(registry_status, Mapping):
        return None
    bound = registry_status.get("bound")
    if not isinstance(bound, (list, tuple)):
        return None
    names = set()
    for entry in bound:
        if isinstance(entry, Mapping) and isinstance(entry.get("name"), str):
            names.add(entry["name"])
        elif isinstance(entry, str):
            names.add(entry)
        else:
            return None
    return frozenset(names)


def _persistence_summary(persistence: Any, strings: Mapping[str, str]) -> dict[str, Any]:
    """Counts-only persistence banner; contents are never echoed."""
    if not isinstance(persistence, Mapping):
        state = "unknown"
    elif persistence.get("persistence") == "disabled":
        state = "disabled"
    elif persistence.get("ok") is True:
        state = "ready"
    elif persistence.get("ok") is False:
        state = "unavailable"
    else:
        state = "unknown"
    summary: dict[str, Any] = {
        "state": state,
        "label": strings[f"persistence_{state}"],
    }
    if isinstance(persistence, Mapping):
        for key in ("stored", "expired", "capacity"):
            value = persistence.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                summary[key] = value
    return summary


def console_view(
    *,
    capabilities: Any = None,
    registry_status: Any = None,
    persistence: Any = None,
    locale: Any = "en",
    catalogue: Any = None,
) -> dict[str, Any]:
    """View model for the preview console; preview-only, fail-closed.

    ``catalogue`` defaults to the full merged endpoint catalogue;
    rows that are not known endpoints (or repeat one) are dropped.
    """
    loc = normalize_locale(locale)
    strings = _strings(loc)
    caps = _capability_set(capabilities)
    bound = _bound_names(registry_status)
    rows = api_wiring.list_endpoints() if catalogue is None else catalogue
    if not isinstance(rows, (list, tuple)):
        rows = []

    known = {e.name: e for e in api_wiring.ENDPOINTS}
    seen: set[str] = set()
    endpoints: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        name = row.get("name")
        endpoint = known.get(name) if isinstance(name, str) else None
        if endpoint is None or endpoint.name in seen:
            continue
        seen.add(endpoint.name)
        if bound is None or endpoint.name not in bound:
            state, reason = "disabled", "not_configured"
        elif endpoint.capability not in caps:
            state, reason = "disabled", "missing_capability"
        else:
            state, reason = "runnable", None
        endpoints.append({
            "name": endpoint.name,
            "issue": endpoint.issue,
            "module": endpoint.module,
            "capability": endpoint.capability,
            "requires_idempotency": endpoint.requires_idempotency,
            "state": state,
            "reason": reason,
            "reason_label": strings[reason] if reason else strings["runnable"],
            "idempotency_label": (
                strings["requires_idempotency"]
                if endpoint.requires_idempotency else None),
            # Identifiers render LTR even inside an RTL console.
            "identifier_dir": "ltr",
        })

    runnable = sum(1 for e in endpoints if e["state"] == "runnable")
    return {
        "ok": True,
        "preview_only": True,
        "locale": loc,
        "dir": "rtl" if loc in RTL_LOCALES else "ltr",
        "title": strings["title"],
        "preview_only_label": strings["preview_only"],
        "endpoints": endpoints,
        "counts": {
            "total": len(endpoints),
            "runnable": runnable,
            "disabled": len(endpoints) - runnable,
        },
        "persistence": _persistence_summary(persistence, strings),
    }
