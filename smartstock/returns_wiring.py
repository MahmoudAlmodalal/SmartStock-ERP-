"""SS-11 wiring (#47): returns_policy against request rows and site config.

Persistence/API layer following the ``repair_wiring`` pattern (#46).
Shipment, return-request, inspection and settlement rows arrive as
request dicts and are parsed strictly (ints or digit strings only,
bools/floats never pass as numbers, ISO dates only, explicit bool
flags) before the pure policy module decides; policy refusals surface
as 409 conflicts with the stable policy reason. The business return
policy (window, restocking fee, opened-goods acceptance) comes from
site config ``smartstock_return_policy`` and fails closed to ``None``
when unconfigured or malformed, so no automatic eligibility window or
refund decision is ever invented. No dedicated returns capability
exists yet, so previews require the existing ``manage_orders``
capability; credit-note preview additionally requires the caller to
state the finance role, which the policy enforces. Nothing here
writes: return-case persistence, quarantine stock moves, credit-note
posting, refund payment and RMA shipment stay with the existing
modules — these are the decision previews only. Original documents
are never edited here; exported/closed originals only ever produce a
linked correction preview.
"""

from datetime import date

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.returns_policy import (
    ReturnCase, ReturnLedger, ReturnPolicy, ReturnsError, ShipmentLine,
    check_eligibility, create_supplier_rma, edit_original_document,
    exchange, require_ordinary_return,
)

MAX_ROWS = 500


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.",
                       {field: message})


def _conflict(reason):
    return AccessError("conflict", 409, "Return refused by policy.",
                       {"reason": reason})


