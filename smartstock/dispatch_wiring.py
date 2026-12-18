"""SS-08 wiring (#44): dispatch_policy against request rows and site config.

Persistence/API layer following the ``sales_wiring`` pattern (#43).
Allowed carriers come from site config (``smartstock_dispatch_carriers``,
a list or a dict keyed by company id or ``"*"``) and fail closed — with
no configured carriers no label can be purchased and no shipment can be
handed off. Allocation, order, line, parcel and label rows arrive as
request dicts and are parsed strictly (ints or digit strings only,
bools/floats never pass) before the pure policy module decides; policy
refusals surface as 409 conflicts with the stable policy reason.
Nothing here writes: carrier API calls, Delivery Note posting and
persistence of picks/parcels/labels stay with the existing modules —
label purchase here is the idempotent ledger decision only.
"""

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.dispatch_policy import (
    DispatchError, DispatchLine, DispatchState, LabelLedger, PickTask,
    Shipment, cancel_remainder, check_dispatch_eligibility,
    confirm_physical_return, dispatch, handoff_to_carrier, pick_instructions,
    reassign_pick, report_missing, reserve, split_into_parcels, stage,
    verify_pick,
)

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
        raise AccessError("permission_denied", 403,
                          "This dispatch action is not allowed.")
    return access


def parse_carriers(config, company_id):
    """Configured carrier ids for the company; empty (fail closed) if unset."""
    value = config.get(company_id, config.get("*")) \
        if isinstance(config, dict) else config
    if not isinstance(value, (list, tuple)):
        return ()
    carriers = []
    for entry in value:
        carrier = _text(entry)
        if carrier and carrier not in carriers:
            carriers.append(carrier)
    return tuple(carriers)


def _rows(body, field, required=True):
    rows = body.get(field)
    if rows is None and not required:
        return []
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise _invalid(field, f"Send 1 to {MAX_ROWS} rows.")
    if any(not isinstance(row, dict) for row in rows):
        raise _invalid(field, "Rows must be objects.")
    return rows


def _quantity(row, field, minimum=0, default=None):
    if row.get(field) is None and default is not None:
        return default
    value = _int(row.get(field))
    if value is None or value < minimum:
        raise _invalid(field, "Quantity must be a non-negative integer.")
    return value


def _conflict(error):
    return AccessError("conflict", 409, "Dispatch refused.",
                       {"reason": str(error)})


def _task_dict(task):
    return {
        "task_id": task.task_id,
        "order_id": task.order_id,
        "sku": task.instruction.sku,
        "quantity": task.instruction.quantity,
        "location": task.instruction.location,
        "assignee": task.assignee,
        "status": task.status,
        "picked_quantity": task.picked_quantity,
        "missing_quantity": task.missing_quantity,
        "remaining": task.remaining,
    }


def preview_pick(body):
    """Pick tasks from allocation rows, with optional scan/missing/reassign.

    ``scan`` verifies a barcode (and serials) against the first task,
    ``missing`` reports units not found at the location, and
    ``reassign_to`` moves unfinished picking; each applies to the task
    named by ``task_id`` (default: the first task).
    """
    access = _access(body)
    order_id = _text(body.get("order_id")) or ""
    assignee = _text(body.get("assignee")) or access.actor
    allocations = []
    for row in _rows(body, "allocations"):
        serials = row.get("expected_serials") or []
        if not isinstance(serials, list) \
                or any(_text(s) is None for s in serials):
            raise _invalid("expected_serials", "Serials must be a list of ids.")
        allocations.append({
            "sku": _text(row.get("sku")) or "",
            "quantity": _quantity(row, "quantity", minimum=1),
            "location": _text(row.get("location")) or "",
            "expected_barcode": _text(row.get("expected_barcode")) or "",
            "expected_serials": tuple(s.strip() for s in serials),
        })
    try:
        instructions = pick_instructions(allocations)
        tasks = [PickTask(f"PICK-{index}", order_id, instruction, assignee)
                 for index, instruction in enumerate(instructions, start=1)]
        wanted = _text(body.get("task_id"))
        index = next((i for i, t in enumerate(tasks)
                      if wanted is None or t.task_id == wanted), None)
        if index is None:
            raise _invalid("task_id", "Unknown pick task.")
        report = None
        scan = body.get("scan")
        if isinstance(scan, dict):
            serials = scan.get("scanned_serials") or []
            if not isinstance(serials, list) \
                    or any(_text(s) is None for s in serials):
                raise _invalid("scanned_serials",
                               "Serials must be a list of ids.")
            tasks[index] = verify_pick(
                tasks[index],
                scanned_barcode=_text(scan.get("scanned_barcode")) or "",
                quantity=_quantity(scan, "quantity", minimum=1),
                scanned_serials=tuple(s.strip() for s in serials))
        missing = body.get("missing")
        if isinstance(missing, dict):
            outcome = report_missing(
                tasks[index],
                found_quantity=_quantity(missing, "found_quantity"))
            tasks[index] = outcome.task
            report = {
                "missing_quantity": outcome.missing_quantity,
                "backorder_quantity": outcome.backorder_quantity,
                "stageable_quantity": outcome.stageable_quantity,
            }
        reassign_to = _text(body.get("reassign_to"))
        if reassign_to:
            tasks[index] = reassign_pick(tasks[index], new_assignee=reassign_to)
    except DispatchError as error:
        raise _conflict(error) from error
    return {"tasks": [_task_dict(task) for task in tasks],
            "missing_report": report}


