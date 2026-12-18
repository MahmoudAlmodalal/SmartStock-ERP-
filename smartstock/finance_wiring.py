"""SS-12 wiring (#48): finance_policy against request rows and site config.

Persistence/API layer following the ``returns_wiring`` pattern (#47).
Shipment, invoice, payment, advance, refund, aging, bank-item and
correction rows arrive as request dicts and are parsed strictly
(amounts as integer cents only, ints or digit strings, bools/floats
never pass as numbers, ISO dates only, explicit bool flags) before
the pure policy module decides; policy refusals surface as 409
conflicts with the stable policy reason. Refund approval additionally
requires the approver to be listed in site config
``smartstock_finance_supervisors`` (one list, or a per-company mapping
with an optional ``*`` default) and fails closed when unconfigured,
so no refund is ever approved on an invented authority. No dedicated
finance capability exists yet, so previews require the existing
``manage_orders`` capability. Nothing here writes: invoice/payment
posting, advance and refund persistence, bank matching and ledger
entries stay with the existing modules — these are the decision
previews only. Original documents are never edited here; corrections
only ever produce a linked as-of total preview.
"""

from datetime import date
from decimal import Decimal

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.finance_policy import (
    Advance, AgingDocument, BankItem, CorrectionDocument, FinanceError,
    Invoice, Payment, Refund, ShipmentLine, aging_report, allocate_payment,
    apply_advance, approve_refund, corrected_total,
    create_invoice_from_shipment, dispose_excess, excess_after_cancellation,
    identify_collection_exceptions, profitability, reconcile_ledger,
    record_advance, register_payment,
)

MAX_ROWS = 500


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.",
                       {field: message})


def _conflict(reason):
    return AccessError("conflict", 409, "Finance action refused by policy.",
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


def _cents(row, field, *, required=True):
    """Integer cents -> Decimal money; floats/sub-cent never pass."""
    value = _int(row.get(field))
    if value is None:
        if required:
            raise _invalid(field, "Must be integer cents.")
        return Decimal("0.00")
    return (Decimal(value) / 100).quantize(Decimal("0.01"))


def _rows(body, field):
    value = body.get(field)
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ROWS \
            or any(not isinstance(row, dict) for row in value):
        raise _invalid(field, "Must be a list of rows.")
    return value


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
                          "This finance action is not allowed.")
    return access


def _company(body):
    company = _text(body.get("company"))
    if company is None:
        raise _invalid("company")
    return company


def _currency(body):
    currency = _text(body.get("currency"))
    if currency is None:
        raise _invalid("currency")
    return currency


def parse_finance_supervisors(config, company_id):
    """Configured finance supervisors; fail closed to empty if unset/bad.

    ``smartstock_finance_supervisors`` is either one list of approver
    ids or a per-company mapping with an optional ``*`` default.
    Without a valid configured list no refund approval preview passes.
    """
    value = config
    if isinstance(config, dict):
        value = config.get(company_id, config.get("*"))
    if not isinstance(value, list) or any(_text(v) is None for v in value):
        return ()
    return tuple(v.strip() for v in value)


def _supervisors(body):
    return parse_finance_supervisors(
        frappe.conf.get("smartstock_finance_supervisors"),
        body.get("company_id") or "")


def _shipment_lines(rows):
    lines = []
    for row in rows:
        ordered = _int(row.get("ordered_quantity"))
        delivered = _int(row.get("delivered_quantity"))
        if ordered is None or delivered is None:
            raise _invalid("lines", "Quantities must be integers.")
        lines.append(ShipmentLine(
            sku=row.get("sku") or "", ordered_quantity=ordered,
            delivered_quantity=delivered,
            unit_price=_cents(row, "unit_price_cents")))
    return lines


