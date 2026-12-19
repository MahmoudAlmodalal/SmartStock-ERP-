"""Host-page click wiring for the SS preview console (#35).

Pure, preview-only translation of a host-page click into the dispatch
request envelope ``http_wiring`` accepts.  It performs no dispatch, no
persistence, and no outbound calls; the host page owns the actual fetch
and feeds the response back through :func:`parse_click_response`.

Rules enforced here:
- fail-closed: the console view must declare ``preview_only is True``
  and the clicked endpoint must appear exactly once in that view with
  state ``runnable`` -- unknown, duplicated, disabled, or forged rows
  never produce a request, so the page cannot offer a call dispatch
  would refuse;
- the payload must be a JSON object within the same bounds the HTTP
  layer enforces (64 KiB serialized, bounded depth/keys), with string
  keys only and no secret-looking keys anywhere in the tree;
- an idempotency key is required exactly when the view row says so,
  must match a strict token pattern, and is carried both as the
  ``Idempotency-Key`` header and in the body;
- :class:`ClickSession` refuses a second in-flight click for the same
  endpoint (double-submit), allows retry only after a failure and
  only with the same idempotency key, and never replays a completed
  click;
- responses are classified without echoing secrets or nested payloads.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

_IDENT = re.compile(r"^[a-z][a-z0-9_.\-]{0,79}$")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{7,127}$")
_SECRET_KEY = re.compile(
    r"(secret|token|password|passwd|api[_-]?key|authorization|cookie|credential)",
    re.IGNORECASE,
)
_MAX_BODY_BYTES = 64 * 1024
_MAX_DEPTH = 8
_MAX_KEYS = 256
_MAX_ROWS = 64
_LOCALES = frozenset({"en", "ar", "de"})

_ERRORS = {
    "console_unavailable": {
        "en": "Preview console unavailable.",
        "ar": "وحدة المعاينة غير متاحة.",
        "de": "Vorschau-Konsole nicht verfügbar.",
    },
    "endpoint_not_runnable": {
        "en": "This preview is not available to run.",
        "ar": "هذه المعاينة غير متاحة للتشغيل.",
        "de": "Diese Vorschau kann nicht ausgeführt werden.",
    },
    "invalid_payload": {
        "en": "The preview input is not valid.",
        "ar": "مدخلات المعاينة غير صالحة.",
        "de": "Die Vorschau-Eingabe ist ungültig.",
    },
    "idempotency_key_required": {
        "en": "This preview needs an idempotency key.",
        "ar": "هذه المعاينة تحتاج مفتاح عدم تكرار.",
        "de": "Diese Vorschau benötigt einen Idempotenz-Schlüssel.",
    },
    "invalid_idempotency_key": {
        "en": "The idempotency key is not valid.",
        "ar": "مفتاح عدم التكرار غير صالح.",
        "de": "Der Idempotenz-Schlüssel ist ungültig.",
    },
    "double_submit": {
        "en": "This preview is already running.",
        "ar": "هذه المعاينة قيد التشغيل بالفعل.",
        "de": "Diese Vorschau läuft bereits.",
    },
    "already_completed": {
        "en": "This preview already completed.",
        "ar": "هذه المعاينة اكتملت بالفعل.",
        "de": "Diese Vorschau ist bereits abgeschlossen.",
    },
}


def _locale(view: Any) -> str:
    if isinstance(view, Mapping):
        loc = view.get("locale")
        if isinstance(loc, str) and loc in _LOCALES:
            return loc
    return "en"


def _error(code: str, locale: str) -> dict[str, Any]:
    return {
        "ok": False,
        "error": code,
        "message": _ERRORS[code][locale],
        "preview_only": True,
    }


def _runnable_row(view: Mapping[str, Any], endpoint: Any) -> Mapping[str, Any] | None:
    if not (isinstance(endpoint, str) and _IDENT.match(endpoint)):
        return None
    rows = view.get("endpoints")
    if not isinstance(rows, (list, tuple)):
        return None
    matches = [
        row
        for row in rows[:_MAX_ROWS]
        if isinstance(row, Mapping) and row.get("name") == endpoint
    ]
    if len(matches) != 1:
        return None
    row = matches[0]
    if row.get("state") != "runnable":
        return None
    capability = row.get("capability")
    if not (isinstance(capability, str) and _IDENT.match(capability)):
        return None
    return row


def _payload_ok(payload: Any) -> bool:
    if not isinstance(payload, Mapping):
        return False
    keys_seen = 0

    def walk(value: Any, depth: int) -> bool:
        nonlocal keys_seen
        if depth > _MAX_DEPTH:
            return False
        if isinstance(value, Mapping):
            for key, item in value.items():
                keys_seen += 1
                if keys_seen > _MAX_KEYS:
                    return False
                if not isinstance(key, str) or not key or len(key) > 200:
                    return False
                if _SECRET_KEY.search(key):
                    return False
                if not walk(item, depth + 1):
                    return False
            return True
        if isinstance(value, (list, tuple)):
            return all(walk(item, depth + 1) for item in value)
        return value is None or isinstance(value, (str, int, float, bool))

    if not walk(payload, 0):
        return False
    try:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return False
    return len(encoded.encode("utf-8")) <= _MAX_BODY_BYTES


def build_click_request(
    view: Any,
    endpoint: Any,
    payload: Any,
    idempotency_key: Any = None,
) -> dict[str, Any]:
    """Build the dispatch request envelope for one console click.

    Returns ``{"ok": True, "request": {...}}`` or a localized
    fail-closed error dict; never raises on forged input.
    """
    locale = _locale(view)
    if not isinstance(view, Mapping) or view.get("preview_only") is not True:
        return _error("console_unavailable", locale)
    row = _runnable_row(view, endpoint)
    if row is None:
        return _error("endpoint_not_runnable", locale)
    if not _payload_ok(payload):
        return _error("invalid_payload", locale)
    requires_key = row.get("requires_idempotency") is True
    if idempotency_key is None and requires_key:
        return _error("idempotency_key_required", locale)
    if idempotency_key is not None and not (
        isinstance(idempotency_key, str) and _IDEMPOTENCY_KEY.match(idempotency_key)
    ):
        return _error("invalid_idempotency_key", locale)
    body: dict[str, Any] = {"endpoint": endpoint, "payload": dict(payload)}
    headers = {"Content-Type": "application/json"}
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
        headers["Idempotency-Key"] = idempotency_key
    return {
        "ok": True,
        "preview_only": True,
        "request": {
            "method": "POST",
            "headers": headers,
            "body": body,
            "endpoint": endpoint,
            "capability": row["capability"],
            "idempotency_key": idempotency_key,
        },
    }


class ClickSession:
    """Double-submit guard for host-page preview clicks.

    One in-flight click per endpoint; a failed click may be retried
    only with the same idempotency key; a completed click is final.
    """

    def __init__(self) -> None:
        self._state: dict[str, dict[str, Any]] = {}

    def begin(self, built: Any) -> dict[str, Any]:
        if not isinstance(built, Mapping) or built.get("ok") is not True:
            return {"ok": False, "error": "invalid_request", "preview_only": True}
        request = built.get("request")
        if not isinstance(request, Mapping):
            return {"ok": False, "error": "invalid_request", "preview_only": True}
        endpoint = request.get("endpoint")
        if not (isinstance(endpoint, str) and _IDENT.match(endpoint)):
            return {"ok": False, "error": "invalid_request", "preview_only": True}
        key = request.get("idempotency_key")
        current = self._state.get(endpoint)
        if current is not None:
            if current["state"] == "in_flight":
                return _error("double_submit", "en")
            if current["state"] == "completed":
                return _error("already_completed", "en")
            if current["state"] == "failed" and current["idempotency_key"] != key:
                return _error("invalid_idempotency_key", "en")
        self._state[endpoint] = {"state": "in_flight", "idempotency_key": key}
        return {"ok": True, "endpoint": endpoint, "state": "in_flight",
                "preview_only": True}

    def complete(self, endpoint: Any, succeeded: Any) -> dict[str, Any]:
        if not (isinstance(endpoint, str) and endpoint in self._state):
            return {"ok": False, "error": "unknown_endpoint", "preview_only": True}
        current = self._state[endpoint]
        if current["state"] != "in_flight":
            return {"ok": False, "error": "not_in_flight", "preview_only": True}
        current["state"] = "completed" if succeeded is True else "failed"
        return {"ok": True, "endpoint": endpoint, "state": current["state"],
                "preview_only": True}

    def status(self) -> dict[str, Any]:
        counts = {"in_flight": 0, "completed": 0, "failed": 0}
        for entry in self._state.values():
            counts[entry["state"]] += 1
        return {"ok": True, "counts": counts, "preview_only": True}


def parse_click_response(status: Any, body: Any) -> dict[str, Any]:
    """Classify a dispatch HTTP response without echoing secrets."""
    if not isinstance(status, int) or isinstance(status, bool):
        return {"ok": False, "error": "invalid_response", "preview_only": True}
    if not isinstance(body, Mapping):
        return {"ok": False, "error": "invalid_response", "status": status,
                "preview_only": True}
    if 200 <= status < 300 and body.get("ok") is True:
        result = body.get("result")
        return {
            "ok": True,
            "status": status,
            "result_keys": sorted(
                key for key in result
                if isinstance(key, str) and not _SECRET_KEY.search(key)
            )[:32] if isinstance(result, Mapping) else [],
            "preview_only": True,
        }
    code = body.get("error")
    if not (isinstance(code, str) and _IDENT.match(code)):
        code = "dispatch_failed"
    return {"ok": False, "error": code, "status": status, "preview_only": True}
