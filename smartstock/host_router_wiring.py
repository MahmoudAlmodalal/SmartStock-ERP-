"""Real host-router hookup for the preview console routes (#35).

Binds the fixed table from ``route_registration_wiring`` onto an
actual host router object, fail-closed:

* two router shapes are supported -- a simple ``add_route`` /
  ``remove_route`` router (route dict in, truthy out) and a
  Werkzeug/Flask-shaped ``add_url_rule`` router (the asset
  ``{hash16}`` segment becomes a ``<string:hash16>`` converter,
  endpoint ``smartstock.<name>``); anything else is refused before
  a single route is added;
* every route needs a host-supplied handler callable keyed by the
  route's fixed handler name -- a missing/non-callable handler
  refuses the whole install, and a request payload can never pick
  or replace a handler;
* existing host routes are discovered from the router when the host
  does not pass them (``routes`` rows or ``url_map.iter_rules()``);
  undiscoverable/invalid existing state refuses instead of assuming
  an empty router, so preview routes never shadow host routes;
* install is all-or-nothing via ``register_routes`` rollback, and
  ``uninstall_host_routes`` removes exactly the named preview
  routes, reporting counts only;
* ``dispatch_host_request`` resolves one request through
  ``match_route`` (exact path, current asset hash only), refuses
  guests, calls only the matched fixed handler, and turns handler
  failures / non-dict results into generic errors with no detail.

Preview-only: installing or dispatching performs no business
writes; handlers stay behind the preview API guards.
"""

from __future__ import annotations

from typing import Any, Callable

from smartstock.route_registration_wiring import (
    match_route,
    register_routes,
    route_status,
    route_table,
)

_MAX_EXISTING_ROUTES = 10_000
_ENDPOINT_PREFIX = "smartstock."


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True}


def _handlers_ok(site_config: Any, handlers: Any) -> list[dict] | None:
    """Validated route rows when every handler is callable, else None."""
    table = route_table(site_config)
    if table.get("ok") is not True:
        return None
    if not isinstance(handlers, dict):
        return None
    for route in table["routes"]:
        if not callable(handlers.get(route["handler"])):
            return None
    return table["routes"]


def existing_routes_from_router(router: Any) -> list[dict] | None:
    """Discover host routes as ``{method, path}`` rows, else None.

    Supports ``router.routes`` (rows of dicts or objects with
    ``method``/``path`` or ``methods``/``rule``) and a Werkzeug
    ``router.url_map.iter_rules()``.  Anything unrecognised, oversized
    or malformed returns None so callers fail closed.
    """
    rows: Any = None
    url_map = getattr(router, "url_map", None)
    iter_rules = getattr(url_map, "iter_rules", None)
    if callable(iter_rules):
        try:
            rows = list(iter_rules())
        except Exception:
            return None
    elif hasattr(router, "routes"):
        rows = getattr(router, "routes")
        if callable(rows):
            try:
                rows = rows()
            except Exception:
                return None
    if not isinstance(rows, (list, tuple)) or len(rows) > _MAX_EXISTING_ROUTES:
        return None
    discovered: list[dict] = []
    for row in rows:
        if isinstance(row, dict):
            method, methods = row.get("method"), row.get("methods")
            path = row.get("path") or row.get("rule")
        else:
            method = getattr(row, "method", None)
            methods = getattr(row, "methods", None)
            path = getattr(row, "path", None) or getattr(row, "rule", None)
        if not isinstance(path, str) or not path.startswith("/"):
            return None
        if isinstance(method, str) and method:
            discovered.append({"method": method, "path": path})
        elif isinstance(methods, (list, tuple, set, frozenset)) and methods:
            for item in methods:
                if not isinstance(item, str) or not item:
                    return None
                discovered.append({"method": item, "path": path})
        else:
            return None
        if len(discovered) > _MAX_EXISTING_ROUTES:
            return None
    return discovered


def _werkzeug_rule(path: str) -> str:
    return path.replace("{hash16}", "<string:hash16>")


