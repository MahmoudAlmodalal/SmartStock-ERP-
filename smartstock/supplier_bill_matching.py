"""Pure V1 rehearsal for selecting unbilled quantities from posted receipts.

This does not post a supplier invoice, authorize a price amendment, or define
how previous native bills are discovered. Supply only the authorized order's
immutable receipt rows and verified active billed quantities.
"""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json


class BillMatchError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _reference(value):
    if not isinstance(value, str) or not value or value.strip() != value or len(value) > 140:
        raise BillMatchError("invalid_receipt_reference", "Choose an exact posted receipt line reference.")
    return value


def _units(value, minimum):
    if type(value) is not int or value < minimum:
        raise BillMatchError("invalid_bill_quantity", "Use positive whole units for a bill line.")
    return value


@dataclass(frozen=True)
class ReceiptLotLine:
    receipt_line_id: str
    received_quantity: int
    posted_unit_rate: Decimal


@dataclass(frozen=True)
class BillSelection:
    receipt_line_id: str
    quantity: int


@dataclass(frozen=True)
class MatchedBillLine:
    receipt_line_id: str
    quantity: int
    unit_rate: Decimal

    @property
    def amount(self) -> Decimal:
        return self.quantity * self.unit_rate


def _canonical_digest(parts) -> str:
    return sha256(json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def supplier_bill_reference_key(company_id: str, supplier_id: str, reference: str) -> str:
    """Deduplicate the same reviewed supplier bill reference across its orders only."""
    company = _reference(company_id)
    supplier = _reference(supplier_id)
    if not isinstance(reference, str) or not 1 <= len(reference.strip()) <= 64:
        raise BillMatchError("invalid_bill_reference", "Use a supplier bill reference of 1 to 64 characters.")
    return _canonical_digest(["supplier-bill-reference-v1", company, supplier, reference.strip().casefold()])


def supplier_bill_request_fingerprint(order_id: str, currency: str, amount_cents: int, selected: list[BillSelection]) -> str:
    """Bind a bill replay to an order, currency, total and exact receipt line quantities.

    Review-time rates are not taken from a browser; they are still reconciled with
    immutable posted receipt rows by the caller. This pure helper does not post.
    """
    order = _reference(order_id)
    if not isinstance(currency, str) or len(currency) != 3 or not currency.isascii() or not currency.isupper() or not currency.isalpha():
        raise BillMatchError("invalid_bill_currency", "Use the verified company bill currency.")
    if type(amount_cents) is not int or amount_cents < 1:
        raise BillMatchError("invalid_bill_amount", "Use a positive invoice total in minor currency units.")
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        raise BillMatchError("empty_bill_selection", "Select 1 to 100 posted receipt lines.")
    lines = {}
    for line in selected:
        if not isinstance(line, BillSelection):
            raise BillMatchError("invalid_receipt_reference", "Choose an exact posted receipt line reference.")
        key = _reference(line.receipt_line_id)
        if key in lines:
            raise BillMatchError("duplicate_bill_line", "Select each posted receipt line once.")
        lines[key] = _units(line.quantity, 1)
    return _canonical_digest(["supplier-bill-payload-v1", order, currency, amount_cents, sorted(lines.items())])


def match_bill_lines(
    posted: list[ReceiptLotLine], already_billed: dict[str, int], selected: list[BillSelection],
) -> tuple[MatchedBillLine, ...]:
    """Resolve exact requested lots without repricing or substituting another receipt."""
    available = {}
    for line in posted:
        key = _reference(line.receipt_line_id)
        _units(line.received_quantity, 1)
        rate = line.posted_unit_rate
        if key in available or not isinstance(rate, Decimal) or not rate.is_finite() or rate <= 0:
            raise BillMatchError("invalid_receipt_evidence", "The receipt rates or identifiers could not be verified.")
        available[key] = line
    for key, quantity in already_billed.items():
        if key not in available or _units(quantity, 0) > available[key].received_quantity:
            raise BillMatchError("invalid_billed_history", "Existing billed quantities could not be reconciled.")
    if not selected:
        raise BillMatchError("empty_bill_selection", "Select at least one posted receipt line.")

    chosen = {}
    for line in selected:
        key = _reference(line.receipt_line_id)
        amount = _units(line.quantity, 1)
        if key in chosen:
            raise BillMatchError("duplicate_bill_line", "Select each posted receipt line once.")
        receipt = available.get(key)
        if receipt is None:
            raise BillMatchError("receipt_line_not_found", "This receipt line does not belong to the order.")
        if amount > receipt.received_quantity - already_billed.get(key, 0):
            raise BillMatchError("bill_exceeds_unbilled", "This amount exceeds the received and unbilled units of this lot.")
        chosen[key] = MatchedBillLine(key, amount, receipt.posted_unit_rate)
    return tuple(chosen[key] for key in sorted(chosen))
