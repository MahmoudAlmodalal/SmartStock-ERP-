"""SS-07 wiring (#43): sales_policy against request rows and site config.

Persistence/API layer following the ``count_wiring`` pattern (#42).
Enabled intake channels come from site config
(``smartstock_sales_channels``, a list or a dict keyed by company id or
``"*"``) and the default quote validity from
``smartstock_quote_validity_days`` (an int or the same dict shape); both
fail closed — with no configured channels no channel accepts orders, and
with no configured validity a quote expires the day it is issued instead
of staying open-ended. Customer, quote and order rows arrive as request
dicts and are parsed strictly (ints or digit strings only, bools/floats
never pass) before the pure policy module decides; policy refusals
surface as 409 conflicts with the stable policy reason. Nothing here
writes: persistence of customers/quotes/orders, ERPNext sales-order
posting and Finance settlement of amendment differences stay with the
existing modules.
"""

from datetime import date, timedelta

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.sales_policy import (
    CHANNELS,
    Customer,
    DeliveryAddress,
    FulfillmentState,
    Quote,
    SalesError,
    SalesLine,
    amend_order,
    approve_quote,
    cancel_quantity,
    check_credit,
    create_sales_order,
    order_from_quote,
    plan_allocation,
    propose_substitution,
    revise_quote,
    validate_seller_import,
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


def _access(body, capability="manage_orders"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403, "This sales action is not allowed.")
    return access


def _company_value(config, company_id):
    if isinstance(config, dict):
        return config.get(company_id, config.get("*"))
    return config


def parse_channels(config, company_id):
    """Configured intake channels for the company; empty (fail closed) if unset."""
    value = _company_value(config, company_id)
    if not isinstance(value, (list, tuple)):
        return ()
    channels = []
    for entry in value:
        channel = _text(entry)
        if channel in CHANNELS and channel not in channels:
            channels.append(channel)
    return tuple(channels)


def parse_quote_validity_days(config, company_id):
    """Configured quote validity; 0 (expires on issue day) if unset/invalid."""
    value = _int(_company_value(config, company_id))
    return value if value is not None and 0 <= value <= 365 else 0


def _rows(body, field, required=True):
    rows = body.get(field)
    if rows is None and not required:
        return []
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise _invalid(field, f"Send 1 to {MAX_ROWS} rows.")
    if any(not isinstance(row, dict) for row in rows):
        raise _invalid(field, "Rows must be objects.")
    return rows


def _quantity(row, field, minimum=0):
    value = _int(row.get(field))
    if value is None or value < minimum:
        raise _invalid(field, "Quantity must be a non-negative integer.")
    return value


def _date(row, field):
    value = row.get(field)
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise _invalid(field, "Date must be YYYY-MM-DD.")


def _conflict(error):
    return AccessError("conflict", 409, "Sales refused.", {"reason": str(error)})


def parse_customer(row):
    """Strict customer row -> policy Customer (addresses included)."""
    if not isinstance(row, dict):
        raise _invalid("customer", "Send the customer object.")
    try:
        addresses = tuple(
            DeliveryAddress(
                _text(item.get("address_id")) or "",
                _text(item.get("label")) or "",
                _text(item.get("line")) or "",
                _text(item.get("city")) or "",
            )
            for item in _rows(row, "addresses", required=False)
        )
        return Customer(
            customer_id=_text(row.get("customer_id")) or "",
            kind=_text(row.get("kind")) or "",
            name=_text(row.get("name")) or "",
            addresses=addresses,
            tax_id=_text(row.get("tax_id")),
            membership_status=_text(row.get("membership_status")) or "active",
            credit_limit_cents=_quantity(row, "credit_limit_cents")
            if row.get("credit_limit_cents") is not None else 0,
        )
    except SalesError as error:
        raise _conflict(error) from error


def parse_lines(rows):
    try:
        return tuple(
            SalesLine(
                _text(row.get("sku")) or "",
                _quantity(row, "quantity", minimum=1),
                _quantity(row, "unit_price_cents"),
            )
            for row in rows
        )
    except SalesError as error:
        raise _conflict(error) from error


def _line_dicts(lines):
    return [
        {"sku": line.sku, "quantity": line.quantity,
         "unit_price_cents": line.unit_price_cents,
         "total_cents": line.total_cents}
        for line in lines
    ]


def _order_dict(order):
    return {
        "order_id": order.order_id,
        "customer_id": order.customer_id,
        "channel": order.channel,
        "delivery_address_id": order.delivery_address_id,
        "lines": _line_dicts(order.lines),
        "version": order.version,
        "deposit_cents": order.deposit_cents,
        "status": order.status,
        "total_cents": order.total_cents,
    }


def _require_channel(body, company_id):
    channel = _text(body.get("channel")) or ""
    enabled = parse_channels(
        frappe.conf.get("smartstock_sales_channels"), company_id)
    if channel not in enabled:
        raise AccessError("conflict", 409, "Sales refused.",
                          {"reason": "channel_not_enabled"})
    return channel


def preview_sales_order(body):
    """One intake preview for store/phone/messaging against live rows.

    Optional ``availability`` rows (sku -> available) add the partial
    allocation per line: reserved what exists, backordered the rest.
    Returns the order as policy would confirm it plus the credit
    decision; nothing is persisted.
    """
    access = _access(body)
    channel = _require_channel(body, access.company_id)
    customer = parse_customer(body.get("customer"))
    lines = parse_lines(_rows(body, "lines"))
    outstanding = _quantity(body, "outstanding_cents") \
        if body.get("outstanding_cents") is not None else 0
    deposit = _quantity(body, "deposit_cents") \
        if body.get("deposit_cents") is not None else 0
    try:
        order = create_sales_order(
            order_id=_text(body.get("order_id")) or "",
            customer=customer,
            channel=channel,
            delivery_address_id=_text(body.get("delivery_address_id")) or "",
            lines=lines,
            outstanding_cents=outstanding,
            deposit_cents=deposit,
        )
        decision = check_credit(
            customer, outstanding_cents=outstanding,
            order_total_cents=order.total_cents, deposit_cents=deposit)
    except SalesError as error:
        raise _conflict(error) from error
    availability = {}
    for row in _rows(body, "availability", required=False):
        sku = (_text(row.get("sku")) or "").upper()
        if sku:
            availability[sku] = _quantity(row, "available")
    allocations = []
    for line in order.lines:
        state = plan_allocation(line.quantity, availability.get(line.sku, 0))
        allocations.append({
            "sku": line.sku, "ordered": state.ordered,
            "reserved": state.reserved, "backordered": state.backordered,
        })
    return {
        "order": _order_dict(order),
        "credit": {
            "allowed": decision.allowed, "reason": decision.reason,
            "exposure_cents": decision.exposure_cents,
            "credit_limit_cents": decision.credit_limit_cents,
        },
        "allocations": allocations,
    }


def preview_quote_order(body):
    """Approve a quote row and freeze its prices onto an order preview.

    ``catalog_prices_cents`` in the payload is accepted only to prove it
    is ignored, mirroring the policy module. A ``revise`` object first
    supersedes the quote with a new version (validity from site config
    when ``expires_on`` is omitted) and the revision is what approves.
    """
    access = _access(body)
    channel = _require_channel(body, access.company_id)
    customer = parse_customer(body.get("customer"))
    quote_row = body.get("quote")
    if not isinstance(quote_row, dict):
        raise _invalid("quote", "Send the quote object.")
    on = _date(body, "on") if body.get("on") is not None else date.today()
    validity = parse_quote_validity_days(
        frappe.conf.get("smartstock_quote_validity_days"), access.company_id)
    try:
        issued = _date(quote_row, "issued_on") \
            if quote_row.get("issued_on") is not None else on
        expires = _date(quote_row, "expires_on") \
            if quote_row.get("expires_on") is not None \
            else issued + timedelta(days=validity)
        quote = Quote(
            quote_id=_text(quote_row.get("quote_id")) or "",
            customer_id=_text(quote_row.get("customer_id")) or "",
            lines=parse_lines(_rows(quote_row, "lines")),
            issued_on=issued,
            expires_on=expires,
            version=_quantity(quote_row, "version", minimum=1)
            if quote_row.get("version") is not None else 1,
            status=_text(quote_row.get("status")) or "draft",
        )
        superseded = None
        revise = body.get("revise")
        if isinstance(revise, dict):
            revise_expires = _date(revise, "expires_on") \
                if revise.get("expires_on") is not None \
                else on + timedelta(days=validity)
            superseded, quote = revise_quote(
                quote, lines=parse_lines(_rows(revise, "lines")),
                expires_on=revise_expires, on=on)
        approved = approve_quote(quote, customer, on=on)
        order = order_from_quote(
            approved,
            order_id=_text(body.get("order_id")) or "",
            customer=customer,
            channel=channel,
            delivery_address_id=_text(body.get("delivery_address_id")) or "",
            on=on,
            catalog_prices_cents=body.get("catalog_prices_cents"),
            outstanding_cents=_quantity(body, "outstanding_cents")
            if body.get("outstanding_cents") is not None else 0,
            deposit_cents=_quantity(body, "deposit_cents")
            if body.get("deposit_cents") is not None else 0,
        )
    except SalesError as error:
        raise _conflict(error) from error
    return {
        "quote": {
            "quote_id": approved.quote_id, "version": approved.version,
            "status": approved.status,
            "expires_on": approved.expires_on.isoformat(),
            "total_cents": approved.total_cents,
            "superseded_version": superseded.version if superseded else None,
        },
        "order": _order_dict(order),
    }


def preview_amendment(body):
    """Amendment preview: version bump + Finance advance difference.

    Optional ``substitution`` (consent mandatory, even at zero price
    difference) and ``cancel`` (open quantity only, shipped never
    cancels) objects run through the same policy decisions.
    """
    access = _access(body)
    channel = _require_channel(body, access.company_id)
    customer = parse_customer(body.get("customer"))
    try:
        order = create_sales_order(
            order_id=_text(body.get("order_id")) or "",
            customer=customer,
            channel=channel,
            delivery_address_id=_text(body.get("delivery_address_id")) or "",
            lines=parse_lines(_rows(body, "lines")),
            deposit_cents=_quantity(body, "deposit_cents")
            if body.get("deposit_cents") is not None else 0,
        )
        result = amend_order(
            order,
            lines=parse_lines(_rows(body, "amended_lines")),
            delivered_quantity=_quantity(body, "delivered_quantity")
            if body.get("delivered_quantity") is not None else 0,
        )
        substitution = None
        sub_row = body.get("substitution")
        if isinstance(sub_row, dict):
            sub = propose_substitution(
                original_sku=_text(sub_row.get("original_sku")) or "",
                substitute_sku=_text(sub_row.get("substitute_sku")) or "",
                quantity=_quantity(sub_row, "quantity", minimum=1),
                original_unit_price_cents=_quantity(
                    sub_row, "original_unit_price_cents"),
                substitute_unit_price_cents=_quantity(
                    sub_row, "substitute_unit_price_cents"),
                customer_consent=sub_row.get("customer_consent") is True,
                consent_reference=_text(sub_row.get("consent_reference")),
            )
            substitution = {
                "original_sku": sub.original_sku,
                "substitute_sku": sub.substitute_sku,
                "quantity": sub.quantity,
                "price_difference_cents": sub.price_difference_cents,
                "consent_reference": sub.consent_reference,
            }
        cancellation = None
        cancel_row = body.get("cancel")
        if isinstance(cancel_row, dict):
            state = FulfillmentState(
                ordered=_quantity(cancel_row, "ordered", minimum=1),
                reserved=_quantity(cancel_row, "reserved")
                if cancel_row.get("reserved") is not None else 0,
                staged=_quantity(cancel_row, "staged")
                if cancel_row.get("staged") is not None else 0,
                shipped=_quantity(cancel_row, "shipped")
                if cancel_row.get("shipped") is not None else 0,
                cancelled=_quantity(cancel_row, "cancelled")
                if cancel_row.get("cancelled") is not None else 0,
            )
            cancelled = cancel_quantity(
                state, _quantity(cancel_row, "quantity", minimum=1))
            cancellation = {
                "cancelled_quantity": cancelled.cancelled_quantity,
                "released_reserved": cancelled.released_reserved,
                "return_to_shelf": cancelled.return_to_shelf,
                "shipped": cancelled.state.shipped,
                "open_quantity": cancelled.state.open_quantity,
            }
    except SalesError as error:
        raise _conflict(error) from error
    return {
        "order": _order_dict(result.order),
        "previous_version": result.previous_version,
        "total_difference_cents": result.total_difference_cents,
        "advance_payment_difference_cents":
            result.advance_payment_difference_cents,
        "finance_action_required": result.finance_action_required,
        "substitution": substitution,
        "cancellation": cancellation,
    }


def preview_seller_import(body):
    """Seller-file import validation preview; malformed writes nothing."""
    _access(body)
    payload = body.get("payload")
    seen_import_ids = body.get("seen_import_ids") or []
    seen_external_refs = body.get("seen_external_refs") or []
    if not isinstance(seen_import_ids, list) \
            or not isinstance(seen_external_refs, list):
        raise _invalid("seen_import_ids", "Send lists of seen ids.")
    result = validate_seller_import(
        payload, seen_import_ids=seen_import_ids,
        seen_external_refs=seen_external_refs)
    return {
        "import_id": result.import_id,
        "structure_valid": result.structure_valid,
        "duplicate": result.duplicate,
        "writes_allowed": result.writes_allowed,
        "accepted": [
            {"external_ref": order["external_ref"],
             "customer_id": order["customer_id"],
             "channel": order["channel"],
             "lines": _line_dicts(order["lines"])}
            for order in result.accepted
        ],
        "exceptions": [
            {"external_ref": item.external_ref, "errors": list(item.errors)}
            for item in result.exceptions
        ],
    }