def _invoice(row, company, currency):
    return Invoice(
        invoice_id=row.get("invoice_id") or "",
        shipment_id=row.get("shipment_id") or "",
        order_id=row.get("order_id") or "",
        customer_id=row.get("customer_id") or "",
        company=company, currency=currency,
        lines=_shipment_lines(_rows(row, "lines")),
        issued_on=_date(row.get("issued_on"), "issued_on"),
        due_on=_date(row.get("due_on"), "due_on"),
        allocated_amount=_cents(row, "allocated_cents", required=False))


def _payment(row, company, currency):
    return Payment(
        payment_id=row.get("payment_id") or "",
        party_id=row.get("party_id") or "",
        party_kind=row.get("party_kind") or "",
        company=company, currency=currency,
        amount=_cents(row, "amount_cents"),
        method=row.get("method") or "",
        evidence_reference=row.get("evidence_reference") or "",
        received_on=_date(row.get("received_on"), "received_on"),
        recorded_by=row.get("recorded_by") or "",
        order_id=_text(row.get("order_id")),
        idempotency_key=_text(row.get("idempotency_key")))


def _advance(row, company, currency):
    return Advance(
        advance_id=row.get("advance_id") or "",
        customer_id=row.get("customer_id") or "",
        order_id=row.get("order_id") or "",
        company=company, currency=currency,
        amount=_cents(row, "amount_cents"),
        applied_amount=_cents(row, "applied_cents", required=False),
        refunded_amount=_cents(row, "refunded_cents", required=False),
        retained_amount=_cents(row, "retained_cents", required=False),
        source_payment_id=_text(row.get("source_payment_id")))


def _invoice_view(invoice):
    return {"invoice_id": invoice.invoice_id,
            "shipment_id": invoice.shipment_id,
            "order_id": invoice.order_id,
            "customer_id": invoice.customer_id,
            "total": str(invoice.total),
            "allocated_amount": str(invoice.allocated_amount),
            "outstanding": str(invoice.outstanding),
            "status": invoice.status,
            "inventory_updating": invoice.inventory_updating,
            "lines": [{"sku": line.sku,
                       "delivered_quantity": line.delivered_quantity,
                       "billed_amount": str(line.billed_amount)}
                      for line in invoice.lines]}


def preview_shipment_invoice(body):
    """Delivered-quantity invoice preview; one per eligible shipment."""
    _access(body)
    try:
        invoice = create_invoice_from_shipment(
            invoice_id=body.get("invoice_id") or "",
            shipment_id=body.get("shipment_id") or "",
            order_id=body.get("order_id") or "",
            customer_id=body.get("customer_id") or "",
            company=_company(body), currency=_currency(body),
            lines=_shipment_lines(_rows(body, "lines")),
            issued_on=_date(body.get("issued_on"), "issued_on"),
            due_on=_date(body.get("due_on"), "due_on"),
            invoiced_shipment_ids=_texts(body, "invoiced_shipment_ids"))
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return _invoice_view(invoice)


def preview_payment_registration(body):
    """Idempotent payment registration preview; retries never double."""
    _access(body)
    company, currency = _company(body), _currency(body)
    try:
        existing = [_payment(row, company, currency)
                    for row in _rows(body, "existing_payments")]
        payment, created = register_payment(
            existing, _payment(body.get("payment") or {}, company, currency))
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"payment_id": payment.payment_id, "created": created,
            "amount": str(payment.amount), "party_id": payment.party_id,
            "evidence_reference": payment.evidence_reference}


def preview_payment_allocation(body):
    """Per-invoice allocation preview; remainder stays unapplied."""
    _access(body)
    company, currency = _company(body), _currency(body)
    raw_allocations = body.get("allocations")
    if not isinstance(raw_allocations, dict) or not raw_allocations:
        raise _invalid("allocations", "Must map invoice_id to cents.")
    allocations = {}
    for invoice_id, cents in raw_allocations.items():
        value = _int(cents)
        if value is None:
            raise _invalid("allocations", "Amounts must be integer cents.")
        allocations[invoice_id] = (Decimal(value) / 100).quantize(
            Decimal("0.01"))
    try:
        result = allocate_payment(
            _payment(body.get("payment") or {}, company, currency),
            [_invoice(row, company, currency)
             for row in _rows(body, "invoices")],
            allocations)
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"invoices": [_invoice_view(i) for i in result.invoices],
            "allocations": [{"payment_id": a.payment_id,
                             "invoice_id": a.invoice_id,
                             "amount": str(a.amount)}
                            for a in result.allocations],
            "unapplied_amount": str(result.unapplied_amount)}


