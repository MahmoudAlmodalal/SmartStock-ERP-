"""SS-05 wiring (#41): transfer_policy against request rows and site config.

Persistence/API layer following the ``receiving_wiring`` pattern (#40).
Authorized transfer approvers come from site config
(``smartstock_transfer_approvers``, a list or a dict keyed by company id or
``"*"``) and the transit warehouse from ``smartstock_transit_warehouse``;
both fail closed — with no configured approvers nobody can approve, and
with no configured transit warehouse dispatch is unavailable instead of
guessing a location. Warehouse, stock and transfer rows arrive as request
dicts and are parsed strictly (ints or digit strings only, bools/floats
never pass) before the pure policy module decides; policy refusals surface
as 409 conflicts with the stable policy reason, and an insufficient-stock
reservation returns the policy's alternative-warehouse suggestions instead
of over-reserving. Nothing here writes: ERPNext stock-entry posting and
persistence of transfers/allocations stay with the existing modules.
"""

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.transfer_policy import TransferError, TransferRegister

MAX_ROWS = 500


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.", {field: message})


def _int(value):
    """Strict int from an int or digit string; bools and floats never pass."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _text(value):
    if isinstance(value, str) and value.strip() and len(value.strip()) <= 140:
        return value.strip()
    return None


def _access(body, capability="dispatch_orders"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403, "This transfer action is not allowed.")
    return access


def parse_approvers(config, company_id):
    """Configured approver ids for the company; empty (fail closed) if unset."""
    value = config
    if isinstance(config, dict):
        value = config.get(company_id, config.get("*"))
    if not isinstance(value, (list, tuple)):
        return ()
    approvers = []
    for entry in value:
        approver = _text(entry)
        if approver and approver not in approvers:
            approvers.append(approver)
    return tuple(approvers)


def parse_transit_warehouse(config, company_id):
    """Configured transit warehouse id, or None (dispatch unavailable)."""
    value = config
    if isinstance(config, dict):
        value = config.get(company_id, config.get("*"))
    return _text(value)


def _rows(body, field, required=True):
    rows = body.get(field)
    if rows is None and not required:
        return []
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise _invalid(field, f"Send 1 to {MAX_ROWS} rows.")
    if any(not isinstance(row, dict) for row in rows):
        raise _invalid(field, "Rows must be objects.")
    return rows


def _serials(row, field="serials"):
    values = row.get(field) or []
    if not isinstance(values, list) or any(_text(v) is None for v in values):
        raise _invalid(field, "Serials must be a list of ids.")
    return tuple(v.strip() for v in values)


def build_register(body, company_id):
    """Fresh TransferRegister from warehouse/stock rows + site config."""
    register = TransferRegister(
        authorized_approvers=parse_approvers(
            frappe.conf.get("smartstock_transfer_approvers"), company_id),
        transit_warehouse=parse_transit_warehouse(
            frappe.conf.get("smartstock_transit_warehouse"), company_id),
    )
    try:
        for row in _rows(body, "warehouses"):
            warehouse_id = _text(row.get("warehouse_id"))
            row_company = _text(row.get("company_id")) or company_id
            if warehouse_id is None:
                raise _invalid("warehouses", "Each warehouse needs an id.")
            register.add_warehouse(
                warehouse_id, row_company,
                is_transit=row.get("is_transit") is True)
        for row in _rows(body, "stock", required=False):
            quantity = _int(row.get("quantity"))
            if quantity is None or quantity < 1:
                raise _invalid("stock", "Stock quantity must be a positive integer.")
            register.add_stock(
                _text(row.get("warehouse_id")) or "",
                _text(row.get("sku")) or "",
                _text(row.get("shelf")) or "",
                quantity, serials=_serials(row))
    except TransferError as error:
        raise AccessError("conflict", 409, "Transfer refused.",
                          {"reason": error.reason}) from error
    return register


def _outcome_dict(outcome):
    return {
        "operation_id": outcome.operation_id,
        "transfer_id": outcome.transfer_id,
        "status": outcome.status,
        "quantity": outcome.quantity,
        "reserved_qty": outcome.reserved_qty,
        "in_transit_qty": outcome.in_transit_qty,
        "received_qty": outcome.received_qty,
        "damaged_qty": outcome.damaged_qty,
        "missing_qty": outcome.missing_qty,
        "investigation_required": outcome.investigation_required,
        "chosen_source": outcome.chosen_source,
        "destination_warehouse": outcome.destination_warehouse,
        "replayed": outcome.replayed,
    }


def preview_reservation(body):
    """Request + approve + reserve one transfer against live rows.

    Returns the reservation outcome and picking list, or
    ``{"reserved": False, "reason": "insufficient_stock", "alternatives":
    [...]}`` with the policy's same-company suggestions (local first).
    """
    access = _access(body)
    company_id = access.company_id
    transfer = body.get("transfer")
    if not isinstance(transfer, dict):
        raise _invalid("transfer", "Send the transfer object.")
    quantity = _int(transfer.get("quantity"))
    if quantity is None or quantity < 1:
        raise _invalid("quantity", "Quantity must be a positive integer.")
    approver = _text(body.get("approver"))
    if approver is None:
        raise _invalid("approver", "An approver is required.")
    register = build_register(body, company_id)
    transfer_id = _text(transfer.get("transfer_id")) or ""
    try:
        register.request_transfer(
            transfer_id, company_id,
            _text(transfer.get("sku")) or "", quantity,
            source_warehouse=_text(transfer.get("source_warehouse")) or "",
            destination_warehouse=_text(transfer.get("destination_warehouse")) or "",
            requested_by=access.actor,
            local_warehouse=_text(transfer.get("local_warehouse")),
            serials=_serials(transfer))
        register.approve(f"approve:{transfer_id}", transfer_id, approver=approver)
        outcome = register.reserve(
            f"reserve:{transfer_id}", transfer_id, actor=access.actor)
    except TransferError as error:
        if error.reason == "insufficient_stock":
            return {
                "reserved": False,
                "reason": error.reason,
                "alternatives": [
                    {"warehouse_id": alt.warehouse_id,
                     "available_qty": alt.available_qty,
                     "covers_quantity": alt.covers_quantity,
                     "is_local": alt.is_local}
                    for alt in error.suggestions
                ],
            }
        raise AccessError("conflict", 409, "Transfer refused.",
                          {"reason": error.reason}) from error
    return {
        "reserved": True,
        "outcome": _outcome_dict(outcome),
        "picking_list": [
            {"warehouse_id": line.warehouse_id, "shelf": line.shelf,
             "sku": line.sku, "quantity": line.quantity,
             "serials": list(line.serials)}
            for line in register.picking_list(transfer_id)
        ],
    }
