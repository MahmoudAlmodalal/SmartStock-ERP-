"""HTTP binding for the SS preview API dispatch layer.

Translates one HTTP-shaped request into ``api_wiring.dispatch`` and
the resulting envelope back into an HTTP status.  Pure and fail-closed:
no persistence, no outbound calls, guests refused, and every malformed
input is rejected before a handler can run.  The Frappe whitelisted
method in ``smartstock.api.preview`` is a thin adapter over this.

Request contract (POST, ``application/json``)::

    {"endpoint": "sales.intake_preview", "payload": {...}}

The idempotency key comes from the ``Idempotency-Key`` header, falling
back to an ``idempotency_key`` body field.  The session resolver is
injected by the host app and returns ``(actor, capabilities)`` or
``None``; handlers are injected exactly as in ``api_wiring``.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from smartstock import api_wiring, persistence_wiring

MAX_BODY_BYTES = 64 * 1024

_STATUS_BY_CODE = {
    "unknown_endpoint": 404,
    "method_not_allowed": 405,
    "unauthenticated": 401,
    "forbidden": 403,
    "invalid_payload": 400,
    "invalid_payload_key": 400,
    "payload_too_large": 413,
    "payload_too_deep": 400,
    "string_too_long": 400,
    "unsupported_payload_type": 400,
    "idempotency_key_required": 400,
    "not_configured": 503,
    "idempotency_conflict": 409,
    "persistence_unavailable": 503,
    "handler_failed": 500,
    "invalid_result": 500,
}

SessionResolver = Callable[[], "tuple[str, Any] | None"]


def _refuse(status: int, code: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {
        "ok": False,
        "endpoint": None,
        "preview_only": True,
        "error": {"code": code, "message": message},
    }


def _header(headers: Any, name: str) -> str | None:
    if not isinstance(headers, Mapping):
        return None
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == name and isinstance(value, str):
            return value
    return None


def status_for(envelope: Mapping[str, Any]) -> int:
    if envelope.get("ok"):
        return 200
    code = (envelope.get("error") or {}).get("code")
    return _STATUS_BY_CODE.get(code, 400)


def handle_request(
    method: Any,
    headers: Any = None,
    body: Any = None,
    *,
    session: SessionResolver | None = None,
    handlers: Mapping[str, api_wiring.Handler] | None = None,
    persistence_config: Any = None,
    persistence_store: Any = None,
    now: Any = None,
) -> tuple[int, dict[str, Any]]:
    """Validate and dispatch one preview request; never raises."""
    if method != "POST":
        return _refuse(405, "method_not_allowed", "Preview endpoints require POST.")
    content_type = (_header(headers, "content-type") or "").split(";")[0].strip().lower()
    if content_type != "application/json":
        return _refuse(415, "unsupported_media_type", "Content-Type must be application/json.")
    if isinstance(body, (bytes, bytearray)):
        if len(body) > MAX_BODY_BYTES:
            return _refuse(413, "payload_too_large", "Request body too large.")
        try:
            body = bytes(body).decode("utf-8")
        except UnicodeDecodeError:
            return _refuse(400, "invalid_json", "Request body is not valid UTF-8 JSON.")
    if not isinstance(body, str) or not body.strip():
        return _refuse(400, "invalid_json", "Request body must be a JSON object.")
    if len(body.encode("utf-8")) > MAX_BODY_BYTES:
        return _refuse(413, "payload_too_large", "Request body too large.")
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        return _refuse(400, "invalid_json", "Request body is not valid JSON.")
    if not isinstance(parsed, dict):
        return _refuse(400, "invalid_payload", "Request body must be a JSON object.")
    actor: Any = None
    capabilities: Any = None
    if session is not None:
        try:
            resolved = session()
        except Exception:
            resolved = None
        if isinstance(resolved, (tuple, list)) and len(resolved) == 2:
            actor, capabilities = resolved
    if actor == "Guest":
        actor = None
    idempotency_key = _header(headers, "idempotency-key") or parsed.get("idempotency_key")
    if persistence_config is None:
        envelope = api_wiring.dispatch(
            parsed.get("endpoint"),
            method=method,
            actor=actor,
            capabilities=capabilities,
            payload=parsed.get("payload"),
            idempotency_key=idempotency_key,
            handlers=handlers,
        )
    else:
        # Config/store/clock come only from the host, never the body:
        # a payload cannot enable persistence or pick its own store.
        envelope = persistence_wiring.dispatch_persisted(
            parsed.get("endpoint"),
            config=persistence_config,
            store=persistence_store,
            now=now,
            method=method,
            actor=actor,
            capabilities=capabilities,
            payload=parsed.get("payload"),
            idempotency_key=idempotency_key,
            handlers=handlers,
        )
    return status_for(envelope), envelope


def catalogue(session: SessionResolver | None = None) -> tuple[int, dict[str, Any]]:
    """Callable-endpoint catalogue for the resolved session, if any."""
    actor: Any = None
    capabilities: Any = None
    if session is not None:
        try:
            resolved = session()
        except Exception:
            resolved = None
        if isinstance(resolved, (tuple, list)) and len(resolved) == 2:
            actor, capabilities = resolved
    if not isinstance(actor, str) or not actor.strip() or actor == "Guest":
        return _refuse(401, "unauthenticated", "An authenticated actor is required.")
    return 200, {
        "ok": True,
        "endpoint": None,
        "preview_only": True,
        "actor": actor,
        "endpoints": api_wiring.list_endpoints(capabilities),
    }
