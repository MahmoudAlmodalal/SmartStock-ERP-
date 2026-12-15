"""Pure V1 rehearsal for selecting unbilled quantities from posted receipts.

This does not post a supplier invoice, authorize a price amendment, or define
how previous native bills are discovered. Supply only the authorized order's
immutable receipt rows and verified active billed quantities.
"""

from dataclasses import dataclass
from decimal import Decimal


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
