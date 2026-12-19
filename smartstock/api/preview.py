"""Frappe whitelisted-method binding for the SS preview endpoints.

Thin adapter over ``smartstock.http_wiring``: POST only, no guest
access, preview-only.  Capabilities come from site config
``smartstock_preview_capabilities`` (mapping of user -> capability
list); unconfigured users get none and are refused by the dispatch
layer.  Verified per-slice bindings come from ``smartstock.handler_registry``
(config read from site config per request, never from the payload);
the host app may override any of them via ``register_handler``.
Endpoints without a verified binding answer ``not_configured``
rather than guessing one.

Preview idempotency persistence is wired through here too: site
config ``smartstock_preview_persistence`` enables it and
``smartstock_preview_store`` picks the backend (cache/db/memory, see
``smartstock.host_store_wiring``).  Both are read from site config
per request, never from the payload.  The cache backend uses
``frappe.cache``; the db backend uses callables the host registers
via ``register_preview_db`` (no table is assumed or created here).
When persistence is enabled but no usable store is configured, the
dispatch layer refuses (503) instead of silently re-running a
handler.  When it is not configured at all, dispatch is exactly as
before, with a ``persistence: disabled`` marker.
"""

from __future__ import annotations

import time

import frappe

from smartstock import handler_registry, host_store_wiring, http_wiring, ui_wiring

_HANDLERS: dict = {}
_DB_CALLABLES: dict = {}


def register_handler(endpoint: str, handler) -> None:
    """Bind one preview endpoint to its wiring handler (host app only)."""
    _HANDLERS[endpoint] = handler


def register_preview_db(*, fetch, upsert, delete, scan) -> None:
    """Register host table callables for the db preview store."""
    _DB_CALLABLES.clear()
    _DB_CALLABLES.update(
        fetch=fetch, upsert=upsert, delete=delete, scan=scan)


def _session():
    user = getattr(frappe.session, "user", None)
    grants = frappe.conf.get("smartstock_preview_capabilities") or {}
    capabilities = grants.get(user) if isinstance(grants, dict) else None
    return user, capabilities if isinstance(capabilities, (list, tuple)) else []


def _persistence():
    """(config, store) from site config; store None if unusable."""
    config = frappe.conf.get("smartstock_preview_persistence")
    if config is None:
        return None, None
    store = host_store_wiring.build_store(
        frappe.conf.get("smartstock_preview_store"),
        cache=getattr(frappe, "cache", None),
        db=dict(_DB_CALLABLES) or None,
    )
    return config, store


@frappe.whitelist(methods=["POST"])
def dispatch_preview():
    request = frappe.request
    config, store = _persistence()
    status, envelope = http_wiring.handle_request(
        request.method,
        dict(request.headers),
        request.get_data(),
        session=_session,
        handlers={**handler_registry.build_handlers(
            config_provider=lambda: dict(frappe.conf)),
            **_HANDLERS},
        persistence_config=config if config is not None else {},
        persistence_store=store,
        now=time.time(),
    )
    frappe.response["http_status_code"] = status
    return envelope


@frappe.whitelist(methods=["GET"])
def preview_catalogue():
    status, envelope = http_wiring.catalogue(session=_session)
    frappe.response["http_status_code"] = status
    return envelope


@frappe.whitelist(methods=["GET"])
def preview_persistence_status():
    """Counts-only store health for authenticated users; no contents."""
    user, _capabilities = _session()
    if not isinstance(user, str) or not user.strip() or user == "Guest":
        frappe.response["http_status_code"] = 401
        return {"ok": False, "preview_only": True,
                "error": {"code": "unauthenticated",
                          "message": "An authenticated actor is required."}}
    config, store = _persistence()
    if config is None:
        frappe.response["http_status_code"] = 200
        return {"ok": True, "preview_only": True,
                "persistence": "disabled", "backend_ready": False}
    health = host_store_wiring.store_health(store, now=time.time())
    frappe.response["http_status_code"] = 200 if health.get("ok") else 503
    return {"preview_only": True, **health}


@frappe.whitelist(methods=["GET"])
def preview_console():
    """Preview-console view model; counts/labels only, no dispatch."""
    user, capabilities = _session()
    if not isinstance(user, str) or not user.strip() or user == "Guest":
        frappe.response["http_status_code"] = 401
        return {"ok": False, "preview_only": True,
                "error": {"code": "unauthenticated",
                          "message": "An authenticated actor is required."}}
    config, store = _persistence()
    if config is None:
        persistence = {"persistence": "disabled", "backend_ready": False}
    else:
        persistence = host_store_wiring.store_health(store, now=time.time())
    try:
        registry = handler_registry.registry_status()
    except Exception:
        registry = None
    locale = frappe.conf.get("smartstock_preview_locale")
    frappe.response["http_status_code"] = 200
    return ui_wiring.console_view(
        capabilities=capabilities, registry_status=registry,
        persistence=persistence, locale=locale)
