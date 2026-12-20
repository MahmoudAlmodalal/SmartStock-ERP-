"""Real host-app boot hookup for the preview console routes (#35).

The last binding between the merged preview stack and a running host
application: one ``boot_preview`` call at app startup installs the
fixed preview routes (via ``host_router_wiring``) exactly once, and
``shutdown_preview`` removes exactly those routes again.  Fail-closed
throughout:

* boot needs explicit host config -- ``smartstock_preview_boot``
  with ``enabled`` exactly ``True`` -- on top of the route/asset
  config the lower layers already require; a request payload can
  never enable, reconfigure or re-boot anything;
* the environment must be named and recognised; ``production``
  additionally needs ``allow_production`` exactly ``True``, so a
  copied dev config cannot silently expose the console in prod;
* the router is resolved from the app object only (the app itself
  when it is router-shaped, else ``app.router``); anything else is
  refused before a single route is added;
* boot is idempotent per app object: a second boot with the same
  route/asset fingerprint is a no-op report, a different
  fingerprint is refused (restart or shut down first) instead of
  stacking duplicate routes;
* an optional host ``register_shutdown`` hook receives the shutdown
  callable once; if registering it fails, the install is rolled
  back so the app never runs with routes it cannot tear down;
* if the boot marker cannot be recorded on the app, the install is
  likewise rolled back -- untracked routes are never left behind.

Preview-only: booting or shutting down performs no business writes;
handlers stay behind the preview API guards, and status reports
counts only.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from smartstock.host_router_wiring import (
    host_router_status,
    install_host_routes,
    uninstall_host_routes,
)
from smartstock.route_registration_wiring import route_table

_CONFIG_KEY = "smartstock_preview_boot"
_MARKER = "_smartstock_preview_boot"
_ENVIRONMENTS = ("development", "test", "staging", "production")


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True}


def _boot_config(site_config: Any) -> dict | None:
    """Validated boot config, else None (fail closed)."""
    if not isinstance(site_config, dict):
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None
    environment = config.get("environment")
    if environment not in _ENVIRONMENTS:
        return None
    if environment == "production" and \
            config.get("allow_production") is not True:
        return None
    return config


def _router_of(app: Any) -> Any:
    """The app's router: the app itself, else ``app.router``."""
    if callable(getattr(app, "add_route", None)) or \
            callable(getattr(app, "add_url_rule", None)):
        return app
    router = getattr(app, "router", None)
    if callable(getattr(router, "add_route", None)) or \
            callable(getattr(router, "add_url_rule", None)):
        return router
    return None


def _fingerprint(site_config: Any) -> str | None:
    table = route_table(site_config)
    if table.get("ok") is not True:
        return None
    payload = json.dumps(
        {"routes": [[r["name"], r["methods"], r["path"], r["handler"]]
                    for r in table["routes"]],
         "asset_sha256": table["asset_sha256"]},
        sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def boot_preview(
    site_config: Any,
    app: Any,
    handlers: Any,
    *,
    existing: Any = None,
    register_shutdown: Any = None,
) -> dict[str, Any]:
    """Install the preview routes on the host app exactly once."""
    config = _boot_config(site_config)
    if config is None:
        return _error("boot_not_configured")
    if register_shutdown is not None and \
            not callable(register_shutdown):
        return _error("shutdown_hook_invalid", 400)
    fingerprint = _fingerprint(site_config)
    if fingerprint is None:
        return route_table(site_config)
    marker = getattr(app, _MARKER, None)
    if marker is not None:
        if isinstance(marker, dict) and \
                marker.get("fingerprint") == fingerprint:
            return {"ok": True, "preview_only": True,
                    "already_booted": True,
                    "route_count": marker.get("route_count"),
                    "environment": config["environment"]}
        return _error("boot_conflict", 409)
    router = _router_of(app)
    if router is None:
        return _error("router_unsupported")
    result = install_host_routes(site_config, router, handlers, existing)
    if result.get("ok") is not True:
        return result
    names = list(result["registered"])
    try:
        setattr(app, _MARKER, {"fingerprint": fingerprint,
                                "route_count": len(names),
                                "names": names})
    except Exception:
        uninstall_host_routes(site_config, router, names)
        return _error("boot_marker_failed", 500)
    if register_shutdown is not None:
        def _shutdown() -> dict[str, Any]:
            return shutdown_preview(site_config, app)
        try:
            register_shutdown(_shutdown)
        except Exception:
            shutdown_preview(site_config, app)
            return _error("shutdown_hook_failed", 500)
    return {"ok": True, "preview_only": True, "already_booted": False,
            "registered": names, "endpoints": result.get("endpoints", []),
            "route_count": len(names),
            "environment": config["environment"]}


def shutdown_preview(site_config: Any, app: Any) -> dict[str, Any]:
    """Remove exactly the routes this boot installed; counts only."""
    marker = getattr(app, _MARKER, None)
    if not isinstance(marker, dict) or not marker.get("names"):
        return _error("not_booted", 409)
    router = _router_of(app)
    if router is None:
        return _error("router_unsupported")
    result = uninstall_host_routes(site_config, router,
                                   list(marker["names"]))
    if result.get("ok") is True:
        try:
            delattr(app, _MARKER)
        except Exception:
            pass
    return result


def boot_status(site_config: Any, app: Any) -> dict[str, Any]:
    """Counts-only boot status; never lists paths or handlers."""
    config = _boot_config(site_config)
    marker = getattr(app, _MARKER, None)
    router = _router_of(app)
    status = host_router_status(site_config, router) \
        if router is not None else {}
    return {
        "ok": True,
        "preview_only": True,
        "boot_configured": config is not None,
        "environment": config["environment"] if config else None,
        "booted": isinstance(marker, dict),
        "route_count": marker.get("route_count")
        if isinstance(marker, dict) else 0,
        "router_supported": router is not None,
        "existing_route_count": status.get("existing_route_count"),
    }