def preview_advance(body):
    """Order-linked advance record + optional application preview."""
    _access(body)
    company, currency = _company(body), _currency(body)
    try:
        advance = record_advance(
            _payment(body.get("payment") or {}, company, currency),
            advance_id=body.get("advance_id") or "")
        view = {"advance_id": advance.advance_id,
                "customer_id": advance.customer_id,
                "order_id": advance.order_id,
                "amount": str(advance.amount),
                "available": str(advance.available),
                "source_payment_id": advance.source_payment_id}
        if body.get("invoice") is not None:
            advance, invoice = apply_advance(
                advance, _invoice(body["invoice"], company, currency),
                _cents(body, "apply_cents"))
            view["available"] = str(advance.available)
            view["invoice"] = _invoice_view(invoice)
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return view


def preview_excess_disposition(body):
    """Cancelled-order excess advance disposition preview, exactly once."""
    _access(body)
    company, currency = _company(body), _currency(body)
    try:
        excess = excess_after_cancellation(
            _advance(body.get("advance") or {}, company, currency),
            order_cancelled=_bool(body, "order_cancelled"))
        disposition = dispose_excess(
            excess, action=body.get("action") or "",
            requested_by=body.get("requested_by") or "",
            approved_by=body.get("approved_by") or "",
            customer_consent=_bool(body, "customer_consent"),
            consent_reference=_text(body.get("consent_reference")),
            evidence_reference=_text(body.get("evidence_reference")))
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"advance_id": disposition.excess.advance_id,
            "action": disposition.action,
            "amount": str(disposition.amount),
            "status": disposition.excess.status,
            "remaining_liability": str(disposition.remaining_liability)}


def preview_refund_approval(body):
    """Independent finance-supervisor refund approval preview.

    Fails closed unless the approver is a configured finance
    supervisor; self-approval is refused by the policy module.
    """
    _access(body)
    row = body.get("refund") or {}
    approved_by = _text(body.get("approved_by"))
    if approved_by is None or approved_by not in _supervisors(body):
        raise _conflict("finance_supervisor_required")
    try:
        refund = approve_refund(
            Refund(refund_id=row.get("refund_id") or "",
                   customer_id=row.get("customer_id") or "",
                   amount=_cents(row, "amount_cents"),
                   available_credit=_cents(row, "available_credit_cents"),
                   original_payment_id=row.get("original_payment_id") or "",
                   evidence_reference=row.get("evidence_reference") or "",
                   requested_by=row.get("requested_by") or ""),
            approved_by=approved_by, approver_role="finance_supervisor")
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"refund_id": refund.refund_id, "status": refund.status,
            "amount": str(refund.amount), "approved_by": refund.approved_by,
            "original_payment_id": refund.original_payment_id}


def preview_aging_report(body):
    """Customer/supplier aging preview with historical cutoff."""
    _access(body)
    documents = []
    for row in _rows(body, "documents"):
        settlements = tuple(
            (_date(s.get("settled_on"), "settled_on"),
             _cents(s, "amount_cents"))
            for s in _rows(row, "settlements"))
        try:
            documents.append(AgingDocument(
                document_id=row.get("document_id") or "",
                party_id=row.get("party_id") or "",
                party_kind=row.get("party_kind") or "",
                issued_on=_date(row.get("issued_on"), "issued_on"),
                due_on=_date(row.get("due_on"), "due_on"),
                amount=_cents(row, "amount_cents"),
                settlements=settlements))
        except FinanceError as error:
            raise _conflict(str(error)) from None
    try:
        report = aging_report(
            documents, party_kind=body.get("party_kind") or "",
            as_of=_date(body.get("as_of"), "as_of"))
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"party_kind": report.party_kind, "as_of": str(report.as_of),
            "buckets": {k: str(v) for k, v in report.buckets.items()},
            "total_outstanding": str(report.total_outstanding),
            "overdue_total": str(report.overdue_total)}


