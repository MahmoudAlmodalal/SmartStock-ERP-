"""Host-page route registration for the preview console (#35).

Registers the exact preview routes with the host router, fail-closed:

* registration happens only when the host explicitly enables
  ``smartstock_preview_routes`` in site config *and* the preview
  asset itself is configured (``asset_serving_wiring``); a request
  or payload can never enable routes or change their paths;
* the route table is fixed: the content-addressed transport asset
  (GET/HEAD), preview dispatch (POST), catalogue, console and
  persistence status (GET) -- no wildcards, no prefix routes, no
  guest access, every route preview-only;
* existing host routes are checked first: any method+path (or a
  wildcard/prefix host route that would shadow a preview route)
  already present refuses the whole registration, so preview routes
  never silently override or hide behind host routes;
* routes are added through a host-injected ``add_route`` callable
  only after the full table validates; if the host router fails
  part-way, already-added routes are removed through the injected
  ``remove_route`` callable (best effort) and the failure is
  reported generically -- a half-registered table is never
  reported as success;
* ``match_route`` resolves one request to exactly one registered
  route (the asset route only for the currently configured hash),
  refusing unknown paths, wrong methods and traversal generically.

Preview-only: registering or matching routes performs no business
writes; dispatch itself stays behind the preview API guards.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from smartstock.asset_serving_wiring import asset_status, asset_url

_CONFIG_KEY = "smartstock_preview_routes"
_API_PREFIX = "/api/method/smartstock.api.preview"
_ASSET_PATTERN = (
    "/assets/smartstock-preview/{hash16}/smartstock-preview-transport.js"
)
_HASH_SEGMENT = re.compile(r"^[0-9a-f]{16}$")
_MAX_EXISTING_ROUTES = 10_000

# (name, methods, path or pattern, handler name)
_ROUTES = (
    ("preview_asset", ("GET", "HEAD"), _ASSET_PATTERN, "serve_asset"),
    ("preview_dispatch", ("POST",), f"{_API_PREFIX}.dispatch_preview",
     "dispatch_preview"),
    ("preview_catalogue", ("GET",), f"{_API_PREFIX}.preview_catalogue",
     "preview_catalogue"),
    ("preview_console", ("GET",), f"{_API_PREFIX}.preview_console",
     "preview_console"),
    ("preview_persistence_status", ("GET",),
     f"{_API_PREFIX}.preview_persistence_status",
     "preview_persistence_status"),
)


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True}


def _enabled(site_config: Any) -> bool:
    if not isinstance(site_config, dict):
        return False
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return False
    # Routes are pointless (and refused) without the configured asset.
    return asset_url(site_config).get("ok") is True


def route_table(site_config: Any) -> dict[str, Any]:
    """The fixed preview route table, or refusal when unconfigured."""
    if not _enabled(site_config):
        return _error("routes_not_configured")
    asset = asset_url(site_config)
    routes = []
    for name, methods, path, handler in _ROUTES:
        routes.append({
            "name": name,
            "methods": list(methods),
            "path": path,
            "handler": handler,
            "guest": False,
            "preview_only": True,
        })
    return {
        "ok": True,
        "preview_only": True,
        "routes": routes,
        "asset_url": asset["url"],
        "asset_sha256": asset["sha256"],
    }


def _normalise_existing(existing: Any) -> list[tuple[str, str]] | None:
    """Validate host route rows to (method, path) pairs, else None."""
    if not isinstance(existing, (list, tuple)):
        return None
    if len(existing) > _MAX_EXISTING_ROUTES:
        return None
    pairs = []
    for row in existing:
        if not isinstance(row, dict):
            return None
        method, path = row.get("method"), row.get("path")
        if not isinstance(method, str) or not isinstance(path, str):
            return None
        if not method or not path.startswith("/"):
            return None
        pairs.append((method.upper(), path))
    return pairs


def _conflicts(existing: list[tuple[str, str]]) -> list[str]:
    """Names of preview routes shadowed/clashing with host routes."""
    clashed = []
    for name, methods, path, _handler in _ROUTES:
        for method, host_path in existing:
            if method not in methods and method != "*":
                continue
            if host_path == path:
                clashed.append(name)
                break
            # Wildcard/prefix host routes that would swallow ours.
            if host_path.endswith("/*") and (
                path == host_path[:-2]
                or path.startswith(host_path[:-1])
                or path.startswith(host_path[:-2] + ".")
            ):
                clashed.append(name)
                break
            if host_path == "/*" or host_path == "*":
                clashed.append(name)
                break
            # A concrete host asset path under our pattern also clashes.
            if name == "preview_asset" and _asset_path_matches(host_path):
                clashed.append(name)
                break
    return clashed


def _asset_path_matches(path: Any) -> str | None:
    """Hash segment of an exact asset-shaped path, else None."""
    if not isinstance(path, str):
        return None
    parts = path.split("/")
    if len(parts) != 5 or parts[0] != "":
        return None
    if parts[1] != "assets" or parts[2] != "smartstock-preview":
        return None
    if parts[4] != "smartstock-preview-transport.js":
        return None
    if not _HASH_SEGMENT.match(parts[3]):
        return None
    return parts[3]


def check_registration(site_config: Any, existing: Any) -> dict[str, Any]:
    """Validate registration against host routes without adding any."""
    table = route_table(site_config)
    if table.get("ok") is not True:
        return table
    pairs = _normalise_existing(existing)
    if pairs is None:
        return _error("invalid_existing_routes", 400)
    clashed = _conflicts(pairs)
    if clashed:
        return {**_error("route_conflict", 409), "conflicts": clashed}
    return {
        "ok": True,
        "preview_only": True,
        "routes": table["routes"],
        "route_count": len(table["routes"]),
        "existing_count": len(pairs),
    }


def register_routes(
    site_config: Any,
    existing: Any,
    add_route: Callable[[dict[str, Any]], Any],
    remove_route: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Register every preview route, or none (rollback on failure)."""
    checked = check_registration(site_config, existing)
    if checked.get("ok") is not True:
        return checked
    if not callable(add_route):
        return _error("router_unavailable")
    added: list[dict[str, Any]] = []
    for route in checked["routes"]:
        try:
            result = add_route(dict(route))
        except Exception:
            result = None
        if result is False or result is None:
            rolled_back = 0
            if callable(remove_route):
                for done in reversed(added):
                    try:
                        if remove_route(dict(done)) is not False:
                            rolled_back += 1
                    except Exception:
                        pass
            return {
                **_error("registration_failed"),
                "added": len(added),
                "rolled_back": rolled_back,
                "failed_route": route["name"],
            }
        added.append(route)
    return {
        "ok": True,
        "preview_only": True,
        "registered": [route["name"] for route in added],
        "route_count": len(added),
    }


