"""API endpoint wiring for the SS-00..SS-21 preview slices.

A fail-closed dispatch layer that the HTTP layer (Frappe whitelisted
methods / api/v1) plugs the already-merged ``*_wiring`` preview
functions into.  It performs no persistence and no outbound calls:
every endpoint is a preview, handlers are injected by the caller, and
anything unconfigured, unauthenticated, or malformed is refused
before a handler runs.

Rules enforced here, uniformly for every slice:
- unknown endpoint, wrong method, missing actor, or missing
  capability -> refused, handler never called;
- payload must be a JSON-shaped dict within size/depth bounds;
- preview endpoints that model a state change require a non-empty
  idempotency key, echoed back so retries can be recognised;
- handler results must be dicts; handler exceptions are reported as
  a generic failure without leaking internals;
- secret-looking payload values are never echoed in envelopes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

MAX_PAYLOAD_KEYS = 64
MAX_DEPTH = 6
MAX_STRING = 4096

_SECRET_HINTS = ("secret", "password", "token", "api_key", "apikey", "credential")


@dataclass(frozen=True)
class Endpoint:
    name: str
    issue: int
    module: str
    capability: str
    requires_idempotency: bool = True


# One preview endpoint per merged wiring slice (#37-#57).  Capabilities
# match the names the wiring modules already check where they define
# one; the rest stay behind manage_orders until dedicated capabilities
# land, which is the same interim the wiring slices document.
ENDPOINTS: tuple[Endpoint, ...] = (
    Endpoint("approval.check", 37, "approval_wiring", "manage_orders"),
    Endpoint("catalog.price_preview", 38, "catalog_wiring", "manage_orders"),
    Endpoint("purchasing.invoice_match", 39, "purchasing_wiring", "manage_orders"),
    Endpoint("receiving.putaway_preview", 40, "receiving_wiring", "receive_stock"),
    Endpoint("transfer.request_preview", 41, "transfer_wiring", "dispatch_orders"),
    Endpoint("count.submit_preview", 42, "count_wiring", "manage_stock_counts"),
    Endpoint("sales.intake_preview", 43, "sales_wiring", "manage_orders"),
    Endpoint("dispatch.plan_preview", 44, "dispatch_wiring", "dispatch_orders"),
    Endpoint("assembly.quote_preview", 45, "assembly_wiring", "configure_pc"),
    Endpoint("repair.estimate_preview", 46, "repair_wiring", "manage_orders"),
    Endpoint("returns.eligibility_preview", 47, "returns_wiring", "manage_orders"),
    Endpoint("finance.allocation_preview", 48, "finance_wiring", "manage_orders"),
    Endpoint("pos.checkout_preview", 49, "pos_wiring", "manage_orders"),
    Endpoint("fiscal.receipt_preview", 50, "fiscal_wiring", "manage_orders"),
    Endpoint("reporting.report_preview", 51, "reporting_wiring", "manage_orders", False),
    Endpoint("portal.order_preview", 52, "portal_wiring", "manage_orders", False),
    Endpoint("localization.money_parse", 53, "localization_wiring", "manage_orders", False),
    Endpoint("security.authorize_preview", 54, "security_wiring", "manage_orders"),
    Endpoint("subscription.entitlement_preview", 55, "subscription_wiring", "manage_orders"),
    Endpoint("migration.rehearsal_preview", 56, "migration_wiring", "manage_orders"),
    Endpoint("commercial.channel_sync_preview", 57, "commercial_wiring", "manage_orders"),
)

_BY_NAME = {e.name: e for e in ENDPOINTS}

Handler = Callable[[Mapping[str, Any]], Mapping[str, Any]]


def _envelope(ok: bool, endpoint: str | None, **extra: Any) -> dict[str, Any]:
    return {"ok": ok, "endpoint": endpoint, "preview_only": True, **extra}


def _refuse(endpoint: str | None, code: str, message: str) -> dict[str, Any]:
    return _envelope(False, endpoint, error={"code": code, "message": message})


def _check_shape(value: Any, depth: int) -> str | None:
    if depth > MAX_DEPTH:
        return "payload_too_deep"
    if isinstance(value, dict):
        if len(value) > MAX_PAYLOAD_KEYS:
            return "payload_too_large"
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                return "invalid_payload_key"
            bad = _check_shape(item, depth + 1)
            if bad:
                return bad
        return None
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_PAYLOAD_KEYS * 4:
            return "payload_too_large"
        for item in value:
            bad = _check_shape(item, depth + 1)
            if bad:
                return bad
        return None
    if isinstance(value, str):
        return "string_too_long" if len(value) > MAX_STRING else None
    if value is None or isinstance(value, (bool, int, float)):
        return None
    return "unsupported_payload_type"


def redact(value: Any) -> Any:
    """Copy of *value* with secret-looking entries masked."""
    if isinstance(value, dict):
        return {
            key: ("***" if any(h in key.lower() for h in _SECRET_HINTS) else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def list_endpoints(capabilities: Any = None) -> list[dict[str, Any]]:
    """Endpoint catalogue; with capabilities, only callable ones."""
    caps = set(capabilities) if isinstance(capabilities, (list, tuple, set)) else None
    return [
        {
            "name": e.name,
            "issue": e.issue,
            "module": e.module,
            "capability": e.capability,
            "requires_idempotency": e.requires_idempotency,
        }
        for e in ENDPOINTS
        if caps is None or e.capability in caps
    ]


def dispatch(
    endpoint_name: Any,
    *,
    method: Any = "POST",
    actor: Any = None,
    capabilities: Any = None,
    payload: Any = None,
    idempotency_key: Any = None,
    handlers: Mapping[str, Handler] | None = None,
) -> dict[str, Any]:
    """Validate and run one preview endpoint; never raises."""
    if not isinstance(endpoint_name, str) or endpoint_name not in _BY_NAME:
        return _refuse(None, "unknown_endpoint", "Unknown endpoint.")
    endpoint = _BY_NAME[endpoint_name]
    if method != "POST":
        return _refuse(endpoint.name, "method_not_allowed", "Preview endpoints require POST.")
    if not isinstance(actor, str) or not actor.strip():
        return _refuse(endpoint.name, "unauthenticated", "An authenticated actor is required.")
    caps = capabilities if isinstance(capabilities, (list, tuple, set)) else ()
    if endpoint.capability not in caps:
        return _refuse(
            endpoint.name, "forbidden", f"Missing capability: {endpoint.capability}."
        )
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return _refuse(endpoint.name, "invalid_payload", "Payload must be an object.")
    bad = _check_shape(payload, 0)
    if bad:
        return _refuse(endpoint.name, bad, "Payload failed shape validation.")
    if endpoint.requires_idempotency and (
        not isinstance(idempotency_key, str) or not idempotency_key.strip()
    ):
        return _refuse(
            endpoint.name, "idempotency_key_required", "An idempotency key is required."
        )
    handler = (handlers or {}).get(endpoint.name)
    if handler is None or not callable(handler):
        return _refuse(
            endpoint.name, "not_configured", "Endpoint handler is not configured."
        )
    try:
        result = handler(dict(payload))
    except Exception:
        return _refuse(endpoint.name, "handler_failed", "Preview failed.")
    if not isinstance(result, Mapping):
        return _refuse(endpoint.name, "invalid_result", "Preview returned no result object.")
    return _envelope(
        True,
        endpoint.name,
        issue=endpoint.issue,
        actor=actor,
        idempotency_key=idempotency_key if endpoint.requires_idempotency else None,
        result=redact(dict(result)),
    )
