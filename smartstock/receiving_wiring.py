"""SS-04 wiring (#40): receiving_policy against request rows and site config.

Persistence/API layer following the ``purchasing_wiring`` pattern (#39).
Receipt and put-away rows arrive as request dicts and are parsed strictly
(ints or digit strings only, bools/floats never pass) before the pure
policy module decides; policy refusals surface as 409 conflicts with the
stable policy reason. The put-away destination zones allowed for a company
come from site config (``smartstock_putaway_zones``, keyed by company id or
``"*"``); an unconfigured company fails closed to ``saleable`` only, so
quarantine put-away needs an explicit config opt-in. Nothing here writes:
the register is rebuilt per request from the supplied receipt rows, and
ERPNext posting/persistence of receipts and stock movements stay with the
existing modules. Recording a receipt or confirming put-away here never
creates a purchase receipt or supplier invoice (policy guarantees).
"""

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.receiving_policy import (
    ZONES,
    ReceivingError,
    ReceivingRegister,
    zone_can_sell,
)

MAX_ROWS = 500
DEFAULT_PUTAWAY_ZONES = ("saleable",)


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.", {field: message})


def _int(value):
    """Strict int from an int or digit string; bools and floats never pass."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _access(body, capability="receive_stock"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403, "This receiving action is not allowed.")
    return access


def parse_putaway_zones(config, company_id):
    """Configured put-away destination zones, fail closed to saleable only."""
    value = config
    if isinstance(config, dict):
        value = config.get(company_id, config.get("*"))
    if not isinstance(value, (list, tuple)):
        return DEFAULT_PUTAWAY_ZONES
    zones = tuple(z for z in value if z in ZONES and z != "incoming_hold")
    return zones or DEFAULT_PUTAWAY_ZONES


def _rows(body, field):
    rows = body.get(field)
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise _invalid(field, f"Send 1 to {MAX_ROWS} rows.")
    if any(not isinstance(row, dict) for row in rows):
        raise _invalid(field, "Rows must be objects.")
    return rows


def _policy(call):
    try:
        return call()
    except ReceivingError as error:
        raise AccessError("receiving_conflict", 409, str(error)) from error


def _qty(row, field, default=None):
    value = _int(row.get(field, default))
    if value is None or value < 0:
        raise _invalid(field, "Use a non-negative whole number.")
    return value


def _register(body):
    """Rebuild the register from supplied receipt rows (no persistence)."""
    register = ReceivingRegister()
    for row in _rows(body, "receipts"):
        serials = row.get("serials") or ()
        if not isinstance(serials, (list, tuple)) or any(
            not isinstance(s, str) for s in serials
        ):
            raise _invalid("serials", "Expected a list of text serials.")
        _policy(
            lambda row=row, serials=serials: register.record_receipt(
                row.get("receipt_id"),
                row.get("line_id"),
                row.get("sku"),
                expected_qty=_qty(row, "expected_qty"),
                actual_qty=_qty(row, "actual_qty"),
                damaged_qty=_qty(row, "damaged_qty", 0),
                unexpected_qty=_qty(row, "unexpected_qty", 0),
                serials=tuple(serials),
                unreadable_serials=_qty(row, "unreadable_serials", 0),
                serial_tracked=bool(row.get("serial_tracked")),
                direct_to_shelf=row.get("direct_to_shelf") or None,
            )
        )
        if row.get("on_hold"):
            _policy(lambda row=row: register.set_hold(row["receipt_id"], row["line_id"], True))
    return register


def _state_dict(state):
    return {
        "receipt_id": state.receipt_id,
        "line_id": state.line_id,
        "sku": state.sku,
        "expected_qty": state.expected_qty,
        "actual_qty": state.actual_qty,
        "held_qty": state.held_qty,
        "available_qty": state.available_qty,
        "quarantine_qty": state.quarantine_qty,
        "unexpected_qty": state.unexpected_qty,
        "shortage_qty": state.shortage_qty,
        "unreadable_serials": state.unreadable_serials,
        "placements": dict(state.placements),
        "on_hold": state.on_hold,
        "remaining_putaway_qty": state.remaining_putaway_qty,
    }


def check_receipt(body):
    """Record receipt rows and report held/quarantine/shortage per line."""
    _access(body)
    register = _register(body)
    lines = [
        _state_dict(_policy(lambda r=row: register.state(r["receipt_id"], r["line_id"])))
        for row in body["receipts"]
    ]
    return {
        "lines": lines,
        "supervisor_review": [
            _state_dict(state) for state in register.supervisor_review_queue()
        ],
        "creates_purchase_receipt": False,
        "creates_supplier_invoice": False,
    }


def _allocations(body):
    rows = _rows(body, "allocations")
    allocations = []
    for row in rows:
        shelf = row.get("shelf")
        if not isinstance(shelf, str) or not shelf.strip():
            raise _invalid("shelf", "Expected shelf text.")
        allocations.append((shelf, _qty(row, "quantity")))
    return tuple(allocations)


def _destination(body, access):
    zone = body.get("destination_zone") or "saleable"
    allowed = parse_putaway_zones(
        frappe.conf.get("smartstock_putaway_zones"), access.company_id
    )
    if zone not in allowed:
        raise AccessError(
            "receiving_conflict", 409, "destination_zone_not_configured"
        )
    return zone


def preview_putaway(body):
    """Preview a put-away without moving stock (held before/after)."""
    access = _access(body)
    register = _register(body)
    preview = _policy(
        lambda: register.preview_putaway(
            body.get("receipt_id"),
            body.get("line_id"),
            _allocations(body),
            destination_zone=_destination(body, access),
        )
    )
    return {
        "receipt_id": preview.receipt_id,
        "line_id": preview.line_id,
        "quantity": preview.quantity,
        "allocations": [list(pair) for pair in preview.allocations],
        "held_before": preview.held_before,
        "held_after": preview.held_after,
        "destination_zone": preview.destination_zone,
        "destination_can_sell": zone_can_sell(preview.destination_zone),
    }


def confirm_putaway(body):
    """Confirm a put-away; replaying the same operation_id is idempotent."""
    access = _access(body)
    register = _register(body)
    operation_id = body.get("operation_id")
    if not isinstance(operation_id, str) or not operation_id.strip():
        raise _invalid("operation_id", "Expected operation text.")
    outcome = _policy(
        lambda: register.confirm_putaway(
            operation_id,
            body.get("receipt_id"),
            body.get("line_id"),
            _allocations(body),
            actor=access.actor,
            destination_zone=_destination(body, access),
        )
    )
    return {
        "operation_id": outcome.operation_id,
        "receipt_id": outcome.receipt_id,
        "line_id": outcome.line_id,
        "quantity": outcome.quantity,
        "allocations": [list(pair) for pair in outcome.allocations],
        "held_qty": outcome.held_qty,
        "available_qty": outcome.available_qty,
        "quarantine_qty": outcome.quarantine_qty,
        "replayed": outcome.replayed,
        "creates_purchase_receipt": outcome.creates_purchase_receipt,
        "creates_supplier_invoice": outcome.creates_supplier_invoice,
    }
