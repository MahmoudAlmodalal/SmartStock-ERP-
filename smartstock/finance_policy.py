"""SS-12 (#48) finance, receivables, payables and reconciliation policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``sales_policy`` pattern. Persistence / ERPNext postings live elsewhere; this
module answers the finance questions callers must not re-derive:

- shipment-linked invoices bill delivered quantities only, one invoice per
  eligible shipment, inventory updating disabled, company/currency bounded;
- partial payments and per-invoice allocations, with any unapplied remainder
  preserved separately as an advance (never silently absorbed);
- customer advances traceable to their order; excess advance after a
  cancellation awaits a Finance-approved disposition — exactly one refund or
  one retained credit, retention only with customer consent;
- refunds need independent (requester != approver) Finance approval and are
  linked to available credit and original payment evidence;
- customer and supplier aging with historical cutoffs (later settlements or
  corrections never rewrite an earlier as-of view);
- rejected checks and unmatched transfers surfaced as collection exceptions;
- historical correction documents instead of editing originals;
- gross profit and contribution after freight, zero revenue included;
- exact ledger reconciliation and idempotent payment retries, so every
  payment, credit and refund stays traceable.

Money is ``Decimal`` quantised to cents; floats are rejected outright.
"""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
PARTY_KINDS = ("customer", "supplier")
PAYMENT_METHODS = ("cash", "card", "bank_transfer", "check")
AGING_BUCKETS = ("current", "1_30", "31_60", "61_90", "over_90")


class FinanceError(ValueError):
    """Invalid finance input or a policy refusal with a stable reason."""


def money(value, field_name="amount", *, allow_zero=False, allow_negative=False):
    """Coerce Decimal/int/str to cents-quantised Decimal; reject floats."""
    if isinstance(value, bool) or isinstance(value, float) or value is None:
        raise FinanceError(f"invalid_{field_name}")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise FinanceError(f"invalid_{field_name}") from None
    if not amount.is_finite() or amount != amount.quantize(CENT):
        raise FinanceError(f"invalid_{field_name}")  # sub-cent / non-finite
    amount = amount.quantize(CENT)
    if amount < 0 and not allow_negative:
        raise FinanceError(f"invalid_{field_name}")
    if amount == 0 and not allow_zero and not allow_negative:
        raise FinanceError(f"invalid_{field_name}")
    return amount


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise FinanceError(f"invalid_{field_name}")
    return value.strip()


def _currency(value):
    code = _text(value, "currency", 3).upper()
    if len(code) != 3 or not code.isalpha():
        raise FinanceError("invalid_currency")
    return code


