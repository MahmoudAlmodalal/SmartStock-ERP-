"""Host-page asset serving/loading for the preview transport (#35).

Binds ``browser_adapter_wiring`` to the host page: the rendered
``window.SmartStockPreviewTransport`` script is served as one pinned,
content-addressed static asset and loaded with a Subresource
Integrity tag.  Fail-closed throughout:

* configuration is host-only (``smartstock_preview_asset`` site
  config): the asset is served only when the host explicitly enables
  it with a valid dispatch path; a payload or request can never
  enable it, change the path, or change the timeout;
* the asset URL embeds the first 16 hex chars of the script SHA-256,
  so a stale or forged URL (wrong hash, wrong filename, traversal,
  query smuggling) is a generic 404 and serves nothing;
* only GET/HEAD are answered; responses carry a strong ETag (the
  full SHA-256), ``If-None-Match`` yields a bodyless 304, and the
  headers pin ``X-Content-Type-Options: nosniff``, a bounded
  immutable cache lifetime and no cookies;
* the loader tag is external-only (no inline script, so a strict
  CSP needs no ``unsafe-inline``), carries ``integrity`` SRI
  (SHA-256, base64) plus ``defer``, and an optional host nonce is
  validated to a strict token charset before it is escaped in;
* ``verify_asset`` re-checks served bytes against the manifest
  (size + SHA-256) so a corrupted or swapped asset is refused
  instead of executed, and the loading plan refuses to proceed
  unless the transport global is present after load.

Preview-only: serving/loading the asset performs no writes and the
script itself only sends preview dispatch requests.
"""

from __future__ import annotations

import base64
import hashlib
import html
import re
from typing import Any

from smartstock.browser_adapter_wiring import adapter_manifest, render_browser_adapter

_CONFIG_KEY = "smartstock_preview_asset"
_FILENAME = "smartstock-preview-transport.js"
_ASSET_PREFIX = "/assets/smartstock-preview"
_HASH_SEGMENT = re.compile(r"^[0-9a-f]{16}$")
_NONCE = re.compile(r"^[A-Za-z0-9+/=_-]{16,128}$")
_MAX_AGE_SECONDS = 31_536_000  # one year; URL is content-addressed
_METHODS = ("GET", "HEAD")


def _error(code: str, status: int = 404) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status, "preview_only": True}


def _host_config(site_config: Any) -> dict[str, Any] | None:
    """Return the validated host asset config, or None (fail closed)."""
    if not isinstance(site_config, dict):
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict):
        return None
    if config.get("enabled") is not True:
        return None
    manifest = adapter_manifest(
        config.get("dispatch_path"), config.get("timeout_seconds", 15)
    )
    if manifest.get("ok") is not True:
        return None
    return manifest


def asset_url(site_config: Any) -> dict[str, Any]:
    """Content-addressed URL + SRI for the enabled asset, else refusal."""
    manifest = _host_config(site_config)
    if manifest is None:
        return _error("asset_not_configured", 503)
    digest = bytes.fromhex(manifest["sha256"])
    return {
        "ok": True,
        "preview_only": True,
        "url": f"{_ASSET_PREFIX}/{manifest['sha256'][:16]}/{_FILENAME}",
        "filename": _FILENAME,
        "sha256": manifest["sha256"],
        "integrity": "sha256-" + base64.b64encode(digest).decode("ascii"),
        "bytes": manifest["bytes"],
        "global_name": manifest["global_name"],
    }


def _parse_asset_path(path: Any) -> str | None:
    """Return the hash segment of an exact asset path, else None."""
    if not isinstance(path, str):
        return None
    parts = path.split("/")
    # ['', 'assets', 'smartstock-preview', '<hash16>', filename]
    if len(parts) != 5 or parts[0] != "":
        return None
    if parts[1] != "assets" or parts[2] != "smartstock-preview":
        return None
    if parts[4] != _FILENAME or not _HASH_SEGMENT.match(parts[3]):
        return None
    return parts[3]


