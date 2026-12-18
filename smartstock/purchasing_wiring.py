"""SS-03 wiring (#39): purchasing_policy against request rows and site config.

Persistence/API layer following the ``catalog_wiring`` pattern (#38). The
purchase-approval threshold comes from site config
(``smartstock_purchase_approval_threshold_cents``, keyed by company id or
``"*"``); an unconfigured threshold fails closed (every commitment needs
independent approval) instead of silently allowing spend. Quote, order,
receipt, invoice and payment rows arrive as request dicts and are parsed
strictly (ints or digit strings only, bools/floats never pass) before the
pure policy module decides; policy refusals surface as 409 conflicts with
the stable policy reason. Nothing here writes: ERPNext posting and
persistence of orders/receipts/invoices stay with the existing modules,
and the mandatory #39 example (6 @ 100 + 4 @ 110, invoices 600/440,
60 freight by quantity -> 636/464, pay 200 -> balances 400/440) is covered
end to end through ``match_supplier_invoices`` + ``apply_supplier_payments``.
"""

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.purchasing_policy import (
    InvoiceLine,
    OrderLine,
    PurchasingError,
    ReceiptLine,
    SupplierQuote,
    allocate_freight,
    apply_payments,
    compare_quotes,
    delivery_state,
    inventory_values,
    match_invoices,
    purchase_approval,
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


def _access(body, capability):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403, "This purchasing action is not allowed.")
    return access


def parse_threshold_cents(config, company_id):
    """Configured approval threshold in cents, or None (fail closed)."""
    value = config
    if isinstance(config, dict):
        value = config.get(company_id, config.get("*"))
    parsed = _int(value)
    if parsed is None or parsed < 0:
        return None
    return parsed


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
    except PurchasingError as error:
        raise AccessError("purchasing_conflict", 409, str(error)) from error


def _quote(row):
    return SupplierQuote(
        supplier_id=row.get("supplier_id"),
        unit_price_cents=_int(row.get("unit_price_cents")),
        quantity=_int(row.get("quantity")),
        lead_days=_int(row.get("lead_days", 0)),
        freight_cents=_int(row.get("freight_cents", 0)),
        warranty_months=_int(row.get("warranty_months", 0)),
    )


def _receipt(row):
    return ReceiptLine(
        receipt_line_id=row.get("receipt_line_id"),
        order_line_id=row.get("order_line_id"),
        quantity=_int(row.get("quantity")),
        unit_price_cents=_int(row.get("unit_price_cents")),
    )


def compare_supplier_quotes(body):
    """Rank quotes by landed total, then lead time, then warranty."""
    _access(body, "manage_orders")
    ranked = _policy(lambda: compare_quotes([_quote(row) for row in _rows(body, "quotes")]))
    return {
        "quotes": [
            {
                "supplier_id": quote.supplier_id,
                "goods_cents": quote.goods_cents,
                "landed_total_cents": quote.landed_total_cents,
                "lead_days": quote.lead_days,
                "warranty_months": quote.warranty_months,
            }
            for quote in ranked
        ],
        "recommended_supplier_id": ranked[0].supplier_id,
    }


def check_purchase_approval(body):
    """Threshold gate from site config; unconfigured means approval required."""
    access = _access(body, "manage_orders")
    total = _int(body.get("total_cents"))
    if total is None or total < 0:
        raise _invalid("total_cents", "Use a non-negative whole number.")
    requester = body.get("requester") or access.actor
    approver = body.get("approver") or None
    if not isinstance(requester, str) or (approver is not None and not isinstance(approver, str)):
        raise _invalid("requester", "Expected text.")
    threshold = parse_threshold_cents(
        frappe.conf.get("smartstock_purchase_approval_threshold_cents"), access.company_id
    )
    if threshold is None:
        # Fail closed: no configured threshold, so independent approval is
        # always required and self-approval never counts.
        decision = _policy(
            lambda: purchase_approval(1, 0, requester=requester, approver=approver)
        )
        return {
            "approval_required": True,
            "allowed": decision.allowed,
            "reason": "threshold_not_configured" if not decision.allowed else decision.reason,
            "threshold_cents": None,
            "total_cents": total,
        }
    decision = _policy(
        lambda: purchase_approval(total, threshold, requester=requester, approver=approver)
    )
    return {
        "approval_required": decision.approval_required,
        "allowed": decision.allowed,
        "reason": decision.reason,
        "threshold_cents": threshold,
        "total_cents": total,
    }


