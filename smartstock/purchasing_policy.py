"""SS-03 (#39) purchasing, supplier agreements and invoice matching policy.

Pure, fail-closed decisions with no Frappe dependency. Existing supplier /
landed-cost modules keep persistence and ERPNext posting; this module owns
the arithmetic callers must not re-derive:

- supplier quote comparison on landed cost (price + freight), lead time and
  warranty, and purchase approval thresholds,
- partial deliveries with visible outstanding quantities, price amendments
  applied only to outstanding units, closing undelivered balances,
- exact invoice-to-receipt-line matching: units cannot be billed twice,
  duplicate supplier invoice references and overbilling are rejected, and
  price discrepancies have zero automatic tolerance and need independent
  approval,
- partial supplier payments with a balance per invoice,
- freight allocation by quantity, value or explicit amounts, exact to the
  cent (largest remainder), including the late adjustment after dispatch,
- price-only credits kept separate from physical returns so a return after
  a price credit never duplicates the credit.

Mandatory acceptance example (#39): receive 6 @ 100 and 4 @ 110, invoices
600 and 440, allocate 60 freight by quantity -> inventory values 636 and
464 (total 1,100); pay 200 against the first invoice -> balances 400 / 440.
"""

from dataclasses import dataclass


class PurchasingError(ValueError):
    """Invalid purchasing input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise PurchasingError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity", allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise PurchasingError(f"invalid_{field_name}")
    return value


def _cents(value, field_name="amount", allow_zero=True):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise PurchasingError(f"invalid_{field_name}")
    return value


@dataclass(frozen=True)
class SupplierQuote:
    supplier_id: str
    unit_price_cents: int
    quantity: int
    lead_days: int
    freight_cents: int = 0
    warranty_months: int = 0

    def __post_init__(self):
        object.__setattr__(self, "supplier_id", _text(self.supplier_id, "supplier_id", 64))
        _cents(self.unit_price_cents, "unit_price")
        _qty(self.quantity)
        _qty(self.lead_days, "lead_days", allow_zero=True)
        _cents(self.freight_cents, "freight")
        _qty(self.warranty_months, "warranty_months", allow_zero=True)

    @property
    def goods_cents(self):
        return self.unit_price_cents * self.quantity

    @property
    def landed_total_cents(self):
        return self.goods_cents + self.freight_cents

    @property
    def landed_unit_cents(self):
        return self.landed_total_cents / self.quantity


def compare_quotes(quotes):
    """Rank by landed total, then lead time, then longer warranty first."""
    quotes = tuple(quotes)
    if not quotes or len({q.quantity for q in quotes}) != 1:
        raise PurchasingError("quotes_must_share_quantity")
    return tuple(sorted(quotes, key=lambda q: (
        q.landed_total_cents, q.lead_days, -q.warranty_months, q.supplier_id)))


@dataclass(frozen=True)
class ApprovalDecision:
    approval_required: bool
    allowed: bool
    reason: str


def purchase_approval(total_cents, threshold_cents, *, requester, approver=None):
    """High-value commitments need review; nobody approves their own order."""
    _cents(total_cents, "total")
    _cents(threshold_cents, "threshold")
    requester = _text(requester, "requester")
    if total_cents <= threshold_cents:
        return ApprovalDecision(False, True, "within_threshold")
    if approver is None:
        return ApprovalDecision(True, False, "approval_required")
    if _text(approver, "approver") == requester:
        return ApprovalDecision(True, False, "self_approval_forbidden")
    return ApprovalDecision(True, True, "approved_independently")


def price_discrepancy(agreed_unit_cents, invoiced_unit_cents, *, requester, approver=None):
    """Zero automatic tolerance: any difference needs independent approval."""
    _cents(agreed_unit_cents, "agreed_price")
    _cents(invoiced_unit_cents, "invoiced_price")
    if agreed_unit_cents == invoiced_unit_cents:
        return ApprovalDecision(False, True, "price_matches_agreement")
    return purchase_approval(1, 0, requester=requester, approver=approver)


@dataclass(frozen=True)
class OrderLine:
    line_id: str
    sku: str
    ordered_qty: int
    unit_price_cents: int

    def __post_init__(self):
        object.__setattr__(self, "line_id", _text(self.line_id, "line_id", 64))
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        _qty(self.ordered_qty, "ordered_qty")
        _cents(self.unit_price_cents, "unit_price")


@dataclass(frozen=True)
class ReceiptLine:
    receipt_line_id: str
    order_line_id: str
    quantity: int
    unit_price_cents: int  # receipt-specific rate, preserved as received

    def __post_init__(self):
        object.__setattr__(self, "receipt_line_id", _text(self.receipt_line_id, "receipt_line_id", 64))
        object.__setattr__(self, "order_line_id", _text(self.order_line_id, "order_line_id", 64))
        _qty(self.quantity)
        _cents(self.unit_price_cents, "unit_price")

    @property
    def value_cents(self):
        return self.quantity * self.unit_price_cents


@dataclass(frozen=True)
class DeliveryState:
    ordered_qty: int
    received_qty: int
    outstanding_qty: int
    over_received_qty: int
    status: str  # open | partially_received | fully_received | over_received | closed


def delivery_state(order_line, receipts, *, closed_qty=0):
    received = sum(r.quantity for r in receipts if r.order_line_id == order_line.line_id)
    _qty(closed_qty, "closed_qty", allow_zero=True)
    outstanding = max(order_line.ordered_qty - received - closed_qty, 0)
    over = max(received + closed_qty - order_line.ordered_qty, 0)
    if over:
        status = "over_received"
    elif outstanding == 0 and closed_qty:
        status = "closed"
    elif outstanding == 0:
        status = "fully_received"
    elif received:
        status = "partially_received"
    else:
        status = "open"
    return DeliveryState(order_line.ordered_qty, received, outstanding, over, status)


def close_undelivered(order_line, receipts):
    """Close the abandoned balance; received quantities are never rewritten."""
    state = delivery_state(order_line, receipts)
    if state.over_received_qty:
        raise PurchasingError("cannot_close_over_received")
    return delivery_state(order_line, receipts, closed_qty=state.outstanding_qty)


@dataclass(frozen=True)
class AmendedValuation:
    received_qty: int
    received_value_cents: int  # earlier receipts keep their agreed values
    outstanding_qty: int
    outstanding_value_cents: int  # amended price applies only here
    total_cents: int


def amend_price(order_line, receipts, new_unit_price_cents):
    _cents(new_unit_price_cents, "new_unit_price")
    mine = [r for r in receipts if r.order_line_id == order_line.line_id]
    state = delivery_state(order_line, mine)
    if state.over_received_qty:
        raise PurchasingError("cannot_amend_over_received")
    received_value = sum(r.value_cents for r in mine)
    outstanding_value = state.outstanding_qty * new_unit_price_cents
    return AmendedValuation(state.received_qty, received_value,
                            state.outstanding_qty, outstanding_value,
                            received_value + outstanding_value)


@dataclass(frozen=True)
class InvoiceLine:
    invoice_ref: str
    receipt_line_id: str
    quantity: int
    unit_price_cents: int

    def __post_init__(self):
        object.__setattr__(self, "invoice_ref", _text(self.invoice_ref, "invoice_ref", 64))
        object.__setattr__(self, "receipt_line_id",
                           _text(self.receipt_line_id, "receipt_line_id", 64))
        _qty(self.quantity)
        _cents(self.unit_price_cents, "unit_price")

    @property
    def value_cents(self):
        return self.quantity * self.unit_price_cents


@dataclass(frozen=True)
class MatchResult:
    invoice_totals: dict  # invoice_ref -> cents
    billed_by_receipt_line: dict  # receipt_line_id -> billed quantity
    unbilled_by_receipt_line: dict
    total_cents: int


def match_invoices(receipt_lines, invoice_lines, *, supplier_id,
                   known_invoice_refs=()):
    """Exact receipt-line matching across multiple invoices / partial qtys.

    Rejects unknown receipt lines, cumulative billing beyond the received
    quantity (no unit billed twice), any price differing from the receipt
    rate (zero tolerance), and duplicate supplier invoice references.
    """
    _text(supplier_id, "supplier_id", 64)
    receipts = {}
    for line in receipt_lines:
        if line.receipt_line_id in receipts:
            raise PurchasingError("duplicate_receipt_line")
        receipts[line.receipt_line_id] = line
    known = {_text(r, "invoice_ref", 64) for r in known_invoice_refs}
    totals, billed = {}, {}
    for line in invoice_lines:
        if line.invoice_ref in known:
            raise PurchasingError("duplicate_supplier_invoice_reference")
        receipt = receipts.get(line.receipt_line_id)
        if receipt is None:
            raise PurchasingError("unknown_receipt_line")
        if line.unit_price_cents != receipt.unit_price_cents:
            raise PurchasingError("invoice_price_discrepancy")
        billed[line.receipt_line_id] = billed.get(line.receipt_line_id, 0) + line.quantity
        if billed[line.receipt_line_id] > receipt.quantity:
            raise PurchasingError("overbilling_receipt_line")
        totals[line.invoice_ref] = totals.get(line.invoice_ref, 0) + line.value_cents
    unbilled = {rid: r.quantity - billed.get(rid, 0) for rid, r in receipts.items()}
    return MatchResult(totals, billed, unbilled, sum(totals.values()))


def apply_payments(invoice_totals, payments):
    """Partial payments; each invoice keeps its own outstanding balance."""
    balances = {}
    for ref, total in invoice_totals.items():
        balances[_text(ref, "invoice_ref", 64)] = _cents(total, "invoice_total")
    for ref, amount in payments:
        ref = _text(ref, "invoice_ref", 64)
        _cents(amount, "payment", allow_zero=False)
        if ref not in balances:
            raise PurchasingError("payment_for_unknown_invoice")
        if amount > balances[ref]:
            raise PurchasingError("overpayment")
        balances[ref] -= amount
    return balances


def allocate_freight(receipt_lines, freight_cents, *, method="quantity",
                     explicit=None):
    """Allocate eligible freight exact to the cent (largest remainder).

    Returns {receipt_line_id: allocated_cents}; the parts always sum to
    ``freight_cents``. Methods: by quantity, by value, or explicit amounts
    (which must already sum to the freight).
    """
    _cents(freight_cents, "freight")
    lines = tuple(receipt_lines)
    if not lines:
        raise PurchasingError("no_receipt_lines")
    ids = [line.receipt_line_id for line in lines]
    if len(set(ids)) != len(ids):
        raise PurchasingError("duplicate_receipt_line")
    if method == "explicit":
        explicit = dict(explicit or {})
        if set(explicit) != set(ids) or any(
                type(v) is not int or v < 0 for v in explicit.values()):
            raise PurchasingError("invalid_explicit_allocation")
        if sum(explicit.values()) != freight_cents:
            raise PurchasingError("explicit_allocation_must_sum_to_freight")
        return explicit
    if method == "quantity":
        weights = {line.receipt_line_id: line.quantity for line in lines}
    elif method == "value":
        weights = {line.receipt_line_id: line.value_cents for line in lines}
    else:
        raise PurchasingError("invalid_allocation_method")
    total_weight = sum(weights.values())
    if total_weight == 0:
        raise PurchasingError("zero_allocation_weight")
    shares, remainders = {}, []
    for line in lines:
        exact = freight_cents * weights[line.receipt_line_id]
        shares[line.receipt_line_id] = exact // total_weight
        remainders.append((exact % total_weight, line.receipt_line_id))
    leftover = freight_cents - sum(shares.values())
    for _remainder, rid in sorted(remainders, reverse=True)[:leftover]:
        shares[rid] += 1
    return shares


def inventory_values(receipt_lines, allocations):
    """Goods value + allocated freight per receipt line."""
    return {line.receipt_line_id: line.value_cents + allocations[line.receipt_line_id]
            for line in receipt_lines}


@dataclass(frozen=True)
class LateAdjustment:
    inventory_adjustment_cents: int  # stays with units still in stock
    dispatched_adjustment_cents: int  # reconciles cost of units already gone


def late_freight_adjustment(allocation_cents, *, total_qty, dispatched_qty):
    """Split a late freight allocation after some units were dispatched."""
    _cents(allocation_cents, "allocation")
    _qty(total_qty, "total_qty")
    _qty(dispatched_qty, "dispatched_qty", allow_zero=True)
    if dispatched_qty > total_qty:
        raise PurchasingError("dispatched_exceeds_received")
    dispatched = allocation_cents * dispatched_qty // total_qty
    return LateAdjustment(allocation_cents - dispatched, dispatched)


@dataclass(frozen=True)
class CreditOutcome:
    credit_cents: int  # additional credit granted by this event
    quantity_returned: int  # physical units leaving stock (0 for price-only)
    duplicate_credit_prevented: bool


class SupplierCreditRegister:
    """Price-only credits stay separate from physical returns (no double credit)."""

    def __init__(self):
        self._price_credited_units = {}  # receipt_line_id -> units already credited
        self._returned_units = {}

    def price_only_credit(self, receipt_line, units, credit_unit_cents):
        """Credit without moving stock; quantities remain accurate."""
        _qty(units, "units")
        _cents(credit_unit_cents, "credit_unit_price")
        rid = receipt_line.receipt_line_id
        already = self._price_credited_units.get(rid, 0) + self._returned_units.get(rid, 0)
        if already + units > receipt_line.quantity:
            raise PurchasingError("credit_exceeds_received")
        self._price_credited_units[rid] = self._price_credited_units.get(rid, 0) + units
        return CreditOutcome(units * credit_unit_cents, 0, False)

    def physical_return(self, receipt_line, units):
        """Return defective goods; units already price-credited earn no new credit."""
        _qty(units, "units")
        rid = receipt_line.receipt_line_id
        returned = self._returned_units.get(rid, 0)
        if returned + units > receipt_line.quantity:
            raise PurchasingError("return_exceeds_received")
        already_credited = min(self._price_credited_units.get(rid, 0), units)
        creditable = units - already_credited
        self._price_credited_units[rid] = (
            self._price_credited_units.get(rid, 0) - already_credited)
        self._returned_units[rid] = returned + units
        return CreditOutcome(creditable * receipt_line.unit_price_cents, units,
                             already_credited > 0)
