"""Browser fetch adapter for the SmartStock preview console (#35).

Renders the small, static JavaScript transport the host page loads so
``host_fetch_wiring.execute_click`` has a real browser ``fetch`` behind
its injected-transport contract.  Fail-closed throughout:

* the dispatch path and default timeout are host-supplied at render
  time, validated exactly like ``host_fetch_wiring`` (same-origin
  relative path only, timeout 1..60s), and baked into the script as
  JSON literals -- never interpolated raw, and no secret (CSRF token,
  credential, payload) is ever rendered into it;
* the generated transport re-validates every descriptor in the
  browser before sending: exact configured path, POST, same-origin
  credentials, a header whitelist (Content-Type, Accept,
  Idempotency-Key, X-Frappe-CSRF-Token), JSON content type and a
  bounded string body -- anything else throws a generic error and
  nothing is sent;
* the request itself is pinned: ``redirect: "error"``,
  ``cache: "no-store"``, ``referrerPolicy: "same-origin"`` and an
  ``AbortController`` timeout bounded to 1..60s, so a forged
  descriptor cannot redirect, cache or hang the preview call;
* responses are returned as ``{status, body}`` for
  ``host_fetch_wiring`` classification, with the response text capped
  before parsing; network/abort/oversize failures throw one generic
  ``transport_failed`` error that echoes no URL, header or body;
* the script touches no DOM, storage, cookie or console API and
  contains no ``eval`` -- it only defines
  ``window.SmartStockPreviewTransport``.

Preview-only: the adapter sends preview dispatch requests and nothing
else.  Rendering it performs no writes.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_PATH = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/-]{1,255}$")
_MIN_TIMEOUT = 1
_MAX_TIMEOUT = 60
_DEFAULT_TIMEOUT = 15
_MAX_BODY_BYTES = 64 * 1024
_MAX_RESPONSE_BYTES = 256 * 1024
_FILENAME = "smartstock-preview-transport.js"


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


def _valid_timeout(value: Any) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and _MIN_TIMEOUT <= value <= _MAX_TIMEOUT
    )


_JS_TEMPLATE = """\
"use strict";
(function () {
  var DISPATCH_PATH = __PATH__;
  var DEFAULT_TIMEOUT_SECONDS = __TIMEOUT__;
  var MAX_BODY_BYTES = __MAX_BODY__;
  var MAX_RESPONSE_BYTES = __MAX_RESPONSE__;
  var ALLOWED_HEADERS = {
    "Content-Type": true,
    "Accept": true,
    "Idempotency-Key": true,
    "X-Frappe-CSRF-Token": true
  };
  function fail() { throw new Error("transport_failed"); }
  function byteLength(text) {
    return new TextEncoder().encode(text).length;
  }
  window.SmartStockPreviewTransport = async function (descriptor) {
    if (!descriptor || typeof descriptor !== "object") fail();
    if (descriptor.url !== DISPATCH_PATH) fail();
    if (descriptor.method !== "POST") fail();
    if (descriptor.credentials !== "same-origin") fail();
    if (typeof descriptor.body !== "string") fail();
    if (byteLength(descriptor.body) > MAX_BODY_BYTES) fail();
    var headers = descriptor.headers;
    if (!headers || typeof headers !== "object") fail();
    var names = Object.keys(headers);
    for (var i = 0; i < names.length; i++) {
      if (!ALLOWED_HEADERS[names[i]]) fail();
      if (typeof headers[names[i]] !== "string") fail();
    }
    if (headers["Content-Type"] !== "application/json") fail();
    var timeout = descriptor.timeout_seconds;
    if (typeof timeout !== "number" || !isFinite(timeout) ||
        Math.floor(timeout) !== timeout || timeout < 1 || timeout > 60) {
      timeout = DEFAULT_TIMEOUT_SECONDS;
    }
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); },
                           timeout * 1000);
    var response;
    try {
      response = await fetch(DISPATCH_PATH, {
        method: "POST",
        headers: headers,
        body: descriptor.body,
        credentials: "same-origin",
        redirect: "error",
        cache: "no-store",
        referrerPolicy: "same-origin",
        signal: controller.signal
      });
    } catch (err) {
      fail();
    } finally {
      clearTimeout(timer);
    }
    var text;
    try {
      text = await response.text();
    } catch (err) {
      fail();
    }
    if (byteLength(text) > MAX_RESPONSE_BYTES) fail();
    var body = text;
    try { body = JSON.parse(text); } catch (err) { body = text; }
    return { status: response.status, body: body };
  };
})();
"""


def render_browser_adapter(
    path: Any,
    timeout_seconds: Any = _DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Render the static browser transport script for one dispatch path.

    Returns the script text with its SHA-256 and byte size so the host
    can serve it as a pinned static asset.  Invalid host configuration
    fails closed and renders nothing.
    """
    if not _valid_path(path):
        return _error("invalid_dispatch_path")
    if not _valid_timeout(timeout_seconds):
        return _error("invalid_timeout")
    script = (
        _JS_TEMPLATE.replace("__PATH__", json.dumps(path))
        .replace("__TIMEOUT__", str(timeout_seconds))
        .replace("__MAX_BODY__", str(_MAX_BODY_BYTES))
        .replace("__MAX_RESPONSE__", str(_MAX_RESPONSE_BYTES))
    )
    encoded = script.encode("utf-8")
    return {
        "ok": True,
        "preview_only": True,
        "filename": _FILENAME,
        "content_type": "application/javascript",
        "javascript": script,
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "bytes": len(encoded),
        "dispatch_path": path,
        "timeout_seconds": timeout_seconds,
    }


def adapter_manifest(
    path: Any,
    timeout_seconds: Any = _DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Counts-and-checksum-only manifest for the rendered adapter.

    Carries no script text and no secret, so it is safe to log or show
    in the console persistence/status banner.
    """
    rendered = render_browser_adapter(path, timeout_seconds)
    if rendered.get("ok") is not True:
        return rendered
    return {
        "ok": True,
        "preview_only": True,
        "filename": rendered["filename"],
        "content_type": rendered["content_type"],
        "sha256": rendered["sha256"],
        "bytes": rendered["bytes"],
        "dispatch_path": rendered["dispatch_path"],
        "timeout_seconds": rendered["timeout_seconds"],
        "global_name": "SmartStockPreviewTransport",
    }
