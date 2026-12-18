"""SS-13 (#49) point of sale, checkout and cashier shifts policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``sales_policy`` pattern. Persistence / terminal hardware live elsewhere; this
module answers the checkout questions callers must not re-derive:

- a register bound to company, branch, warehouse and authorized operators;
  a shift opens only for an authorized cashier with a counted float;
- barcode-driven entry against a catalog, unknown barcodes rejected;
- a general walk-in customer, with identification required for credit,
  delivery, named billing and person-linked services;
- suspended baskets that resume intact, and offline activity kept as
  recoverable drafts (never finalized offline);
- cash and externally confirmed card tenders, mixed tender included, change
  from cash only, terminal references unique and no card details stored;
- rejected tenders leave the sale recoverable; uncertain outcomes block
  completion until investigated, so a customer is never charged twice;
- controlled voids/refunds (supervisor, never the cashier alone), paid-in /
  paid-out drawer movements, receipt reprinting without repeating the sale;
- independent payment / stock / invoice / fiscal / printing states;
- daily reconciliation: counted cash vs expected cash, any variance routed
  for attributed review, terminal payments reconciled separately with
  settlement delay and fees visible.

Money is ``Decimal`` quantised to cents; floats are rejected outright.
"""

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
IDENTIFICATION_PURPOSES = ("credit", "delivery", "named_billing",
                           "person_linked_service")
TENDER_METHODS = ("cash", "card")
TENDER_STATUSES = ("confirmed", "rejected", "uncertain")


class PosError(ValueError):
    """Invalid POS input or a policy refusal with a stable reason."""


def money(value, field_name="amount", *, allow_zero=False, allow_negative=False):
    if isinstance(value, bool) or isinstance(value, float) or value is None:
        raise PosError(f"invalid_{field_name}")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise PosError(f"invalid_{field_name}") from None
    if not amount.is_finite() or amount != amount.quantize(CENT):
        raise PosError(f"invalid_{field_name}")
    amount = amount.quantize(CENT)
    if amount < 0 and not allow_negative:
        raise PosError(f"invalid_{field_name}")
    if amount == 0 and not allow_zero and not allow_negative:
        raise PosError(f"invalid_{field_name}")
    return amount


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise PosError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity"):
    if type(value) is not int or value < 1:
        raise PosError(f"invalid_{field_name}")
    return value


# ------------------------------------------------------------ register/shift

