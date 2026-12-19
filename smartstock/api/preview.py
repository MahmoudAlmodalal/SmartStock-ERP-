"""Frappe whitelisted-method binding for the SS preview endpoints.

Thin adapter over ``smartstock.http_wiring``: POST only, no guest
access, preview-only.  Capabilities come from site config
``smartstock_preview_capabilities`` (mapping of user -> capability
list); unconfigured users get none and are refused by the dispatch
layer.  Handlers are registered by the host app at startup via
``register_handler``; until then every endpoint answers
``not_configured`` rather than guessing a binding.
"""

from __future__ import annotations

import frappe

from smartstock import http_wiring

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
        handlers=dict(_HANDLERS),
    )
    frappe.response["http_status_code"] = status
    return envelope


@frappe.whitelist(methods=["GET"])
def preview_catalogue():
    status, envelope = http_wiring.catalogue(session=_session)
    frappe.response["http_status_code"] = status
    return envelope
