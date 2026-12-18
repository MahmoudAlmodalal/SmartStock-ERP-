"""SS-06 wiring (#42): count_policy against request rows and site config.

Persistence/API layer following the ``transfer_wiring`` pattern (#41).
Authorized count reviewers come from site config
(``smartstock_count_reviewers``, a list or a dict keyed by company id or
``"*"``) and the financial-variance threshold from
``smartstock_count_financial_threshold_cents`` (an int or the same dict
shape); both fail closed — with no configured reviewers nobody can
approve a correction, and with no configured threshold any variance
needs a finance/senior reviewer instead of passing ungated. Stock scope
rows arrive as request dicts and are parsed strictly (ints or digit
strings only, bools/floats never pass) before the pure policy module
decides; policy refusals surface as 409 conflicts with the stable policy
reason. The counter-facing view stays blind: it never carries expected,
on-hand, reserved or variance figures. Nothing here writes: ERPNext
stock-reconciliation posting and persistence of counts/evidence stay
with the existing modules.
"""

from datetime import datetime

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.count_policy import CountError, CountRegister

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


def _access(body, capability="manage_stock_counts"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403, "This count action is not allowed.")
    return access


def _company_value(config, company_id):
    if isinstance(config, dict):
        return config.get(company_id, config.get("*"))
    return config


def parse_reviewers(config, company_id):
    """Configured reviewer ids for the company; empty (fail closed) if unset."""
    value = _company_value(config, company_id)
    if not isinstance(value, (list, tuple)):
        return ()
    reviewers = []
    for entry in value:
        reviewer = _text(entry)
        if reviewer and reviewer not in reviewers:
            reviewers.append(reviewer)
    return tuple(reviewers)


def parse_threshold_cents(config, company_id):
    """Configured variance threshold; 0 (finance gate on any variance) if unset."""
    value = _int(_company_value(config, company_id))
    return value if value is not None and value >= 0 else 0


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


def _quantity(row, field, minimum=0):
    value = _int(row.get(field))
    if value is None or value < minimum:
        raise _invalid(field, "Quantity must be a non-negative integer.")
    return value


def build_register(body, company_id):
    """Fresh CountRegister from stock scope rows + site config."""
    register = CountRegister(
        authorized_reviewers=parse_reviewers(
            frappe.conf.get("smartstock_count_reviewers"), company_id),
        financial_threshold_cents=parse_threshold_cents(
            frappe.conf.get("smartstock_count_financial_threshold_cents"),
            company_id),
    )
    try:
        for row in _rows(body, "scopes"):
            shelf_quantities = None
            if isinstance(row.get("shelf_quantities"), dict):
                shelf_quantities = {
                    _text(shelf) or "": _quantity({"q": qty}, "q")
                    for shelf, qty in row["shelf_quantities"].items()
                }
            shelf_serials = None
            if isinstance(row.get("shelf_serials"), dict):
                shelf_serials = {
                    _text(shelf) or "": _serials({"s": serials}, "s")
                    for shelf, serials in row["shelf_serials"].items()
                }
            reservations = tuple(
                (_text(item.get("reservation_id")) or "",
                 _quantity(item, "quantity", minimum=1))
                for item in _rows(row, "reservations", required=False)
            ) if isinstance(row.get("reservations"), list) else ()
            register.register_scope(
                company_id,
                _text(row.get("warehouse_id")) or "",
                _text(row.get("sku")) or "",
                on_hand=_quantity(row, "on_hand"),
                shelf_quantities=shelf_quantities,
                shelf_serials=shelf_serials,
                unit_value_cents=_quantity(row, "unit_value_cents")
                if row.get("unit_value_cents") is not None else 0,
                reservations=reservations,
            )
    except CountError as error:
        raise AccessError("conflict", 409, "Count refused.",
                          {"reason": str(error)}) from error
    return register


