"""Per-slice handler registration for the SS preview endpoints (#35).

Binds the dispatch catalogue in ``api_wiring`` to the already-merged
``*_wiring`` preview functions whose signatures accept JSON-shaped
rows.  Design rules, all fail-closed:

- site config comes only from the host-supplied ``config_provider``
  callable, never from the request payload, so a caller cannot inject
  grants, roles, or capability flags;
- each adapter accepts exactly its documented payload keys -- unknown
  or missing keys refuse before the wiring function runs;
- wiring modules are imported lazily through an injectable importer,
  so importing this registry never imports a slice (or Frappe);
- endpoints without a verified JSON-row binding stay unregistered and
  keep answering ``not_configured`` from the dispatch layer rather
  than guessing a binding (e.g. subscription entitlement needs a
  rebuilt ``Subscription`` object, not a raw row).

Adapters are preview-only: they call the same preview functions the
wiring slices merged, which perform no persistence or outbound calls.
"""

from __future__ import annotations

import importlib
from typing import Any, Callable, Mapping

try:  # package import inside the app; plain import in unit tests
    from smartstock import api_wiring
except ImportError:  # pragma: no cover - exercised by test harness path
    import api_wiring  # type: ignore[no-redef]


class HandlerRegistryError(ValueError):
    """Raised with a stable code when an adapter refuses a payload."""


# endpoint -> (wiring module, required payload keys, optional keys)
BINDINGS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "reporting.report_preview": (
        "reporting_wiring",
        ("user_id", "definition", "document_rows"),
        ("cutoff",),
    ),
    "portal.order_preview": (
        "portal_wiring",
        ("account_id", "row"),
        ("session_customer_id",),
    ),
    "localization.money_parse": (
        "localization_wiring",
        ("text", "locale"),
        (),
    ),
    "security.authorize_preview": (
        "security_wiring",
        ("operation", "method", "session_row", "membership_row",
         "claimed_row", "now", "site", "user"),
        ("external_grant_verified",),
    ),
    "migration.rehearsal_preview": (
        "migration_wiring",
        ("operator", "site", "export", "outbound_disabled"),
        ("require_opening_stock",),
    ),
    "commercial.channel_sync_preview": (
        "commercial_wiring",
        ("channel", "stock_rows"),
        (),
    ),
}


def _checked(payload: Any, required: tuple[str, ...],
             optional: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HandlerRegistryError("invalid_payload")
    keys = set(payload)
    if not set(required) <= keys:
        raise HandlerRegistryError("missing_payload_keys")
    if not keys <= set(required) | set(optional):
        raise HandlerRegistryError("unknown_payload_keys")
    return dict(payload)


def _config(provider: Callable[[], Any] | None) -> dict[str, Any]:
    if provider is None:
        return {}
    config = provider()
    return dict(config) if isinstance(config, Mapping) else {}


def _result(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HandlerRegistryError("invalid_result")
    return dict(value)


def build_handlers(
    config_provider: Callable[[], Any] | None = None,
    importer: Callable[[str], Any] | None = None,
) -> dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]]:
    """Return {endpoint: handler} for every verified binding.

    ``config_provider`` is called per request so config changes apply
    without a restart; ``importer`` defaults to importing
    ``smartstock.<module>``.
    """
    load = importer or (lambda name: importlib.import_module(f"smartstock.{name}"))

    def make(endpoint: str):
        module_name, required, optional = BINDINGS[endpoint]

        def handler(payload: Mapping[str, Any]) -> dict[str, Any]:
            data = _checked(payload, required, optional)
            config = _config(config_provider)
            module = load(module_name)
            if endpoint == "reporting.report_preview":
                viewer = module.viewer_from_config(config, data["user_id"])
                definition = module.parse_definition_row(data["definition"])
                return _result(module.run_report_preview(
                    viewer, definition, data["document_rows"],
                    cutoff=data.get("cutoff")))
            if endpoint == "portal.order_preview":
                account = module.account_from_config(config, data["account_id"])
                return _result(module.order_preview(
                    account, data["row"],
                    session_customer_id=data.get("session_customer_id")))
            if endpoint == "localization.money_parse":
                return {"cents": module.parse_money_cents(
                    data["text"], data["locale"])}
            if endpoint == "security.authorize_preview":
                return _result(module.authorize_request(
                    config,
                    operation=data["operation"], method=data["method"],
                    session_row=data["session_row"],
                    membership_row=data["membership_row"],
                    claimed_row=data["claimed_row"], now=data["now"],
                    site=data["site"], user=data["user"],
                    external_grant_verified=data.get(
                        "external_grant_verified", False)))
            if endpoint == "migration.rehearsal_preview":
                return _result(module.rehearsal_preview(
                    config, data["operator"], data["site"], data["export"],
                    outbound_disabled=data["outbound_disabled"],
                    require_opening_stock=data.get(
                        "require_opening_stock", False)))
            if endpoint == "commercial.channel_sync_preview":
                return _result(module.channel_sync_preview(
                    config, data["channel"], data["stock_rows"]))
            raise HandlerRegistryError("unbound_endpoint")  # pragma: no cover

        return handler

    return {endpoint: make(endpoint) for endpoint in BINDINGS}


def registry_status() -> dict[str, Any]:
    """Which catalogue endpoints are bound vs still not_configured."""
    bound, unbound = [], []
    for endpoint in api_wiring.ENDPOINTS:
        entry = {"name": endpoint.name, "issue": endpoint.issue,
                 "module": endpoint.module}
        (bound if endpoint.name in BINDINGS else unbound).append(entry)
    return {"bound": bound, "unbound": unbound,
            "bound_count": len(bound), "unbound_count": len(unbound),
            "preview_only": True}