def serve_asset(site_config: Any, request: Any) -> dict[str, Any]:
    """Answer one host request for the pinned transport asset.

    ``request`` is host-shaped: ``{method, path, headers}``.  Anything
    other than an exact content-addressed GET/HEAD for the currently
    configured script is refused generically and serves no bytes.
    """
    manifest = _host_config(site_config)
    if manifest is None:
        return _error("asset_not_configured", 503)
    if not isinstance(request, dict):
        return _error("invalid_request", 400)
    method = request.get("method")
    if method not in _METHODS:
        return _error("method_not_allowed", 405)
    segment = _parse_asset_path(request.get("path"))
    if segment is None or segment != manifest["sha256"][:16]:
        return _error("asset_not_found", 404)
    etag = f'"{manifest["sha256"]}"'
    headers = {
        "Content-Type": "application/javascript; charset=utf-8",
        "ETag": etag,
        "Cache-Control": f"public, max-age={_MAX_AGE_SECONDS}, immutable",
        "X-Content-Type-Options": "nosniff",
        "Content-Length": str(manifest["bytes"]),
    }
    request_headers = request.get("headers")
    if isinstance(request_headers, dict):
        if_none_match = request_headers.get("If-None-Match")
        if if_none_match == etag or if_none_match == "*":
            return {
                "ok": True,
                "preview_only": True,
                "status": 304,
                "headers": headers,
                "body": "",
            }
    rendered = render_browser_adapter(
        manifest["dispatch_path"], manifest["timeout_seconds"]
    )
    if rendered.get("ok") is not True or rendered["sha256"] != manifest["sha256"]:
        return _error("asset_unavailable", 503)
    return {
        "ok": True,
        "preview_only": True,
        "status": 200,
        "headers": headers,
        "body": "" if method == "HEAD" else rendered["javascript"],
    }


def script_tag(site_config: Any, nonce: Any = None) -> dict[str, Any]:
    """External-only loader tag with SRI; never inline script."""
    asset = asset_url(site_config)
    if asset.get("ok") is not True:
        return asset
    nonce_attr = ""
    if nonce is not None:
        if not isinstance(nonce, str) or not _NONCE.match(nonce):
            return _error("invalid_nonce", 400)
        nonce_attr = f' nonce="{html.escape(nonce, quote=True)}"'
    tag = (
        f'<script src="{html.escape(asset["url"], quote=True)}"'
        f' integrity="{html.escape(asset["integrity"], quote=True)}"'
        f' crossorigin="anonymous" defer{nonce_attr}></script>'
    )
    return {"ok": True, "preview_only": True, "tag": tag, "url": asset["url"]}


def verify_asset(body: Any, site_config: Any) -> dict[str, Any]:
    """Check fetched bytes against the configured manifest exactly."""
    manifest = _host_config(site_config)
    if manifest is None:
        return _error("asset_not_configured", 503)
    if isinstance(body, str):
        encoded = body.encode("utf-8")
    elif isinstance(body, (bytes, bytearray)):
        encoded = bytes(body)
    else:
        return _error("asset_mismatch", 422)
    if len(encoded) != manifest["bytes"]:
        return _error("asset_mismatch", 422)
    if hashlib.sha256(encoded).hexdigest() != manifest["sha256"]:
        return _error("asset_mismatch", 422)
    return {"ok": True, "preview_only": True, "sha256": manifest["sha256"]}


def loading_plan(site_config: Any, nonce: Any = None) -> dict[str, Any]:
    """Ordered host-page loading steps; refuses when unconfigured."""
    tag = script_tag(site_config, nonce)
    if tag.get("ok") is not True:
        return tag
    asset = asset_url(site_config)
    return {
        "ok": True,
        "preview_only": True,
        "steps": [
            {"step": "insert_script_tag", "tag": tag["tag"]},
            {"step": "await_load", "url": asset["url"]},
            {
                "step": "require_global",
                "global_name": asset["global_name"],
                "on_missing": "refuse_preview",
            },
        ],
        "global_name": asset["global_name"],
        "sha256": asset["sha256"],
    }


def asset_status(site_config: Any) -> dict[str, Any]:
    """Counts-and-checksum-only status; safe for banners/logs."""
    manifest = _host_config(site_config)
    if manifest is None:
        return {"ok": True, "preview_only": True, "enabled": False}
    return {
        "ok": True,
        "preview_only": True,
        "enabled": True,
        "filename": _FILENAME,
        "sha256": manifest["sha256"],
        "bytes": manifest["bytes"],
        "url": f"{_ASSET_PREFIX}/{manifest['sha256'][:16]}/{_FILENAME}",
    }