def _qty(value, field_name="quantity", *, allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise FinanceError(f"invalid_{field_name}")
    return value


def _date(value, field_name):
    if not isinstance(value, date):
        raise FinanceError(f"invalid_{field_name}")
    return value


def _check_boundary(company, currency, other_company, other_currency):
    if company != other_company:
        raise FinanceError("company_mismatch")
    if currency != other_currency:
        raise FinanceError("currency_mismatch")


# ------------------------------------------------------- shipment invoicing

@dataclass(frozen=True)
class ShipmentLine:
    sku: str
    ordered_quantity: int
    delivered_quantity: int
    unit_price: Decimal

    def __post_init__(self):
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        _qty(self.ordered_quantity, "ordered_quantity")
        _qty(self.delivered_quantity, "delivered_quantity", allow_zero=True)
        if self.delivered_quantity > self.ordered_quantity:
            raise FinanceError("delivered_exceeds_ordered")
        object.__setattr__(self, "unit_price",
                           money(self.unit_price, "unit_price", allow_zero=True))

    @property
    def billed_amount(self):
        return (self.unit_price * self.delivered_quantity).quantize(CENT)


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    shipment_id: str
    order_id: str
    customer_id: str
    company: str
    currency: str
    lines: tuple          # delivered lines only
    issued_on: date
    due_on: date
    allocated_amount: Decimal = ZERO
    # Stock already moved with the shipment; the invoice must not move it again.
    inventory_updating: bool = False

    def __post_init__(self):
        for field in ("invoice_id", "shipment_id", "order_id", "customer_id"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        object.__setattr__(self, "company", _text(self.company, "company", 64))
        object.__setattr__(self, "currency", _currency(self.currency))
        lines = tuple(self.lines or ())
        if not lines or not all(isinstance(line, ShipmentLine) for line in lines):
            raise FinanceError("invalid_lines")
        if any(line.delivered_quantity == 0 for line in lines):
            raise FinanceError("undelivered_line_on_invoice")
        object.__setattr__(self, "lines", lines)
        _date(self.issued_on, "issued_on")
        _date(self.due_on, "due_on")
        if self.due_on < self.issued_on:
            raise FinanceError("invalid_due_date")
        object.__setattr__(self, "allocated_amount",
                           money(self.allocated_amount, "allocated_amount",
                                 allow_zero=True))
        if self.allocated_amount > self.total:
            raise FinanceError("allocation_exceeds_invoice_total")
        if self.inventory_updating is not False:
            raise FinanceError("invoice_must_not_update_inventory")

    @property
    def total(self):
        return sum((line.billed_amount for line in self.lines), ZERO)

    @property
    def outstanding(self):
        return self.total - self.allocated_amount

    @property
    def status(self):
        if self.outstanding == 0:
            return "settled"
        return "partially_paid" if self.allocated_amount > 0 else "open"


def create_invoice_from_shipment(*, invoice_id, shipment_id, order_id, customer_id,
                                 company, currency, lines, issued_on, due_on,
                                 invoiced_shipment_ids=()):
    """One invoice per eligible shipment, billed on delivered quantity only."""
    if _text(shipment_id, "shipment_id", 64) in {
            str(s).strip() for s in invoiced_shipment_ids}:
        raise FinanceError("shipment_already_invoiced")
    lines = tuple(lines or ())
    if not lines or not all(isinstance(line, ShipmentLine) for line in lines):
        raise FinanceError("invalid_lines")
    delivered = tuple(line for line in lines if line.delivered_quantity > 0)
    if not delivered:
        raise FinanceError("no_delivered_quantity")
    return Invoice(invoice_id, shipment_id, order_id, customer_id, company,
                   currency, delivered, issued_on, due_on)


# ------------------------------------------------------ payments / advances

@dataclass(frozen=True)
class Payment:
    payment_id: str
    party_id: str
    party_kind: str       # customer | supplier
    company: str
    currency: str
    amount: Decimal
    method: str
    evidence_reference: str   # receipt / transfer / check evidence, always
    received_on: date
    recorded_by: str
    order_id: str | None = None        # set for order-linked advances
    idempotency_key: str | None = None

    def __post_init__(self):
        for field in ("payment_id", "party_id"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        if self.party_kind not in PARTY_KINDS:
            raise FinanceError("invalid_party_kind")
        object.__setattr__(self, "company", _text(self.company, "company", 64))
        object.__setattr__(self, "currency", _currency(self.currency))
        object.__setattr__(self, "amount", money(self.amount))
        if self.method not in PAYMENT_METHODS:
            raise FinanceError("invalid_payment_method")
        object.__setattr__(self, "evidence_reference",
                           _text(self.evidence_reference, "evidence_reference", 64))
        _date(self.received_on, "received_on")
        object.__setattr__(self, "recorded_by", _text(self.recorded_by, "recorded_by", 64))
        if self.order_id is not None:
            object.__setattr__(self, "order_id", _text(self.order_id, "order_id", 64))
        if self.idempotency_key is not None:
            object.__setattr__(self, "idempotency_key",
                               _text(self.idempotency_key, "idempotency_key", 64))


def register_payment(existing_payments, payment):
    """Idempotent retry: same key + same facts returns the original, no double.

    Returns ``(payment, created)``. Reusing a key for different money is a
    conflict, never a second posting.
    """
    if not isinstance(payment, Payment):
        raise FinanceError("invalid_payment")
    for existing in existing_payments or ():
        if payment.idempotency_key and \
                existing.idempotency_key == payment.idempotency_key:
            if (existing.party_id, existing.amount, existing.currency,
                    existing.company) != (payment.party_id, payment.amount,
                                          payment.currency, payment.company):
                raise FinanceError("idempotency_conflict")
            return existing, False
        if existing.payment_id == payment.payment_id:
            raise FinanceError("duplicate_payment_id")
    return payment, True


@dataclass(frozen=True)
class Advance:
    """Unapplied customer money, traceable to its order until disposed of."""

    advance_id: str
    customer_id: str
    order_id: str
    company: str
    currency: str
    amount: Decimal
    applied_amount: Decimal = ZERO
    refunded_amount: Decimal = ZERO
    retained_amount: Decimal = ZERO
    source_payment_id: str | None = None

    def __post_init__(self):
        for field in ("advance_id", "customer_id", "order_id"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        object.__setattr__(self, "company", _text(self.company, "company", 64))
        object.__setattr__(self, "currency", _currency(self.currency))
        object.__setattr__(self, "amount", money(self.amount))
        for field in ("applied_amount", "refunded_amount", "retained_amount"):
            object.__setattr__(self, field,
                               money(getattr(self, field), field, allow_zero=True))
        if self.applied_amount + self.refunded_amount + self.retained_amount \
                > self.amount:
            raise FinanceError("advance_over_disposed")
        if self.source_payment_id is not None:
            object.__setattr__(self, "source_payment_id",
                               _text(self.source_payment_id, "source_payment_id", 64))

    @property
    def available(self):
        return (self.amount - self.applied_amount - self.refunded_amount
                - self.retained_amount)


def record_advance(payment, *, advance_id):
    """An order-linked customer payment becomes a traceable advance."""
    if not isinstance(payment, Payment) or payment.party_kind != "customer" \
            or not payment.order_id:
        raise FinanceError("advance_requires_order_linked_customer_payment")
    return Advance(advance_id, payment.party_id, payment.order_id,
                   payment.company, payment.currency, payment.amount,
                   source_payment_id=payment.payment_id)


@dataclass(frozen=True)
class Allocation:
    payment_id: str
    invoice_id: str
    amount: Decimal


@dataclass(frozen=True)
class AllocationResult:
    invoices: tuple       # updated invoices, input order
    allocations: tuple    # tuple[Allocation, ...]
    unapplied_amount: Decimal  # preserved separately, never absorbed


def allocate_payment(payment, invoices, allocations):
    """Apply a payment per invoice; partial settlement is normal.

    ``allocations`` is a mapping invoice_id -> amount. Anything not allocated
    stays unapplied (advance/credit) and is reported, not dropped.
    """
    if not isinstance(payment, Payment):
        raise FinanceError("invalid_payment")
    invoices = tuple(invoices or ())
    if not invoices or not all(isinstance(i, Invoice) for i in invoices):
        raise FinanceError("invalid_invoices")
    by_id = {invoice.invoice_id: invoice for invoice in invoices}
    if len(by_id) != len(invoices):
        raise FinanceError("duplicate_invoice")
    if not isinstance(allocations, dict) or not allocations:
        raise FinanceError("invalid_allocations")
    total = ZERO
    updated = dict(by_id)
    made = []
    for invoice_id, raw_amount in allocations.items():
        invoice = by_id.get(invoice_id)
        if invoice is None:
            raise FinanceError("unknown_invoice")
        amount = money(raw_amount, "allocation_amount")
        if invoice.customer_id != payment.party_id or payment.party_kind != "customer":
            raise FinanceError("party_mismatch")
        _check_boundary(payment.company, payment.currency,
                        invoice.company, invoice.currency)
        if amount > invoice.outstanding:
            raise FinanceError("allocation_exceeds_outstanding")
        total += amount
        updated[invoice_id] = replace(
            invoice, allocated_amount=invoice.allocated_amount + amount)
        made.append(Allocation(payment.payment_id, invoice_id, amount))
    if total > payment.amount:
        raise FinanceError("allocations_exceed_payment")
    return AllocationResult(tuple(updated[i.invoice_id] for i in invoices),
                            tuple(made), payment.amount - total)


def apply_advance(advance, invoice, amount):
    """Settle (part of) an invoice from an order's advance; both sides move."""
    amount = money(amount, "applied_amount")
    if advance.customer_id != invoice.customer_id:
        raise FinanceError("party_mismatch")
    if advance.order_id != invoice.order_id:
        raise FinanceError("advance_order_mismatch")
    _check_boundary(advance.company, advance.currency,
                    invoice.company, invoice.currency)
    if amount > advance.available:
        raise FinanceError("amount_exceeds_available_advance")
    if amount > invoice.outstanding:
        raise FinanceError("allocation_exceeds_outstanding")
    return (replace(advance, applied_amount=advance.applied_amount + amount),
            replace(invoice, allocated_amount=invoice.allocated_amount + amount))


# ------------------------------------------- excess advance / refund control

@dataclass(frozen=True)
class ExcessAdvance:
    advance_id: str
    customer_id: str
    order_id: str
    amount: Decimal
    status: str = "awaiting_finance_disposition"  # | refunded | retained_credit


def excess_after_cancellation(advance, *, order_cancelled):
    """Unused advance on a cancelled order awaits Finance disposition."""
    if order_cancelled is not True:
        raise FinanceError("order_not_cancelled")
    if advance.available == 0:
        raise FinanceError("no_excess_advance")
    return ExcessAdvance(advance.advance_id, advance.customer_id,
                         advance.order_id, advance.available)


@dataclass(frozen=True)
class Disposition:
    excess: ExcessAdvance
    action: str            # refund | retain_credit
    amount: Decimal
    requested_by: str
    approved_by: str
    customer_consent_reference: str | None
    evidence_reference: str | None
    remaining_liability: Decimal = ZERO  # exactly one disposition, no duplicate


def dispose_excess(excess, *, action, requested_by, approved_by,
                   customer_consent=False, consent_reference=None,
                   evidence_reference=None):
    """Refund it or retain it as credit — once, approved, consent to retain."""
    if excess.status != "awaiting_finance_disposition":
        raise FinanceError("excess_already_disposed")
    if action not in ("refund", "retain_credit"):
        raise FinanceError("invalid_disposition_action")
    requested_by = _text(requested_by, "requested_by", 64)
    approved_by = _text(approved_by, "approved_by", 64)
    if approved_by == requested_by:
        raise FinanceError("independent_approval_required")
    consent_ref = None
    if action == "retain_credit":
        if customer_consent is not True or not (
                isinstance(consent_reference, str) and consent_reference.strip()):
            raise FinanceError("retention_requires_customer_consent")
        consent_ref = consent_reference.strip()
    evidence = None
    if action == "refund":
        evidence = _text(evidence_reference, "evidence_reference", 64)
    disposed = replace(excess, status="refunded" if action == "refund"
                       else "retained_credit")
    return Disposition(disposed, action, excess.amount, requested_by,
                       approved_by, consent_ref, evidence)


@dataclass(frozen=True)
class Refund:
    refund_id: str
    customer_id: str
    amount: Decimal
    available_credit: Decimal
    original_payment_id: str
    evidence_reference: str
    requested_by: str
    status: str = "pending"   # pending | approved | rejected
    approved_by: str | None = None

    def __post_init__(self):
        for field in ("refund_id", "customer_id", "original_payment_id"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        object.__setattr__(self, "amount", money(self.amount, "refund_amount"))
        object.__setattr__(self, "available_credit",
                           money(self.available_credit, "available_credit",
                                 allow_zero=True))
        if self.amount > self.available_credit:
            raise FinanceError("refund_exceeds_available_credit")
        object.__setattr__(self, "evidence_reference",
                           _text(self.evidence_reference, "evidence_reference", 64))
        object.__setattr__(self, "requested_by",
                           _text(self.requested_by, "requested_by", 64))
        if self.status not in ("pending", "approved", "rejected"):
            raise FinanceError("invalid_refund_status")


def approve_refund(refund, *, approved_by, approver_role):
    """Independent Finance-supervisor approval; self-approval never passes."""
    if refund.status != "pending":
        raise FinanceError("refund_not_pending")
    if approver_role != "finance_supervisor":
        raise FinanceError("finance_supervisor_required")
    approved_by = _text(approved_by, "approved_by", 64)
    if approved_by == refund.requested_by:
        raise FinanceError("independent_approval_required")
    return replace(refund, status="approved", approved_by=approved_by)


# ------------------------------------------------------------------- aging

@dataclass(frozen=True)
class AgingDocument:
    """Receivable/payable with dated settlements, for historical cutoffs."""

    document_id: str
    party_id: str
    party_kind: str
    issued_on: date
    due_on: date
    amount: Decimal
    settlements: tuple = ()   # tuple[(date, Decimal), ...]

    def __post_init__(self):
        object.__setattr__(self, "document_id",
                           _text(self.document_id, "document_id", 64))
        object.__setattr__(self, "party_id", _text(self.party_id, "party_id", 64))
        if self.party_kind not in PARTY_KINDS:
            raise FinanceError("invalid_party_kind")
        _date(self.issued_on, "issued_on")
        _date(self.due_on, "due_on")
        object.__setattr__(self, "amount", money(self.amount))
        settlements = []
        for settled_on, raw in self.settlements or ():
            _date(settled_on, "settled_on")
            settlements.append((settled_on, money(raw, "settlement_amount")))
        if sum((amt for _, amt in settlements), ZERO) > self.amount:
            raise FinanceError("settlements_exceed_document")
        object.__setattr__(self, "settlements", tuple(settlements))

    def outstanding_as_of(self, as_of):
        if self.issued_on > as_of:
            return ZERO
        settled = sum((amt for when, amt in self.settlements if when <= as_of), ZERO)
        return self.amount - settled


@dataclass(frozen=True)
class AgingReport:
    party_kind: str
    as_of: date
    buckets: dict          # bucket -> Decimal, all AGING_BUCKETS present
    total_outstanding: Decimal
    overdue_total: Decimal


def aging_report(documents, *, party_kind, as_of):
    """Buckets by days overdue at ``as_of``; later activity is invisible."""
    if party_kind not in PARTY_KINDS:
        raise FinanceError("invalid_party_kind")
    _date(as_of, "as_of")
    buckets = {bucket: ZERO for bucket in AGING_BUCKETS}
    for document in documents or ():
        if not isinstance(document, AgingDocument) \
                or document.party_kind != party_kind:
            continue
        outstanding = document.outstanding_as_of(as_of)
        if outstanding == 0:
            continue
        days = (as_of - document.due_on).days
        bucket = ("current" if days <= 0 else "1_30" if days <= 30 else
                  "31_60" if days <= 60 else "61_90" if days <= 90 else "over_90")
        buckets[bucket] += outstanding
    total = sum(buckets.values(), ZERO)
    return AgingReport(party_kind, as_of, buckets, total,
                       total - buckets["current"])


# ---------------------------------------------- checks / unmatched transfers

@dataclass(frozen=True)
class BankItem:
    item_id: str
    kind: str              # check | transfer
    amount: Decimal
    reference: str
    status: str = "received"   # received | cleared | rejected | unmatched
    matched_payment_id: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "item_id", _text(self.item_id, "item_id", 64))
        if self.kind not in ("check", "transfer"):
            raise FinanceError("invalid_bank_item_kind")
        object.__setattr__(self, "amount", money(self.amount))
        object.__setattr__(self, "reference", _text(self.reference, "reference", 64))
        if self.status not in ("received", "cleared", "rejected", "unmatched"):
            raise FinanceError("invalid_bank_item_status")
        if self.status == "cleared" and not self.matched_payment_id:
            raise FinanceError("cleared_item_requires_match")


@dataclass(frozen=True)
class CollectionExceptions:
    rejected_checks: tuple
    unmatched_transfers: tuple
    cleared: tuple

    @property
    def exception_total(self):
        return sum((i.amount for i in
                    self.rejected_checks + self.unmatched_transfers), ZERO)


def identify_collection_exceptions(items):
    """Rejected checks / unmatched transfers are named, not buried in totals."""
    items = tuple(items or ())
    if not all(isinstance(item, BankItem) for item in items):
        raise FinanceError("invalid_bank_items")
    return CollectionExceptions(
        rejected_checks=tuple(i for i in items
                              if i.kind == "check" and i.status == "rejected"),
        unmatched_transfers=tuple(
            i for i in items if i.kind == "transfer"
            and (i.status == "unmatched" or not i.matched_payment_id)),
        cleared=tuple(i for i in items if i.status == "cleared"))


# ------------------------------------------- corrections / profit / recon

@dataclass(frozen=True)
class CorrectionDocument:
    """Historical fix as a new document; the original is never edited."""

    correction_id: str
    original_document_id: str
    amount_delta: Decimal   # signed
    reason: str
    issued_on: date
    recorded_by: str

    def __post_init__(self):
        for field in ("correction_id", "original_document_id", "recorded_by"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        delta = money(self.amount_delta, "amount_delta", allow_negative=True)
        if delta == 0:
            raise FinanceError("invalid_amount_delta")
        object.__setattr__(self, "amount_delta", delta)
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        _date(self.issued_on, "issued_on")


def corrected_total(original_amount, corrections, *, original_document_id, as_of):
    """Reproducible as-of total: corrections after the cutoff do not apply."""
    total = money(original_amount, "original_amount", allow_zero=True)
    _date(as_of, "as_of")
    for correction in corrections or ():
        if correction.original_document_id == original_document_id \
                and correction.issued_on <= as_of:
            total += correction.amount_delta
    return total


@dataclass(frozen=True)
class ProfitResult:
    revenue: Decimal
    cogs: Decimal
    freight: Decimal
    gross_profit: Decimal
    contribution: Decimal          # gross profit after freight
    contribution_margin_percent: Decimal | None  # None when revenue is zero


def profitability(*, revenue, cogs, freight_charges=(), as_of=None):
    """Gross profit and contribution after freight (delayed charges by date).

    ``freight_charges`` items are Decimals, or ``(date, Decimal)`` pairs; with
    ``as_of`` set, charges dated after the cutoff are excluded.
    """
    revenue = money(revenue, "revenue", allow_zero=True)
    cogs = money(cogs, "cogs", allow_zero=True)
    freight = ZERO
    for charge in freight_charges or ():
        if isinstance(charge, tuple):
            charged_on, raw = charge
            _date(charged_on, "charged_on")
            if as_of is not None and charged_on > as_of:
                continue
            freight += money(raw, "freight", allow_zero=True)
        else:
            freight += money(charge, "freight", allow_zero=True)
    gross = revenue - cogs
    contribution = gross - freight
    margin = None if revenue == 0 else (
        contribution / revenue * Decimal("100")).quantize(CENT)
    return ProfitResult(revenue, cogs, freight, gross, contribution, margin)


@dataclass(frozen=True)
class Reconciliation:
    ledger_total: Decimal
    subledger_total: Decimal
    difference: Decimal    # ledger - subledger, exact to the cent
    balanced: bool
    unmatched_references: tuple


def reconcile_ledger(*, ledger_total, subledger_amounts, unmatched_references=()):
    """Exact reconciliation: any cent of difference is reported, not rounded."""
    ledger_total = money(ledger_total, "ledger_total",
                         allow_zero=True, allow_negative=True)
    subledger_total = sum(
        (money(amount, "subledger_amount", allow_zero=True, allow_negative=True)
         for amount in subledger_amounts or ()), ZERO)
    difference = ledger_total - subledger_total
    unmatched = tuple(_text(ref, "reference", 64)
                      for ref in unmatched_references or ())
    return Reconciliation(ledger_total, subledger_total, difference,
                          difference == 0 and not unmatched, unmatched)


@dataclass(frozen=True)
class AuditEntry:
    """Traceability anchor for every payment, credit and refund."""

    entry_id: str
    kind: str              # payment | credit | refund | disposition
    reference_id: str
    amount: Decimal
    actor: str
    evidence_reference: str
    recorded_on: date

    def __post_init__(self):
        for field in ("entry_id", "reference_id", "actor", "evidence_reference"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        if self.kind not in ("payment", "credit", "refund", "disposition"):
            raise FinanceError("invalid_audit_kind")
        object.__setattr__(self, "amount", money(self.amount))
        _date(self.recorded_on, "recorded_on")