def _adapters(router: Any, handlers: dict) -> tuple[Callable, Callable] | None:
    """(add_route, remove_route) for a supported router, else None."""
    add_route = getattr(router, "add_route", None)
    if callable(add_route):
        remove_route = getattr(router, "remove_route", None)

        def add(route: dict) -> Any:
            return add_route({**route,
                              "handler_fn": handlers[route["handler"]]})

        def remove(route: dict) -> Any:
            if not callable(remove_route):
                return False
            return remove_route(dict(route))

        return add, remove
    add_url_rule = getattr(router, "add_url_rule", None)
    if callable(add_url_rule):
        remove_url_rule = getattr(router, "remove_url_rule", None)

        def add(rule_route: dict) -> Any:
            handler = handlers[rule_route["handler"]]

            def view(**kwargs: Any) -> Any:
                return handler({"name": rule_route["name"],
                                "handler": rule_route["handler"],
                                "path": rule_route["path"],
                                "kwargs": dict(kwargs),
                                "preview_only": True})

            result = add_url_rule(
                _werkzeug_rule(rule_route["path"]),
                endpoint=_ENDPOINT_PREFIX + rule_route["name"],
                view_func=view,
                methods=list(rule_route["methods"]),
            )
            # Werkzeug returns None on success; normalise to truthy.
            return True if result is None else result

        def remove(rule_route: dict) -> Any:
            if not callable(remove_url_rule):
                return False
            result = remove_url_rule(
                _ENDPOINT_PREFIX + rule_route["name"])
            return True if result is None else result

        return add, remove
    return None


def install_host_routes(
    site_config: Any,
    router: Any,
    handlers: Any,
    existing: Any = None,
) -> dict[str, Any]:
    """Install every preview route on the host router, or none."""
    routes = _handlers_ok(site_config, handlers)
    if routes is None:
        table = route_table(site_config)
        if table.get("ok") is not True:
            return table
        return _error("handler_not_configured")
    adapters = _adapters(router, handlers)
    if adapters is None:
        return _error("router_unsupported")
    if existing is None:
        existing = existing_routes_from_router(router)
        if existing is None:
            return _error("existing_routes_unavailable")
    add, remove = adapters
    result = register_routes(site_config, existing, add, remove)
    if result.get("ok") is True:
        result = {**result,
                  "endpoints": [_ENDPOINT_PREFIX + name
                                for name in result["registered"]]}
    return result


def uninstall_host_routes(
    site_config: Any, router: Any, names: Any
) -> dict[str, Any]:
    """Remove exactly the named preview routes; counts only."""
    table = route_table(site_config)
    if table.get("ok") is not True:
        return table
    if not isinstance(names, (list, tuple)) or not names:
        return _error("invalid_route_names", 400)
    by_name = {route["name"]: route for route in table["routes"]}
    if any(not isinstance(name, str) or name not in by_name
           for name in names) or len(set(names)) != len(names):
        return _error("invalid_route_names", 400)
    # Removal needs no handlers; dummy callables satisfy the adapter.
    adapters = _adapters(router, {route["handler"]: (lambda match: None)
                                  for route in table["routes"]})
    if adapters is None:
        return _error("router_unsupported")
    _add, remove = adapters
    removed, failed = 0, []
    for name in names:
        try:
            outcome = remove(dict(by_name[name]))
        except Exception:
            outcome = False
        if outcome is False or outcome is None:
            failed.append(name)
        else:
            removed += 1
    return {"ok": not failed, "preview_only": True,
            "removed": removed, "failed": failed}


def dispatch_host_request(
    site_config: Any,
    method: Any,
    path: Any,
    *,
    user: Any,
    handlers: Any,
) -> dict[str, Any]:
    """Dispatch one host request to its fixed preview handler only."""
    if not isinstance(user, str) or not user.strip() or user == "Guest":
        return _error("unauthenticated", 401)
    matched = match_route(site_config, method, path)
    if matched.get("ok") is not True:
        return matched
    if not isinstance(handlers, dict) or not callable(
            handlers.get(matched["handler"])):
        return _error("handler_not_configured")
    try:
        result = handlers[matched["handler"]](dict(matched))
    except Exception:
        return _error("handler_failed", 500)
    if not isinstance(result, dict):
        return _error("handler_failed", 500)
    return {**result, "preview_only": True, "route": matched["name"]}


def host_router_status(site_config: Any, router: Any) -> dict[str, Any]:
    """Counts-only status; never lists host paths or handlers."""
    status = route_status(site_config)
    existing = existing_routes_from_router(router)
    return {**status,
            "router_supported": _adapters(router, {}) is not None
            or callable(getattr(router, "add_route", None))
            or callable(getattr(router, "add_url_rule", None)),
            "existing_route_count": len(existing)
            if existing is not None else None}
