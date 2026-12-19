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
"""

from __future__ import annotations

import frappe

from smartstock import handler_registry, http_wiring

_HANDLERS: dict = {}


def register_handler(endpoint: str, handler) -> None:
    """Bind one preview endpoint to its wiring handler (host app only)."""
    _HANDLERS[endpoint] = handler


def _session():
    user = getattr(frappe.session, "user", None)
    grants = frappe.conf.get("smartstock_preview_capabilities") or {}
    capabilities = grants.get(user) if isinstance(grants, dict) else None
    return user, capabilities if isinstance(capabilities, (list, tuple)) else []


@frappe.whitelist(methods=["POST"])
def dispatch_preview():
    request = frappe.request
    status, envelope = http_wiring.handle_request(
        request.method,
        dict(request.headers),
        request.get_data(),
        session=_session,
        handlers={**handler_registry.build_handlers(
            config_provider=lambda: dict(frappe.conf)),
            **_HANDLERS},
    )
    frappe.response["http_status_code"] = status
    return envelope


@frappe.whitelist(methods=["GET"])
def preview_catalogue():
    status, envelope = http_wiring.catalogue(session=_session)
    frappe.response["http_status_code"] = status
    return envelope