def _state_dict(state):
    return {
        "ordered": state.ordered,
        "reserved": state.reserved,
        "staged": state.staged,
        "dispatched": state.dispatched,
        "cancelled": state.cancelled,
        "backordered": state.backordered,
        "open_quantity": state.open_quantity,
    }


def preview_dispatch(body):
    """Reserve/stage/dispatch preview with parcels, labels and handoff.

    The order row carries the current buckets; optional
    ``reserve_quantity`` (needs ``available``), ``stage_quantity`` and
    ``dispatch_quantity`` (needs ``approved_quantity``) advance them in
    order. Lines are checked for bundle/build completeness before any
    dispatch. ``parcel_quantities`` splits the dispatched quantity,
    ``labels`` buys idempotent labels for configured carriers only, and
    ``handoff`` creates the single Delivery Note decision.
    ``cancel_remainder`` cancels everything not dispatched, keeping the
    physical-return control for staged units.
    """
    access = _access(body)
    carriers = parse_carriers(
        frappe.conf.get("smartstock_dispatch_carriers"), access.company_id)
    order = body.get("order")
    if not isinstance(order, dict):
        raise _invalid("order", "Send the order object.")
    try:
        state = DispatchState(
            ordered=_quantity(order, "ordered", minimum=1),
            reserved=_quantity(order, "reserved", default=0),
            staged=_quantity(order, "staged", default=0),
            dispatched=_quantity(order, "dispatched", default=0),
            cancelled=_quantity(order, "cancelled", default=0))
        lines = [DispatchLine(
            sku=_text(row.get("sku")) or "",
            quantity=_quantity(row, "quantity", minimum=1),
            kind=_text(row.get("kind")) or "ordinary",
            components_required=_quantity(
                row, "components_required", default=0),
            components_picked=_quantity(row, "components_picked", default=0))
            for row in _rows(body, "lines", required=False)]
        eligibility = check_dispatch_eligibility(lines) if lines else None
        if order.get("reserve_quantity") is not None:
            state = reserve(
                state, _quantity(order, "reserve_quantity", minimum=1),
                available=_quantity(order, "available"))
        if order.get("stage_quantity") is not None:
            state = stage(state, _quantity(order, "stage_quantity", minimum=1))
        dispatch_quantity = _quantity(order, "dispatch_quantity", default=0)
        if dispatch_quantity:
            if eligibility is not None and not eligibility.eligible:
                raise DispatchError(eligibility.reason)
            state = dispatch(
                state, dispatch_quantity,
                approved_quantity=_quantity(order, "approved_quantity"))
        parcels, labels, note = (), [], None
        parcel_quantities = body.get("parcel_quantities")
        if parcel_quantities is not None:
            if not isinstance(parcel_quantities, list) \
                    or any(_int(q) is None for q in parcel_quantities):
                raise _invalid("parcel_quantities",
                               "Parcel quantities must be integers.")
            shipment_id = _text(body.get("shipment_id")) or ""
            parcels = split_into_parcels(
                shipment_id=shipment_id,
                dispatch_quantity=dispatch_quantity,
                parcel_quantities=tuple(_int(q) for q in parcel_quantities))
            ledger = LabelLedger()
            for row in _rows(body, "labels", required=False):
                carrier = _text(row.get("carrier")) or ""
                if carrier not in carriers:
                    raise DispatchError("carrier_not_configured")
                label = ledger.purchase(
                    idempotency_key=_text(row.get("idempotency_key")) or "",
                    parcel_id=_text(row.get("parcel_id")) or "",
                    carrier=carrier,
                    charge_cents=_quantity(row, "charge_cents"),
                    outcome=_text(row.get("outcome")) or "purchased",
                    tracking_number=_text(row.get("tracking_number")))
                labels.append(label)
            if body.get("handoff"):
                shipment, note = handoff_to_carrier(
                    Shipment(shipment_id, parcels, tuple(labels)))
                parcels = shipment.parcels
        cancellation = None
        if body.get("cancel_remainder"):
            outcome = cancel_remainder(state)
            state = outcome.state
            if body.get("physical_return_scanned") is not None:
                outcome = confirm_physical_return(
                    outcome, scanned_quantity=_quantity(
                        body, "physical_return_scanned"))
            cancellation = {
                "cancelled_quantity": outcome.cancelled_quantity,
                "released_reserved": outcome.released_reserved,
                "backordered_cancelled": outcome.backordered_cancelled,
                "physical_return_quantity": outcome.physical_return_quantity,
                "restock_allowed": outcome.restock_allowed,
            }
    except DispatchError as error:
        raise _conflict(error) from error
    return {
        "state": _state_dict(state),
        "eligibility": None if eligibility is None else {
            "eligible": eligibility.eligible,
            "ineligible_skus": list(eligibility.ineligible_skus),
            "reason": eligibility.reason,
        },
        "parcels": [{"parcel_id": p.parcel_id, "quantity": p.quantity,
                     "status": p.status,
                     "tracking_number": p.tracking_number} for p in parcels],
        "labels": [{"label_id": label.label_id, "parcel_id": label.parcel_id,
                    "carrier": label.carrier, "status": label.status,
                    "charge_cents": label.charge_cents,
                    "tracking_number": label.tracking_number}
                   for label in labels],
        "delivery_note": None if note is None else {
            "delivery_note_id": note.delivery_note_id,
            "parcel_ids": list(note.parcel_ids),
            "total_quantity": note.total_quantity,
        },
        "cancellation": cancellation,
    }