def _outcome_dict(outcome):
    return {
        "operation_id": outcome.operation_id,
        "count_id": outcome.count_id,
        "status": outcome.status,
        "physical_qty": outcome.physical_qty,
        "missing_serials": list(outcome.missing_serials),
        "unexpected_serials": list(outcome.unexpected_serials),
        "affected_reservations": [
            {"reservation_id": rid, "quantity": qty}
            for rid, qty in outcome.affected_reservations
        ],
        "on_hand": outcome.on_hand,
        "reserved": outcome.reserved,
        "available": outcome.available,
        "released_qty": outcome.released_qty,
        "discrepancy_hold": outcome.discrepancy_hold,
        "replayed": outcome.replayed,
    }


def _reviewer_dict(view):
    return {
        "count_id": view["count_id"],
        "status": view["status"],
        "expected_qty": view["expected_qty"],
        "physical_qty": view["physical_qty"],
        "variance_qty": view["variance_qty"],
        "variance_value_cents": view["variance_value_cents"],
        "missing_serials": list(view["missing_serials"]),
        "unexpected_serials": list(view["unexpected_serials"]),
        "affected_reservations": [
            {"reservation_id": rid, "quantity": qty}
            for rid, qty in view["affected_reservations"]
        ],
        "evidence": [
            {"phase": item.phase, "actor": item.actor,
             "quantity": item.quantity, "serials": list(item.serials),
             "reference": item.reference}
            for item in view["evidence"]
        ],
        "discrepancy_hold": view["discrepancy_hold"],
    }


def preview_count(body):
    """Start + submit one blind count against live scope rows.

    Optional ``recount`` / ``corrected`` / ``approve`` objects in the
    count payload advance the same count through the policy state
    machine. Returns the blind counter view, the last outcome and the
    reviewer view (expected/variance figures live only there).
    """
    access = _access(body)
    company_id = access.company_id
    count = body.get("count")
    if not isinstance(count, dict):
        raise _invalid("count", "Send the count object.")
    count_id = _text(count.get("count_id")) or ""
    physical_qty = _quantity(count, "physical_qty")
    register = build_register(body, company_id)
    now = datetime.now()
    try:
        counter_view = register.start_count(
            count_id, company_id,
            _text(count.get("warehouse_id")) or "",
            _text(count.get("sku")) or "",
            counter=access.actor,
            count_type=_text(count.get("count_type")) or "full",
            shelves=count.get("shelves") if isinstance(
                count.get("shelves"), list) else None,
            now=now)
        outcome = register.submit_count(
            f"submit:{count_id}", count_id, actor=access.actor,
            physical_qty=physical_qty, serials=_serials(count), now=now)
        for step, submit in (("recount", register.submit_recount),
                             ("corrected", register.submit_corrected)):
            payload = count.get(step)
            if isinstance(payload, dict):
                kwargs = {}
                if step == "corrected":
                    kwargs["investigation_reference"] = (
                        _text(payload.get("investigation_reference")) or "")
                outcome = submit(
                    f"{step}:{count_id}", count_id,
                    actor=_text(payload.get("actor")) or "",
                    physical_qty=_quantity(payload, "physical_qty"),
                    serials=_serials(payload), now=now, **kwargs)
        approve = count.get("approve")
        if isinstance(approve, dict):
            release = approve.get("release_unsupported_qty")
            outcome = register.approve(
                f"approve:{count_id}", count_id,
                reviewer=_text(approve.get("reviewer")) or "",
                reviewer_role=_text(approve.get("reviewer_role")),
                release_unsupported_qty=_int(release)
                if release is not None else None,
                now=now)
    except CountError as error:
        raise AccessError("conflict", 409, "Count refused.",
                          {"reason": str(error)}) from error
    return {
        "counter_view": {**counter_view,
                         "shelves": list(counter_view["shelves"])},
        "outcome": _outcome_dict(outcome),
        "reviewer_view": _reviewer_dict(register.reviewer_view(count_id)),
    }