def preview_collection_exceptions(body):
    """Rejected checks / unmatched transfers preview, named not buried."""
    _access(body)
    try:
        result = identify_collection_exceptions([
            BankItem(item_id=row.get("item_id") or "",
                     kind=row.get("kind") or "",
                     amount=_cents(row, "amount_cents"),
                     reference=row.get("reference") or "",
                     status=row.get("status") or "received",
                     matched_payment_id=_text(row.get("matched_payment_id")))
            for row in _rows(body, "items")])
    except FinanceError as error:
        raise _conflict(str(error)) from None
    view = lambda items: [{"item_id": i.item_id, "amount": str(i.amount),
                           "reference": i.reference} for i in items]
    return {"rejected_checks": view(result.rejected_checks),
            "unmatched_transfers": view(result.unmatched_transfers),
            "cleared": view(result.cleared),
            "exception_total": str(result.exception_total)}


def preview_corrected_total(body):
    """As-of corrected total preview; the original is never edited."""
    _access(body)
    try:
        corrections = [
            CorrectionDocument(
                correction_id=row.get("correction_id") or "",
                original_document_id=row.get("original_document_id") or "",
                amount_delta=_cents(row, "amount_delta_cents"),
                reason=row.get("reason") or "",
                issued_on=_date(row.get("issued_on"), "issued_on"),
                recorded_by=row.get("recorded_by") or "")
            for row in _rows(body, "corrections")]
        total = corrected_total(
            _cents(body, "original_amount_cents"), corrections,
            original_document_id=body.get("original_document_id") or "",
            as_of=_date(body.get("as_of"), "as_of"))
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"original_document_id": body.get("original_document_id"),
            "corrected_total": str(total)}


def preview_profitability(body):
    """Gross profit / contribution-after-freight preview, dated cutoff."""
    _access(body)
    charges = []
    for row in _rows(body, "freight_charges"):
        if row.get("charged_on") is not None:
            charges.append((_date(row["charged_on"], "charged_on"),
                            _cents(row, "amount_cents")))
        else:
            charges.append(_cents(row, "amount_cents"))
    try:
        result = profitability(
            revenue=_cents(body, "revenue_cents"),
            cogs=_cents(body, "cogs_cents"), freight_charges=charges,
            as_of=_date(body["as_of"], "as_of")
            if body.get("as_of") is not None else None)
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"revenue": str(result.revenue), "cogs": str(result.cogs),
            "freight": str(result.freight),
            "gross_profit": str(result.gross_profit),
            "contribution": str(result.contribution),
            "contribution_margin_percent":
                None if result.contribution_margin_percent is None
                else str(result.contribution_margin_percent)}


def preview_reconciliation(body):
    """Exact ledger-vs-subledger reconciliation preview, to the cent."""
    _access(body)
    amounts = body.get("subledger_amounts_cents")
    if not isinstance(amounts, list) \
            or any(_int(a) is None for a in amounts):
        raise _invalid("subledger_amounts_cents",
                       "Must be a list of integer cents.")
    try:
        result = reconcile_ledger(
            ledger_total=_cents(body, "ledger_total_cents"),
            subledger_amounts=[(Decimal(a) / 100).quantize(Decimal("0.01"))
                               for a in amounts],
            unmatched_references=_texts(body, "unmatched_references"))
    except FinanceError as error:
        raise _conflict(str(error)) from None
    return {"ledger_total": str(result.ledger_total),
            "subledger_total": str(result.subledger_total),
            "difference": str(result.difference),
            "balanced": result.balanced,
            "unmatched_references": list(result.unmatched_references)}
