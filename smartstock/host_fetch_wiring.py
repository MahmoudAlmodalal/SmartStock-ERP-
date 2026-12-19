"""Host fetch binding for the SmartStock preview console (#35).

Executes one click envelope built by ``console_page_wiring`` through a
host-injected transport (the browser ``fetch`` adapter on the host page,
or any callable with the same shape in tests).  Fail-closed throughout:

* the dispatch path is host-supplied and must be a same-origin relative
  path -- schemes, hosts, queries, fragments and ``..`` are refused, so a
  forged envelope can never redirect the request off-site;
* the envelope is re-validated (POST, JSON content type, endpoint and
  body agree, idempotency header/body agree) before anything is sent;
* an optional host CSRF token is attached as a header and never echoed
  in any result;
* a transport exception is retried exactly once, and only when the
  request carries an idempotency key (same key, same body); an HTTP
  response is never retried;
* when a ``ClickSession`` is supplied its double-submit guard wraps the
  call, so a completed click cannot be sent again;
* responses are classified through ``parse_click_response`` -- result
  values and secrets are never returned, only safe result keys.

Preview-only: this binding sends preview dispatch requests and nothing
else.  It performs no writes of its own.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from smartstock.console_page_wiring import ClickSession, parse_click_response

_PATH = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/-]{1,255}$")
_IDENT = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,127}$")
_CSRF_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{8,512}$")
_MAX_BODY_BYTES = 64 * 1024
_MIN_TIMEOUT = 1
_MAX_TIMEOUT = 60
_DEFAULT_TIMEOUT = 15


def _error(code: str) -> dict[str, Any]:
    return {"ok": False, "error": code, "preview_only": True}


def _valid_path(path: Any) -> bool:
    return (
        isinstance(path, str)
        and bool(_PATH.match(path))
        and ".." not in path
        and "//" not in path
        and "?" not in path
        and "#" not in path
        and "\\" not in path
    )


def _valid_envelope(built: Any) -> Mapping[str, Any] | None:
    if not isinstance(built, Mapping) or built.get("ok") is not True:
        return None
    if built.get("preview_only") is not True:
        return None
    request = built.get("request")
    if not isinstance(request, Mapping):
        return None
    if request.get("method") != "POST":
        return None
    endpoint = request.get("endpoint")
    if not (isinstance(endpoint, str) and _IDENT.match(endpoint)):
        return None
    headers = request.get("headers")
    if not isinstance(headers, Mapping):
        return None
    if headers.get("Content-Type") != "application/json":
        return None
    body = request.get("body")
    if not isinstance(body, Mapping) or body.get("endpoint") != endpoint:
        return None
    if not isinstance(body.get("payload"), Mapping):
        return None
    key = request.get("idempotency_key")
    if key is None:
        if "Idempotency-Key" in headers or "idempotency_key" in body:
            return None
    else:
        if not (isinstance(key, str) and _IDEMPOTENCY_KEY.match(key)):
            return None
        if headers.get("Idempotency-Key") != key:
            return None
        if body.get("idempotency_key") != key:
            return None
    try:
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    if len(encoded.encode("utf-8")) > _MAX_BODY_BYTES:
        return None
    return request


def build_fetch_request(
    built: Any,
    path: Any,
    csrf_token: Any = None,
    timeout_seconds: Any = _DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Validate a click envelope into a host fetch request descriptor.

    The descriptor is what the host transport receives: same-origin
    relative ``url``, POST, JSON body text, bounded timeout and
    ``credentials: same-origin``.  Nothing is sent here.
    """
    if not _valid_path(path):
        return _error("invalid_dispatch_path")
    if csrf_token is not None and not (
        isinstance(csrf_token, str) and _CSRF_TOKEN.match(csrf_token)
    ):
        return _error("invalid_csrf_token")
    if (
        not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or not (_MIN_TIMEOUT <= timeout_seconds <= _MAX_TIMEOUT)
    ):
        return _error("invalid_timeout")
    request = _valid_envelope(built)
    if request is None:
        return _error("invalid_request")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    key = request.get("idempotency_key")
    if key is not None:
        headers["Idempotency-Key"] = key
    if csrf_token is not None:
        headers["X-Frappe-CSRF-Token"] = csrf_token
    return {
        "ok": True,
        "preview_only": True,
        "fetch": {
            "url": path,
            "method": "POST",
            "headers": headers,
            "body": json.dumps(
                dict(request["body"]), ensure_ascii=False, separators=(",", ":")
            ),
            "credentials": "same-origin",
            "timeout_seconds": timeout_seconds,
            "endpoint": request["endpoint"],
            "idempotency_key": key,
        },
    }


def _classify(raw: Any) -> dict[str, Any]:
    """Normalize a transport return into a classified result."""
    status: Any = None
    body: Any = None
    if isinstance(raw, Mapping):
        status, body = raw.get("status"), raw.get("body")
    elif isinstance(raw, (tuple, list)) and len(raw) == 2:
        status, body = raw
    else:
        return _error("invalid_response")
    if isinstance(body, (str, bytes)):
        try:
            body = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return {
                "ok": False,
                "error": "invalid_response",
                "status": status if isinstance(status, int) else None,
                "preview_only": True,
            }
    return parse_click_response(status, body)


def execute_click(
    built: Any,
    transport: Any,
    path: Any,
    csrf_token: Any = None,
    timeout_seconds: Any = _DEFAULT_TIMEOUT,
    session: Any = None,
) -> dict[str, Any]:
    """Send one preview click through the host transport, fail-closed.

    ``transport`` is a host callable receiving the fetch descriptor and
    returning ``(status, body)`` or ``{"status": ..., "body": ...}``
    where body is a mapping or JSON text.  Transport exceptions are
    reported generically (never echoing exception text) and retried
    once only when an idempotency key makes the retry safe.
    """
    if not callable(transport):
        return _error("transport_unavailable")
    if session is not None and not isinstance(session, ClickSession):
        return _error("invalid_session")
    descriptor = build_fetch_request(built, path, csrf_token, timeout_seconds)
    if descriptor.get("ok") is not True:
        return descriptor
    fetch = descriptor["fetch"]
    endpoint = fetch["endpoint"]
    if session is not None:
        begun = session.begin(built)
        if begun.get("ok") is not True:
            return begun
    attempts = 2 if fetch["idempotency_key"] is not None else 1
    result: dict[str, Any] = _error("transport_failed")
    for _ in range(attempts):
        try:
            raw = transport(dict(fetch))
        except Exception:
            result = _error("transport_failed")
            continue
        result = _classify(raw)
        break
    if session is not None:
        session.complete(endpoint, result.get("ok") is True)
    return {**result, "endpoint": endpoint, "preview_only": True}