@dataclass(frozen=True)
class Register:
    register_id: str
    company: str
    branch: str
    warehouse: str
    authorized_operators: tuple

    def __post_init__(self):
        for field in ("register_id", "company", "branch", "warehouse"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        operators = tuple(_text(op, "operator", 64)
                          for op in self.authorized_operators or ())
        if not operators or len(set(operators)) != len(operators):
            raise PosError("invalid_authorized_operators")
        object.__setattr__(self, "authorized_operators", operators)

    def require_authorized(self, operator):
        if _text(operator, "operator", 64) not in self.authorized_operators:
            raise PosError("operator_not_authorized")
        return operator.strip()


@dataclass(frozen=True)
class CashMovement:
    movement_id: str
    kind: str              # paid_in | paid_out
    amount: Decimal
    reason: str
    recorded_by: str

    def __post_init__(self):
        object.__setattr__(self, "movement_id",
                           _text(self.movement_id, "movement_id", 64))
        if self.kind not in ("paid_in", "paid_out"):
            raise PosError("invalid_cash_movement_kind")
        object.__setattr__(self, "amount", money(self.amount, "movement_amount"))
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        object.__setattr__(self, "recorded_by",
                           _text(self.recorded_by, "recorded_by", 64))


@dataclass(frozen=True)
class Shift:
    shift_id: str
    register_id: str
    cashier: str
    opening_float: Decimal    # counted, not assumed
    status: str = "open"      # open | closed
    movements: tuple = ()

    def __post_init__(self):
        for field in ("shift_id", "register_id", "cashier"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        object.__setattr__(self, "opening_float",
                           money(self.opening_float, "opening_float",
                                 allow_zero=True))
        if self.status not in ("open", "closed"):
            raise PosError("invalid_shift_status")
        movements = tuple(self.movements or ())
        if not all(isinstance(m, CashMovement) for m in movements):
            raise PosError("invalid_movements")
        object.__setattr__(self, "movements", movements)

    @property
    def paid_in_total(self):
        return sum((m.amount for m in self.movements if m.kind == "paid_in"), ZERO)

    @property
    def paid_out_total(self):
        return sum((m.amount for m in self.movements if m.kind == "paid_out"), ZERO)


def open_shift(register, *, shift_id, cashier, counted_float):
    register.require_authorized(cashier)
    return Shift(shift_id, register.register_id, cashier.strip(), counted_float)


def record_cash_movement(shift, movement):
    if shift.status != "open":
        raise PosError("shift_not_open")
    if any(m.movement_id == movement.movement_id for m in shift.movements):
        raise PosError("duplicate_cash_movement")
    return replace(shift, movements=shift.movements + (movement,))


# ------------------------------------------------------------------- basket

@dataclass(frozen=True)
class CatalogItem:
    barcode: str
    sku: str
    unit_price: Decimal

    def __post_init__(self):
        object.__setattr__(self, "barcode", _text(self.barcode, "barcode", 64))
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        object.__setattr__(self, "unit_price",
                           money(self.unit_price, "unit_price", allow_zero=True))


@dataclass(frozen=True)
class BasketLine:
    barcode: str
    sku: str
    quantity: int
    unit_price: Decimal

    def __post_init__(self):
        object.__setattr__(self, "barcode", _text(self.barcode, "barcode", 64))
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        _qty(self.quantity)
        object.__setattr__(self, "unit_price",
                           money(self.unit_price, "unit_price", allow_zero=True))

    @property
    def total(self):
        return (self.unit_price * self.quantity).quantize(CENT)


@dataclass(frozen=True)
class Tender:
    tender_id: str
    method: str            # cash | card
    amount: Decimal
    status: str = "confirmed"   # confirmed | rejected | uncertain
    # Externally confirmed standalone-terminal reference; never card details.
    terminal_reference: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "tender_id", _text(self.tender_id, "tender_id", 64))
        if self.method not in TENDER_METHODS:
            raise PosError("invalid_tender_method")
        object.__setattr__(self, "amount", money(self.amount, "tender_amount"))
        if self.status not in TENDER_STATUSES:
            raise PosError("invalid_tender_status")
        if self.method == "card":
            object.__setattr__(self, "terminal_reference",
                               _text(self.terminal_reference,
                                     "terminal_reference", 64))
        elif self.terminal_reference is not None:
            raise PosError("cash_tender_has_no_terminal_reference")


@dataclass(frozen=True)
class Basket:
    basket_id: str
    shift_id: str
    cashier: str
    lines: tuple = ()
    tenders: tuple = ()
    customer_kind: str = "walk_in"   # walk_in | identified
    customer_id: str | None = None
    status: str = "open"  # open | suspended | offline_draft | completed | voided
    version: int = 1      # optimistic concurrency guard
    # Independent states: one failing never silently rewrites the others.
    payment_status: str = "unpaid"     # unpaid|partial|paid|uncertain|rejected
    stock_status: str = "pending"      # pending | dispatched
    invoice_status: str = "pending"    # pending | issued
    fiscal_status: str = "pending"     # pending | signed
    print_status: str = "pending"      # pending | printed | print_failed

    def __post_init__(self):
        for field in ("basket_id", "shift_id", "cashier"):
            object.__setattr__(self, field, _text(getattr(self, field), field, 64))
        lines = tuple(self.lines or ())
        tenders = tuple(self.tenders or ())
        if not all(isinstance(line, BasketLine) for line in lines):
            raise PosError("invalid_lines")
        if not all(isinstance(tender, Tender) for tender in tenders):
            raise PosError("invalid_tenders")
        object.__setattr__(self, "lines", lines)
        object.__setattr__(self, "tenders", tenders)
        if self.customer_kind not in ("walk_in", "identified"):
            raise PosError("invalid_customer_kind")
        if self.customer_kind == "identified":
            object.__setattr__(self, "customer_id",
                               _text(self.customer_id, "customer_id", 64))
        elif self.customer_id is not None:
            raise PosError("walk_in_customer_has_no_id")
        if self.status not in ("open", "suspended", "offline_draft",
                               "completed", "voided"):
            raise PosError("invalid_basket_status")
        _qty(self.version, "version")

    @property
    def total(self):
        return sum((line.total for line in self.lines), ZERO)

    @property
    def confirmed_tender_total(self):
        return sum((t.amount for t in self.tenders if t.status == "confirmed"),
                   ZERO)

    @property
    def amount_due(self):
        return max(self.total - self.confirmed_tender_total, ZERO)

    @property
    def change_due(self):
        return max(self.confirmed_tender_total - self.total, ZERO)

    @property
    def has_uncertain_tender(self):
        return any(t.status == "uncertain" for t in self.tenders)


def _mutable(basket, *, operator=None, expected_version=None):
    if basket.status != "open":
        raise PosError("basket_not_open")
    if operator is not None and _text(operator, "operator", 64) != basket.cashier:
        raise PosError("basket_owned_by_another_cashier")
    if expected_version is not None and expected_version != basket.version:
        raise PosError("concurrent_modification")
    return basket


def _bump(basket, **changes):
    return replace(basket, version=basket.version + 1, **changes)


def _payment_status(basket):
    if basket.has_uncertain_tender:
        return "uncertain"
    if basket.total > 0 and basket.confirmed_tender_total >= basket.total:
        return "paid"
    if basket.confirmed_tender_total > 0:
        return "partial"
    if any(t.status == "rejected" for t in basket.tenders):
        return "rejected"
    return "unpaid"


def add_by_barcode(basket, *, barcode, catalog, quantity=1, operator=None,
                   expected_version=None, register=None):
    """Rapid barcode entry; scanning the same item increments its line."""
    _mutable(basket, operator=operator, expected_version=expected_version)
    if register is not None:
        register.require_authorized(basket.cashier)  # revoked mid-shift stops here
    _qty(quantity)
    item = (catalog or {}).get(_text(barcode, "barcode", 64))
    if not isinstance(item, CatalogItem):
        raise PosError("unknown_barcode")
    lines, merged = [], False
    for line in basket.lines:
        if line.barcode == item.barcode and line.unit_price == item.unit_price:
            lines.append(replace(line, quantity=line.quantity + quantity))
            merged = True
        else:
            lines.append(line)
    if not merged:
        lines.append(BasketLine(item.barcode, item.sku, quantity, item.unit_price))
    return _bump(basket, lines=tuple(lines))


def identify_customer(basket, *, customer_id):
    _mutable(basket)
    return _bump(basket, customer_kind="identified",
                 customer_id=_text(customer_id, "customer_id", 64))


def require_customer_for(basket, purpose):
    """Walk-in is fine for anonymous retail, not for these purposes."""
    if purpose not in IDENTIFICATION_PURPOSES:
        raise PosError("invalid_identification_purpose")
    if basket.customer_kind != "identified":
        raise PosError("identified_customer_required")
    return basket


def suspend_basket(basket, *, offline=False):
    """Interrupted transaction parked intact; offline stays a draft only."""
    _mutable(basket)
    if not basket.lines:
        raise PosError("cannot_suspend_empty_basket")
    if basket.has_uncertain_tender:
        raise PosError("uncertain_payment_requires_investigation")
    return _bump(basket, status="offline_draft" if offline else "suspended")


def resume_basket(basket, *, operator):
    if basket.status not in ("suspended", "offline_draft"):
        raise PosError("basket_not_suspended")
    if _text(operator, "operator", 64) != basket.cashier:
        raise PosError("basket_owned_by_another_cashier")
    return _bump(basket, status="open")


# ------------------------------------------------------------------ tenders

def apply_tender(basket, tender, *, existing_terminal_references=(),
                 operator=None, expected_version=None):
    """Cash/card, mixed tender allowed; change comes from cash only.

    A rejected tender is recorded but counts for nothing and the basket stays
    open/recoverable. An uncertain card outcome blocks further tendering and
    completion until investigated — retrying blind could double-charge.
    """
    _mutable(basket, operator=operator, expected_version=expected_version)
    if not basket.lines:
        raise PosError("cannot_tender_empty_basket")
    if basket.has_uncertain_tender:
        raise PosError("uncertain_payment_requires_investigation")
    if not isinstance(tender, Tender):
        raise PosError("invalid_tender")
    if any(t.tender_id == tender.tender_id for t in basket.tenders):
        raise PosError("duplicate_tender")
    if tender.method == "card":
        seen = {str(ref).strip() for ref in existing_terminal_references}
        seen |= {t.terminal_reference for t in basket.tenders
                 if t.terminal_reference}
        if tender.terminal_reference in seen:
            raise PosError("duplicate_terminal_reference")
    if tender.status == "confirmed":
        if basket.amount_due == 0:
            raise PosError("basket_already_paid")
        # Card is exact-or-less (no cash-back); only cash may overpay.
        if tender.method == "card" and tender.amount > basket.amount_due:
            raise PosError("card_tender_exceeds_amount_due")
    updated = _bump(basket, tenders=basket.tenders + (tender,))
    return replace(updated, payment_status=_payment_status(updated))


def resolve_uncertain_tender(basket, *, terminal_reference, outcome,
                             investigated_by):
    """Investigation outcome decides; the tender is never silently retried."""
    if outcome not in ("confirmed", "rejected"):
        raise PosError("invalid_investigation_outcome")
    _text(investigated_by, "investigated_by", 64)
    if basket.status != "open":
        raise PosError("basket_not_open")
    tenders, found = [], False
    for tender in basket.tenders:
        if tender.status == "uncertain" \
                and tender.terminal_reference == terminal_reference:
            tenders.append(replace(tender, status=outcome))
            found = True
        else:
            tenders.append(tender)
    if not found:
        raise PosError("uncertain_tender_not_found")
    updated = _bump(basket, tenders=tuple(tenders))
    if outcome == "confirmed" and updated.confirmed_tender_total > updated.total:
        raise PosError("confirmed_tender_exceeds_total")
    return replace(updated, payment_status=_payment_status(updated))


@dataclass(frozen=True)
class CompletedSale:
    basket: Basket
    total: Decimal
    change_due: Decimal
    cash_tendered: Decimal
    card_tendered: Decimal
    reprint_count: int = 0


def complete_checkout(basket, *, purpose=None, register=None):
    """Finalize only a fully, certainly paid open basket (never offline)."""
    if basket.status == "offline_draft":
        raise PosError("offline_draft_cannot_be_finalized")
    _mutable(basket)
    if register is not None:
        register.require_authorized(basket.cashier)
    if purpose is not None:
        require_customer_for(basket, purpose)
    if not basket.lines:
        raise PosError("cannot_complete_empty_basket")
    if basket.has_uncertain_tender:
        raise PosError("uncertain_payment_requires_investigation")
    if basket.confirmed_tender_total < basket.total:
        raise PosError("insufficient_tender")
    completed = _bump(basket, status="completed", payment_status="paid")
    cash = sum((t.amount for t in basket.tenders
                if t.status == "confirmed" and t.method == "cash"), ZERO)
    card = sum((t.amount for t in basket.tenders
                if t.status == "confirmed" and t.method == "card"), ZERO)
    return CompletedSale(completed, basket.total, basket.change_due, cash, card)


def mark_print_result(sale, *, printed):
    """Printer failure changes print state only — the sale stands."""
    status = "printed" if printed else "print_failed"
    return replace(sale, basket=replace(sale.basket, print_status=status))


def reprint_receipt(sale):
    """Reprinting repeats paper, never the sale or its tenders."""
    if sale.basket.status != "completed":
        raise PosError("receipt_requires_completed_sale")
    return replace(sale, reprint_count=sale.reprint_count + 1,
                   basket=replace(sale.basket, print_status="printed"))


# -------------------------------------------------------------- voids/refunds

@dataclass(frozen=True)
class VoidOrRefund:
    record_id: str
    kind: str              # void | refund
    basket_id: str
    amount: Decimal
    reason: str
    requested_by: str
    approved_by: str       # supervisor, independent of the cashier


def _supervisor_control(*, kind, record_id, basket, amount, reason,
                        requested_by, approved_by, approver_role):
    if approver_role != "supervisor":
        raise PosError("supervisor_required")
    requested_by = _text(requested_by, "requested_by", 64)
    approved_by = _text(approved_by, "approved_by", 64)
    if approved_by == requested_by or approved_by == basket.cashier:
        raise PosError("independent_supervisor_required")
    return VoidOrRefund(_text(record_id, "record_id", 64), kind,
                        basket.basket_id, money(amount, "amount"),
                        _text(reason, "reason"), requested_by, approved_by)


def void_basket(basket, *, record_id, reason, requested_by, approved_by,
                approver_role):
    if basket.status in ("completed", "voided"):
        raise PosError("basket_not_voidable")
    record = _supervisor_control(
        kind="void", record_id=record_id, basket=basket, amount=basket.total,
        reason=reason, requested_by=requested_by, approved_by=approved_by,
        approver_role=approver_role)
    return _bump(basket, status="voided"), record


def refund_sale(sale, *, record_id, amount, reason, requested_by, approved_by,
                approver_role):
    amount = money(amount, "refund_amount")
    if amount > sale.total:
        raise PosError("refund_exceeds_sale_total")
    return _supervisor_control(
        kind="refund", record_id=record_id, basket=sale.basket, amount=amount,
        reason=reason, requested_by=requested_by, approved_by=approved_by,
        approver_role=approver_role)


# ------------------------------------------------------------- reconciliation

@dataclass(frozen=True)
class ShiftClose:
    shift: Shift
    expected_cash: Decimal
    counted_cash: Decimal
    difference: Decimal        # counted - expected (negative = shortage)
    status: str                # balanced | review_required | resolved
    resolution_by: str | None = None
    resolution_note: str | None = None


def close_shift(shift, *, counted_cash, cash_sales, cash_refunds=ZERO,
                resolution_by=None, resolution_note=None):
    """Expected = float + cash sales + paid-in - cash refunds - paid-out.

    Card money never enters the drawer expectation. Any variance is recorded
    and routed for review; it closes as ``resolved`` only with an attributed
    resolution, never silently balanced.
    """
    if shift.status != "open":
        raise PosError("shift_not_open")
    counted_cash = money(counted_cash, "counted_cash", allow_zero=True)
    cash_sales = money(cash_sales, "cash_sales", allow_zero=True)
    cash_refunds = money(cash_refunds, "cash_refunds", allow_zero=True)
    expected = (shift.opening_float + cash_sales + shift.paid_in_total
                - cash_refunds - shift.paid_out_total)
    difference = counted_cash - expected
    if difference == 0:
        status, by, note = "balanced", None, None
    elif resolution_by and resolution_note:
        status = "resolved"
        by = _text(resolution_by, "resolution_by", 64)
        note = _text(resolution_note, "resolution_note")
    else:
        status, by, note = "review_required", None, None
    return ShiftClose(replace(shift, status="closed"), expected, counted_cash,
                      difference, status, by, note)


@dataclass(frozen=True)
class TerminalReconciliation:
    card_sales_total: Decimal
    settled_amount: Decimal
    fees: Decimal
    pending_amount: Decimal    # settlement delay, visible not missing
    difference: Decimal        # settled + fees + pending - card sales
    balanced: bool


def reconcile_terminal(*, card_sales_total, settled_amount, fees=ZERO,
                       pending_amount=ZERO):
    """Terminal money reconciled apart from cash: fees and delay explicit."""
    card_sales_total = money(card_sales_total, "card_sales_total", allow_zero=True)
    settled_amount = money(settled_amount, "settled_amount", allow_zero=True)
    fees = money(fees, "fees", allow_zero=True)
    pending_amount = money(pending_amount, "pending_amount", allow_zero=True)
    difference = settled_amount + fees + pending_amount - card_sales_total
    return TerminalReconciliation(card_sales_total, settled_amount, fees,
                                  pending_amount, difference, difference == 0)