def _int(value):
    """Strict int from an int or digit string; bools/floats never pass."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _text(value):
    if isinstance(value, str) and value.strip() \
            and len(value.strip()) <= 140:
        return value.strip()
    return None


def _bool(row, field, default=False):
    value = row.get(field, default)
    if type(value) is not bool:
        raise _invalid(field, "Must be true or false.")
    return value


def _date(value, field):
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise _invalid(field, "Must be an ISO date (YYYY-MM-DD).")


def _texts(row, field):
    value = row.get(field)
    if value is None:
        return ()
    if not isinstance(value, list) or any(_text(v) is None for v in value):
        raise _invalid(field, "Must be a list of ids.")
    return tuple(v.strip() for v in value)


def _access(body, capability="manage_orders"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403,
                          "This returns action is not allowed.")
    return access


def parse_return_policy(config, company_id):
    """Configured return policy; fail closed to None if unset/bad.

    ``smartstock_return_policy`` is either one policy object or a
    per-company mapping with an optional ``*`` default. Without a
    valid configured policy there is no automatic window check and
    no refund decision (policy module refuses both).
    """
    value = config.get(company_id, config.get("*")) \
        if isinstance(config, dict) else None
    if value is None and isinstance(config, dict) \
            and "window_days" in config:
        value = config
    if not isinstance(value, dict):
        return None
    window = _int(value.get("window_days"))
    fee = _int(value.get("restocking_fee_cents", 0))
    opened = value.get("opened_goods_accepted", True)
    if window is None or window < 1 or fee is None or fee < 0 \
            or type(opened) is not bool:
        return None
    try:
        return ReturnPolicy(window_days=window,
                            restocking_fee_cents=fee,
                            opened_goods_accepted=opened)
    except ReturnsError:
        return None


def _policy(body):
    config = frappe.conf.get("smartstock_return_policy")
    return parse_return_policy(config, body.get("company_id") or "")


def _quantity(row, field, minimum=0, default=None):
    if row.get(field) is None and default is not None:
        return default
    value = _int(row.get(field))
    if value is None or value < minimum:
        raise _invalid(field, "Quantity must be a non-negative integer.")
    return value


def _required_text(row, field):
    value = _text(row.get(field))
    if value is None:
        raise _invalid(field, "Required.")
    return value


def _optional_text(row, field):
    if row.get(field) is None:
        return None
    return _required_text(row, field)


def parse_shipment_line(row):
    """One original shipment/sale line row -> ShipmentLine (strict)."""
    if not isinstance(row, dict):
        raise _invalid("shipment", "Shipment must be an object.")
    try:
        return ShipmentLine(
            shipment_id=_required_text(row, "shipment_id"),
            customer_id=_required_text(row, "customer_id"),
            branch_id=_required_text(row, "branch_id"),
            sku=_required_text(row, "sku"),
            quantity=_quantity(row, "quantity", minimum=1),
            unit_price_cents=_quantity(row, "unit_price_cents"),
            serials=_texts(row, "serials"),
            lot=_optional_text(row, "lot"),
            invoice_id=_optional_text(row, "invoice_id"),
            sold_on=_date(row["sold_on"], "sold_on")
            if row.get("sold_on") is not None else None,
            independently_billed=_bool(row, "independently_billed", True),
            component_of_whole_device=_bool(
                row, "component_of_whole_device"),
            exported=_bool(row, "exported"),
            period_closed=_bool(row, "period_closed"),
            shift_id=_optional_text(row, "shift_id"),
            shift_closed=_bool(row, "shift_closed"),
        )
    except ReturnsError as error:
        raise _conflict(str(error))


def _request_fields(body):
    row = body.get("request")
    if not isinstance(row, dict):
        raise _invalid("request", "Request must be an object.")
    return row


def _already_returned(body):
    row = body.get("already_returned") or {}
    if not isinstance(row, dict):
        raise _invalid("already_returned", "Must be an object.")
    return (_quantity(row, "quantity", default=0),
            _texts(row, "serials"))


def preview_return_eligibility(body):
    """Eligibility of a proposed return against the original shipment."""
    _access(body)
    line = parse_shipment_line(body.get("shipment"))
    request = _request_fields(body)
    already_qty, already_serials = _already_returned(body)
    try:
        eligibility = check_eligibility(
            line,
            shipment_id=_required_text(request, "shipment_id"),
            quantity=_quantity(request, "quantity", minimum=1),
            serials=_texts(request, "serials"),
            lot=_optional_text(request, "lot"),
            already_returned_quantity=already_qty,
            already_returned_serials=already_serials,
            requested_on=_date(request["requested_on"], "requested_on")
            if request.get("requested_on") is not None else None,
            policy=_policy(body),
        )
    except ReturnsError as error:
        raise _conflict(str(error))
    return {
        "shipment_id": eligibility.shipment_id,
        "sku": eligibility.sku,
        "requested_quantity": eligibility.requested_quantity,
        "remaining_quantity": eligibility.remaining_quantity,
        "serials": list(eligibility.serials),
        "route": eligibility.route,
        "ordinary_return_allowed": eligibility.route == "ordinary_return",
        "policy_configured": _policy(body) is not None,
    }


def _build_case(body):
    line = parse_shipment_line(body.get("shipment"))
    request = _request_fields(body)
    already_qty, already_serials = _already_returned(body)
    try:
        case = ReturnCase(
            _required_text(request, "return_id"), line,
            quantity=_quantity(request, "quantity", minimum=1),
            serials=_texts(request, "serials"),
            branch_id=_required_text(request, "branch_id"),
            requested_by=_required_text(request, "requested_by"),
            reason=_required_text(request, "reason"),
            already_returned_quantity=already_qty,
            already_returned_serials=already_serials,
            cross_branch_verifier=_optional_text(
                request, "cross_branch_verifier"),
            requested_on=_date(request["requested_on"], "requested_on")
            if request.get("requested_on") is not None else None,
            policy=_policy(body),
            lot=_optional_text(request, "lot"),
        )
    except ReturnsError as error:
        raise _conflict(str(error))
    return line, request, case


def _inspection_map(body):
    rows = body.get("inspections")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise _invalid("inspections", f"Send 1 to {MAX_ROWS} rows.")
    inspections = {}
    for row in rows:
        if not isinstance(row, dict):
            raise _invalid("inspections", "Rows must be objects.")
        key = _required_text(row, "key")
        if key in inspections:
            raise _invalid("inspections", "Duplicate inspection key.")
        spec = {"condition": _required_text(row, "condition"),
                "disposition": _required_text(row, "disposition")}
        for field in ("supervisor", "supplier_id", "rma_reference"):
            if row.get(field) is not None:
                spec[field] = _required_text(row, field)
        inspections[key] = spec
    return inspections


def _item_view(item):
    return {"sku": item.sku, "serial": item.serial,
            "quantity": item.quantity, "condition": item.condition,
            "disposition": item.disposition, "status": item.status,
            "available_for_sale": item.available_for_sale}


def preview_return_case(body):
    """Request -> quarantine receipt -> inspection -> settlement preview.

    Optional settlement rows run in policy order: ``credit`` then
    ``refund``, or ``exchange`` instead of refund; ``supplier_rma``
    may follow inspection. Every step is a preview; nothing posts.
    """
    _access(body)
    _line, request, case = _build_case(body)
    result = {"return_id": case.return_id, "stage": case.stage,
              "return_value_cents": case.return_value_cents,
              "route": case.eligibility.route}
    try:
        require_ordinary_return(case.eligibility)
        items = case.receive(
            received_by=_required_text(request, "received_by"))
        result["quarantined_items"] = [_item_view(i) for i in items]
        result["stage"] = case.stage
        items = case.inspect(
            _inspection_map(body),
            inspector=_required_text(request, "inspector"))
        result["inspected_items"] = [_item_view(i) for i in items]
        result["disposition_summary"] = case.disposition_summary()
        result["stage"] = case.stage

        if body.get("supplier_rma") is not None:
            row = body["supplier_rma"]
            if not isinstance(row, dict):
                raise _invalid("supplier_rma", "Must be an object.")
            rma = create_supplier_rma(
                case, rma_id=_required_text(row, "rma_id"),
                supplier_id=_required_text(row, "supplier_id"),
                reason=_required_text(row, "reason"))
            result["supplier_rma"] = {
                "rma_id": rma.rma_id, "supplier_id": rma.supplier_id,
                "serials": list(rma.serials), "quantity": rma.quantity,
                "status": rma.status}

        if body.get("credit") is not None:
            row = body["credit"]
            if not isinstance(row, dict):
                raise _invalid("credit", "Must be an object.")
            credit = case.credit(
                actor_role=_required_text(row, "actor_role"),
                finance_reconciled=_bool(row, "finance_reconciled"),
                correction_period=_optional_text(row, "correction_period"))
            result["credit_note"] = {
                "credit_id": credit.credit_id,
                "original_invoice_id": credit.original_invoice_id,
                "amount_cents": credit.amount_cents,
                "correction_of": credit.correction_of,
                "correction_period": credit.correction_period,
                "original_document_preserved":
                    credit.original_document_preserved}
            result["stage"] = case.stage

        if body.get("refund") is not None:
            row = body["refund"]
            if not isinstance(row, dict):
                raise _invalid("refund", "Must be an object.")
            refund = case.refund(
                amount_cents=_quantity(row, "amount_cents", minimum=1),
                policy=_policy(body),
                paid_cents=_quantity(row, "paid_cents"))
            result["refund"] = {
                "amount_cents": refund.amount_cents,
                "restocking_fee_cents": refund.restocking_fee_cents,
                "net_refund_cents": refund.net_refund_cents}
            result["stage"] = case.stage

        if body.get("exchange") is not None:
            row = body["exchange"]
            if not isinstance(row, dict):
                raise _invalid("exchange", "Must be an object.")
            swapped = exchange(
                case, new_sale_id=_required_text(row, "new_sale_id"),
                replacement_sku=_required_text(row, "replacement_sku"),
                replacement_price_cents=_quantity(
                    row, "replacement_price_cents"))
            result["exchange"] = {
                "new_sale_id": swapped.new_sale_id,
                "returned_value_cents": swapped.returned_value_cents,
                "replacement_sku": swapped.replacement_sku,
                "replacement_price_cents": swapped.replacement_price_cents,
                "price_difference_cents": swapped.price_difference_cents,
                "settlement": swapped.settlement,
                "amount_cents": swapped.amount_cents}
            result["stage"] = case.stage
    except ReturnsError as error:
        raise _conflict(str(error))
    return result


def preview_duplicate_guard(body):
    """Register proposed returns against already-returned rows in order.

    Catches duplicate return ids, duplicate serials and quantities
    beyond the shipped remainder before anything is persisted.
    """
    _access(body)
    line = parse_shipment_line(body.get("shipment"))
    already_qty, already_serials = _already_returned(body)
    ledger = ReturnLedger()
    # Seed the ledger with what persistence already recorded.
    if already_qty >= 1:
        seed = dict(body)
        seed["request"] = {
            "return_id": "__already_returned__",
            "shipment_id": line.shipment_id, "quantity": already_qty,
            "serials": list(already_serials), "branch_id": line.branch_id,
            "requested_by": "system", "reason": "already returned",
            "lot": line.lot}
        seed["already_returned"] = {}
        _l, _r, seed_case = _build_case(seed)
        try:
            ledger.register(seed_case)
        except ReturnsError as error:
            raise _conflict(str(error))
    rows = body.get("requests")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise _invalid("requests", f"Send 1 to {MAX_ROWS} rows.")
    registered = []
    for row in rows:
        if not isinstance(row, dict):
            raise _invalid("requests", "Rows must be objects.")
        single = dict(body)
        single["request"] = row
        single["already_returned"] = {}
        _l, _r, case = _build_case(single)
        try:
            ledger.register(case)
        except ReturnsError as error:
            raise _conflict(str(error))
        registered.append(case.return_id)
    return {"registered_return_ids": registered,
            "returned_quantity": ledger.returned_quantity(
                line.shipment_id, line.sku),
            "returned_serials": list(
                ledger.returned_serials(line.shipment_id)),
            "remaining_quantity": line.quantity
            - ledger.returned_quantity(line.shipment_id, line.sku)}


def preview_original_document_edit(body):
    """Originals are immutable; always refused with the policy reason."""
    _access(body)
    line = parse_shipment_line(body.get("shipment"))
    try:
        edit_original_document(line)
    except ReturnsError as error:
        raise _conflict(str(error))
    raise _conflict("original_document_immutable")