def order_delivery_status(body):
    """Ordered/received/outstanding per order line from receipt rows."""
    _access(body, "manage_orders")
    order_rows = _rows(body, "order_lines")
    receipt_rows = body.get("receipt_lines") or []
    if not isinstance(receipt_rows, list) or len(receipt_rows) > MAX_ROWS:
        raise _invalid("receipt_lines", f"Send at most {MAX_ROWS} rows.")
    receipts = _policy(lambda: [_receipt(row) for row in receipt_rows])
    lines = []
    for row in order_rows:
        closed = _int(row.get("closed_qty", 0))
        if closed is None or closed < 0:
            raise _invalid("closed_qty", "Use a non-negative whole number.")
        state = _policy(lambda row=row, closed=closed: delivery_state(
            OrderLine(
                line_id=row.get("line_id"),
                sku=row.get("sku"),
                ordered_qty=_int(row.get("ordered_qty")),
                unit_price_cents=_int(row.get("unit_price_cents")),
            ),
            receipts,
            closed_qty=closed,
        ))
        lines.append({
            "line_id": row.get("line_id"),
            "ordered_qty": state.ordered_qty,
            "received_qty": state.received_qty,
            "outstanding_qty": state.outstanding_qty,
            "over_received_qty": state.over_received_qty,
            "status": state.status,
        })
    return {"lines": lines}


def match_supplier_invoices(body):
    """Exact invoice-to-receipt matching plus optional freight allocation."""
    _access(body, "manage_invoices")
    supplier_id = body.get("supplier_id")
    if not isinstance(supplier_id, str) or not supplier_id.strip():
        raise _invalid("supplier_id", "Enter a supplier.")
    receipts = _policy(lambda: [_receipt(row) for row in _rows(body, "receipt_lines")])
    invoices = _policy(lambda: [
        InvoiceLine(
            invoice_ref=row.get("invoice_ref"),
            receipt_line_id=row.get("receipt_line_id"),
            quantity=_int(row.get("quantity")),
            unit_price_cents=_int(row.get("unit_price_cents")),
        )
        for row in _rows(body, "invoice_lines")
    ])
    known = body.get("known_invoice_refs") or []
    if not isinstance(known, list) or any(not isinstance(ref, str) for ref in known):
        raise _invalid("known_invoice_refs", "Expected a list of invoice references.")
    result = _policy(lambda: match_invoices(
        receipts, invoices, supplier_id=supplier_id, known_invoice_refs=known
    ))
    payload = {
        "invoice_totals_cents": result.invoice_totals,
        "billed_by_receipt_line": result.billed_by_receipt_line,
        "unbilled_by_receipt_line": result.unbilled_by_receipt_line,
        "total_cents": result.total_cents,
        "freight_allocations_cents": None,
        "inventory_values_cents": None,
    }
    if body.get("freight_cents") is not None:
        freight = _int(body.get("freight_cents"))
        if freight is None or freight < 0:
            raise _invalid("freight_cents", "Use a non-negative whole number.")
        method = body.get("freight_method") or "quantity"
        if method not in ("quantity", "value", "explicit"):
            raise _invalid("freight_method", "Use quantity, value or explicit.")
        explicit = body.get("explicit_allocations_cents")
        if explicit is not None:
            if not isinstance(explicit, dict):
                raise _invalid("explicit_allocations_cents", "Expected an object.")
            explicit = {key: _int(value) for key, value in explicit.items()}
        allocations = _policy(lambda: allocate_freight(
            receipts, freight, method=method, explicit=explicit
        ))
        payload["freight_allocations_cents"] = allocations
        payload["inventory_values_cents"] = inventory_values(receipts, allocations)
    return payload


def apply_supplier_payments(body):
    """Partial payments against invoice totals; balance stays per invoice."""
    _access(body, "manage_invoices")
    totals = body.get("invoice_totals_cents")
    if not isinstance(totals, dict) or not totals or len(totals) > MAX_ROWS:
        raise _invalid("invoice_totals_cents", "Send invoice totals as an object.")
    parsed_totals = {ref: _int(total) for ref, total in totals.items()}
    payments = []
    for row in _rows(body, "payments"):
        payments.append((row.get("invoice_ref"), _int(row.get("amount_cents"))))
    balances = _policy(lambda: apply_payments(parsed_totals, payments))
    return {"balances_cents": balances}