def match_route(site_config: Any, method: Any, path: Any) -> dict[str, Any]:
    """Resolve one request to its preview route, generically refused."""
    if not _enabled(site_config):
        return _error("routes_not_configured")
    if not isinstance(method, str) or not isinstance(path, str):
        return _error("route_not_found", 404)
    if "?" in path or "#" in path or "\\" in path or ".." in path:
        return _error("route_not_found", 404)
    asset = asset_url(site_config)
    for name, methods, route_path, handler in _ROUTES:
        if name == "preview_asset":
            segment = _asset_path_matches(path)
            if segment is None or segment != asset["sha256"][:16]:
                continue
        elif path != route_path:
            continue
        if method not in methods:
            return {**_error("method_not_allowed", 405),
                    "allow": list(methods)}
        return {
            "ok": True,
            "preview_only": True,
            "name": name,
            "handler": handler,
            "method": method,
            "path": path,
            "guest": False,
        }
    return _error("route_not_found", 404)


def route_status(site_config: Any) -> dict[str, Any]:
    """Counts-and-checksum-only status; safe for banners/logs."""
    if not _enabled(site_config):
        return {"ok": True, "preview_only": True, "enabled": False,
                "route_count": 0}
    status = asset_status(site_config)
    return {
        "ok": True,
        "preview_only": True,
        "enabled": True,
        "route_count": len(_ROUTES),
        "methods": sorted({m for _n, ms, _p, _h in _ROUTES for m in ms}),
        "asset_sha256": status.get("sha256"),
    }
