"""Offline reconciliation of exact receipt-line evidence to a native bill inventory.

Do not supply guessed links or treat the invoice list as complete without a
verified source. This deliberately does not search ERPNext, post invoices,
release quantities for credits, or infer undocumented legacy allocations.
"""

from dataclasses import dataclass
from decimal import Decimal

from smartstock.supplier_bill_matching import BillMatchError, BillSelection, ReceiptLotLine, match_bill_lines


@dataclass(frozen=True)
class PostedLotEvidence:
    line: ReceiptLotLine
    item_code: str


@dataclass(frozen=True)
class SubmittedInvoiceLine:
    invoice_id: str
    invoice_line_id: str
    item_code: str
    qty: int
    rate: Decimal


@dataclass(frozen=True)
class InvoiceLotLink:
    invoice_id: str
    invoice_line_id: str
    receipt_line_id: str


def verified_billed_quantities(
    lots: list[PostedLotEvidence],
    invoice_lines: list[SubmittedInvoiceLine],
    links: list[InvoiceLotLink],
    *,
    verified_invoice_coverage: bool,
) -> dict[str, int]:
    """Use exact one-lot-per-native-item evidence for active goods bills only.

    The caller must have verified that all supplied goods invoices are submitted,
    single-currency, and scoped to the same company, supplier and order. Unclear
    cancellations, credits, or out-of-band invoice coverage stay unresolved.
    """
    def unresolved(message: str) -> BillMatchError:
        return BillMatchError("invoice_reconciliation_pending", message)

    if verified_invoice_coverage is not True:
        raise unresolved("Existing invoices must be reconciled before new quantities can be matched.")

    def exact_key(value: object) -> bool:
        return isinstance(value, str) and 1 <= len(value) <= 140 and value == value.strip()

    posted = {}
    for lot in lots:
        line = lot.line
        if (not exact_key(line.receipt_line_id) or line.receipt_line_id in posted or not exact_key(lot.item_code)
            or type(line.received_quantity) is not int or line.received_quantity <= 0
            or not isinstance(line.posted_unit_rate, Decimal) or not line.posted_unit_rate.is_finite()
            or line.posted_unit_rate <= 0):
            raise unresolved("The original receipt-line values could not be verified.")
        posted[line.receipt_line_id] = lot

    native = {}
    for line in invoice_lines:
        key = (line.invoice_id, line.invoice_line_id)
        if (not all(exact_key(v) for v in key) or key in native or not exact_key(line.item_code)
            or type(line.qty) is not int or line.qty <= 0 or not isinstance(line.rate, Decimal)
            or not line.rate.is_finite() or line.rate <= 0):
            raise unresolved("An active invoice line could not be verified.")
        native[key] = line

    seen = set()
    billed: dict[str, int] = {}
    for link in links:
        if not all(exact_key(v) for v in (link.invoice_id, link.invoice_line_id, link.receipt_line_id)):
            raise unresolved("An exact invoice and receipt reference is required.")
        key = (link.invoice_id, link.invoice_line_id)
        row, lot = native.get(key), posted.get(link.receipt_line_id)
        if key in seen or row is None or lot is None or row.item_code != lot.item_code or row.rate != lot.line.posted_unit_rate:
            raise unresolved("An invoice line is duplicated or does not match its original lot.")
        seen.add(key)
        used = billed.get(link.receipt_line_id, 0) + row.qty
        if used > lot.line.received_quantity:
            raise unresolved("Existing invoice quantities exceed the linked receipt.")
        billed[link.receipt_line_id] = used
    if seen != set(native):
        raise unresolved("One or more invoices lack exact lot allocations.")
    return billed


def match_after_reconciliation(lots, invoice_lines, links, selections: list[BillSelection], *, verified_invoice_coverage: bool):
    billed = verified_billed_quantities(lots, invoice_lines, links, verified_invoice_coverage=verified_invoice_coverage)
    return match_bill_lines([lot.line for lot in lots], billed, selections)
