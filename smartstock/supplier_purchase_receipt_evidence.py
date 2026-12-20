"""Read-only evidence for a prospective native Purchase Receipt route.

No SmartStock receiving, invoice or valuation path calls this yet. The first
rehearsal intentionally supports only accepted, whole, untracked shelf stock
in company currency, with a one-to-one stock UOM conversion.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError
from smartstock.receipt_rules import SerialReceivingCounts, batch_name, review_serial_receiving_counts, serial_numbers
from smartstock.receiving import receiving_warehouse_scope
from smartstock.tracked_putaway_match import (
    MAX_ROWS, Identity, IdentityReviewRequired, ReceiptIdentityEvidence, ReceiptLine,
    reviewed_held_serial_quantity, reviewed_quantity,
)


@dataclass(frozen=True)
class ExpectedReceiptLine:
    product_id: str
    quantity: int
    unit_rate: Decimal


@dataclass(frozen=True)
class NativeReceiptLine:
    receipt: str
    receipt_line_id: str
    product_id: str
    quantity: int
    unit_rate: Decimal


def _unverified():
    return AccessError("native_receipt_evidence_unverified", 409, "The native receipt does not match the expected company, shelf, quantities and prices.")


def verified_native_receipt_lines(access, receipt_id, native_supplier, warehouse, expected):
    """Resolve exact accepted stock lines, never synthesize new receipt or ledger evidence."""
    # Only a verified caller may choose an expected company/order/shelf scope.
    if not receipt_id or not native_supplier or not warehouse or not expected:
        raise _unverified()
    currency = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    receipt = frappe.db.get_value("Purchase Receipt", {"name": receipt_id, "company": access.erpnext_company},
                                  ["supplier", "currency", "docstatus", "is_return", "conversion_rate"], as_dict=True)
    if (not receipt or receipt.supplier != native_supplier or receipt.docstatus != 1 or receipt.is_return
        or not currency or receipt.currency != currency or receipt.conversion_rate != 1
        or not frappe.db.exists("Warehouse", {"name": warehouse, "company": access.erpnext_company, "is_group": 0})):
        raise _unverified()

    by_item = {}
    seen_products = set()
    for line in expected:
        if (not line.product_id or line.product_id in seen_products or type(line.quantity) is not int or line.quantity < 1
            or not isinstance(line.unit_rate, Decimal) or not line.unit_rate.is_finite() or line.unit_rate <= 0):
            raise _unverified()
        item_code = frappe.db.get_value("SmartStock Company Product", {"name": line.product_id, "company": access.company_id}, "item")
        item = frappe.db.get_value("Item", {"name": item_code, "is_stock_item": 1}, ["has_serial_no", "has_batch_no"], as_dict=True) if item_code else None
        if not item or item.has_serial_no or item.has_batch_no or item_code in by_item:
            raise _unverified()
        by_item[item_code] = line
        seen_products.add(line.product_id)

    received = frappe.db.get_values("Purchase Receipt Item", {"parent": receipt_id, "parenttype": "Purchase Receipt", "parentfield": "items"},
                                   ["name", "item_code", "qty", "received_qty", "stock_qty", "rejected_qty", "warehouse", "conversion_factor", "base_net_rate"],
                                   as_dict=True, order_by="idx asc")
    result, seen_items, seen_lines = [], set(), set()
    for row in received:
        source = by_item.get(row.item_code)
        if (not source or not row.name or row.name in seen_lines or row.item_code in seen_items or row.warehouse != warehouse
            or row.conversion_factor != 1):
            raise _unverified()
        try:
            qty = Decimal(str(row.qty))
            received_qty = Decimal(str(row.received_qty))
            stock_qty = Decimal(str(row.stock_qty))
            rejected_qty = Decimal(str(row.rejected_qty if row.rejected_qty is not None else 0))
            rate = Decimal(str(row.base_net_rate))
        except (InvalidOperation, ValueError):
            raise _unverified() from None
        if (not all(value.is_finite() for value in (qty, received_qty, stock_qty, rejected_qty, rate))
            or qty != source.quantity or received_qty != qty or stock_qty != qty
            or rejected_qty != 0 or rate != source.unit_rate):
            raise _unverified()
        seen_items.add(row.item_code)
        seen_lines.add(row.name)
        result.append(NativeReceiptLine(receipt_id, row.name, source.product_id, source.quantity, rate))
    if seen_items != set(by_item):
        raise _unverified()

    # A submitted receipt describes the intended movement, not proof that it posted.
    # This rehearsal accepts exactly one non-cancelled ledger entry per untracked line.
    movements = frappe.get_all(
        "Stock Ledger Entry",
        {"voucher_type": "Purchase Receipt", "voucher_no": receipt_id, "is_cancelled": 0},
        ["voucher_detail_no", "company", "warehouse", "item_code", "actual_qty"],
    )
    expected_movement = {row.name: (row.item_code, by_item[row.item_code].quantity) for row in received}
    posted = set()
    for row in movements:
        target = expected_movement.get(row.voucher_detail_no)
        if (not target or row.voucher_detail_no in posted or row.company != access.erpnext_company
            or row.warehouse != warehouse or row.item_code != target[0]):
            raise _unverified()
        try:
            delta = Decimal(str(row.actual_qty))
        except (InvalidOperation, ValueError):
            raise _unverified() from None
        if not delta.is_finite() or delta != target[1]:
            raise _unverified()
        posted.add(row.voucher_detail_no)
    if posted != set(expected_movement):
        raise _unverified()
    return tuple(result)


def read_current_native_receipt_serials(receipt: ReceiptIdentityEvidence) -> ReceiptIdentityEvidence:
    """Read exact active serial cards still at the historically verified intake location.

    A trusted caller supplies verified original receipt evidence and warehouse scope.
    This does not authorize stock movements, lock quantity, or serve operator requests.
    """
    if type(receipt) is not ReceiptIdentityEvidence or receipt.mode not in ("serial", "serial_batch"):
        raise IdentityReviewRequired()
    scope = receipt.scope
    reviewed_quantity(scope, receipt, receipt.rows)
    company, item, hold = _native_serial_scope(scope)

    expected = {row.serial: row for row in receipt.rows}
    found = set()
    rows = frappe.get_all(
        "Serial No", {"name": ["in", list(expected)], "company": company, "item_code": item,
                      "warehouse": hold, "status": "Active"},
        ["name", "company", "item_code", "warehouse", "status", "batch_no"],
    )
    for row in rows:
        original = expected.get(row.name)
        if (original is None or row.name in found
            or (row.company, row.item_code, row.warehouse, row.status) != (company, item, hold, "Active")
            or (row.batch_no or None) != (batch_name(item, original.lot) if original.lot is not None else None)):
            raise IdentityReviewRequired()
        found.add(row.name)
    return ReceiptIdentityEvidence(scope, receipt.mode, tuple(part for part in receipt.rows if part.serial in found))


def _native_serial_scope(scope):
    company = frappe.db.get_value("SmartStock Company", scope.company, "company")
    item = frappe.db.get_value("SmartStock Company Product", {"name": scope.product, "company": scope.company,
                                                            "active": 1}, "item")
    group = frappe.db.get_value("SmartStock Warehouse", {"name": scope.warehouse, "company": scope.company,
                                                        "active": 1}, "warehouse")
    hold = scope.source_location
    if (not company or not item or not group or not frappe.db.exists(
        "Warehouse", {"name": hold, "company": company, "parent_warehouse": group, "is_group": 0, "disabled": 0},
    ) or frappe.db.exists("SmartStock Location", {"erpnext_warehouse": hold})):
        raise IdentityReviewRequired()

    return company, item, hold


def _native_serial_tracking(item):
    tracking = frappe.db.get_value("Item", {"name": item, "is_stock_item": 1},
                                  ["has_serial_no", "has_batch_no", "stock_uom"], as_dict=True)
    if (not tracking or tracking.has_serial_no != 1 or tracking.has_batch_no not in (0, 1)
        or not tracking.stock_uom):
        raise IdentityReviewRequired()
    return tracking


def _uses_exact_native_stock_unit(line, tracking):
    return (line and line.conversion_factor == 1 and line.uom == line.stock_uom == tracking.stock_uom)


def read_original_native_receipt_serials(scope: ReceiptLine, native_supplier: str) -> ReceiptIdentityEvidence:
    """Recover an exact original accepted serial receipt line, not its current balance.

    An already-authorized caller supplies the trusted hold route and expected supplier.
    This is not an HTTP endpoint, and never lists unrelated serials or writes stock.
    """
    if type(scope) is not ReceiptLine or not all(isinstance(value, str) and value.strip() == value
                                                and 0 < len(value) <= 140
                                                for value in (*vars(scope).values(), native_supplier)):
        raise IdentityReviewRequired()
    company, item, hold = _native_serial_scope(scope)
    header = frappe.db.exists("Purchase Receipt", {"name": scope.receipt, "company": company,
                                                  "supplier": native_supplier, "docstatus": 1, "is_return": 0})
    if not header:
        raise IdentityReviewRequired()
    tracking = _native_serial_tracking(item)
    line = frappe.db.get_value(
        "Purchase Receipt Item", {"name": scope.line, "parent": scope.receipt, "parenttype": "Purchase Receipt",
                                  "parentfield": "items", "item_code": item, "warehouse": hold, "docstatus": 1},
        ["qty", "received_qty", "stock_qty", "rejected_qty", "conversion_factor", "serial_and_batch_bundle",
         "uom", "stock_uom"],
        as_dict=True,
    )
    if not _uses_exact_native_stock_unit(line, tracking) or not line.serial_and_batch_bundle or line.rejected_qty != 0:
        raise IdentityReviewRequired()
    try:
        qty = Decimal(str(line.stock_qty))
        if not qty.is_finite() or not 1 <= qty <= MAX_ROWS or qty != qty.to_integral_value():
            raise IdentityReviewRequired()
        if qty != Decimal(str(line.qty)) or qty != Decimal(str(line.received_qty)):
            raise IdentityReviewRequired()
    except (InvalidOperation, ValueError, TypeError):
        raise IdentityReviewRequired() from None
    bundle = line.serial_and_batch_bundle
    movement = frappe.get_all(
        "Stock Ledger Entry", {"company": company, "item_code": item, "voucher_type": "Purchase Receipt",
                               "voucher_no": scope.receipt, "voucher_detail_no": scope.line, "is_cancelled": 0},
        ["warehouse", "actual_qty", "serial_and_batch_bundle"], limit_page_length=2,
    )
    if (len(movement) != 1
        or (movement[0].warehouse, movement[0].actual_qty, movement[0].serial_and_batch_bundle) != (hold, qty, bundle)
        or not frappe.db.exists("Serial and Batch Bundle", {
            "name": bundle, "company": company, "item_code": item, "warehouse": hold,
            "voucher_type": "Purchase Receipt", "voucher_no": scope.receipt, "voucher_detail_no": scope.line,
            "docstatus": 1, "is_cancelled": 0, "is_rejected": 0, "type_of_transaction": "Inward", "total_qty": qty,
        })):
        raise IdentityReviewRequired()

    rows = frappe.get_all(
        "Serial and Batch Entry", {"parent": bundle, "parenttype": "Serial and Batch Bundle",
                                   "parentfield": "entries", "docstatus": 1},
        ["serial_no", "batch_no", "qty"], limit_page_length=int(qty) + 1,
    )
    if len(rows) != qty:
        raise IdentityReviewRequired()
    prefix = batch_name(item, "")
    mode = "serial_batch" if tracking.has_batch_no else "serial"
    identities = []
    for row in rows:
        if row.qty != 1 or (mode == "serial_batch" and not (row.batch_no or "").startswith(prefix)):
            raise IdentityReviewRequired()
        identities.append(Identity(row.serial_no, row.batch_no.removeprefix(prefix) if row.batch_no else None, 1))
    result = ReceiptIdentityEvidence(scope, mode, tuple(identities))
    reviewed_quantity(scope, result, result.rows)
    return result


def review_native_incoming_serial_scan(
    scope: ReceiptLine, native_supplier: str, scans: tuple[Identity, ...],
) -> int:
    """Review one scoped receipt's scans in ERPNext without changing inventory.

    The receipt scope and supplier must come from an already-authorized caller.
    Returning a count does not reserve inventory or approve a stock movement.
    """
    receipt = read_original_native_receipt_serials(scope, native_supplier)
    # Reject an unrelated scan before looking up current serial cards.
    reviewed_quantity(scope, receipt, scans)
    current = read_current_native_receipt_serials(receipt)
    return reviewed_held_serial_quantity(scope, receipt, current, scans)


@dataclass(frozen=True)
class TrackedPurchaseOrderLine:
    company: str
    warehouse: str
    source_location: str
    purchase_order: str
    line: str
    product: str


def read_posted_native_order_serials(scope: TrackedPurchaseOrderLine, native_supplier: str) -> tuple[int, tuple[str, ...]]:
    """Read posted serials of one already-authorized PO child, not every card of its SKU.

    This rehearsal accepts whole, non-returned receipts in the exact native
    stock unit at the original incoming location. A packaging alias is not a
    supported unit just because its numeric conversion factor is one.
    """
    if type(scope) is not TrackedPurchaseOrderLine or not all(
        isinstance(value, str) and value.strip() == value and 0 < len(value) <= 140
        for value in (*vars(scope).values(), native_supplier)
    ):
        raise IdentityReviewRequired()
    company, item, hold = _native_serial_scope(scope)
    if not frappe.db.exists("Purchase Order", {"name": scope.purchase_order, "supplier": native_supplier,
                                               "company": company, "docstatus": 1}):
        raise IdentityReviewRequired()
    tracking = _native_serial_tracking(item)
    order_line = frappe.db.get_value(
        "Purchase Order Item", {"name": scope.line, "parent": scope.purchase_order, "parenttype": "Purchase Order",
                                "parentfield": "items", "item_code": item, "warehouse": hold, "docstatus": 1},
        ["qty", "received_qty", "conversion_factor", "uom", "stock_uom"], as_dict=True,
    )
    if not _uses_exact_native_stock_unit(order_line, tracking):
        raise IdentityReviewRequired()
    try:
        ordered, received = Decimal(str(order_line.qty)), Decimal(str(order_line.received_qty))
        if (not ordered.is_finite() or not received.is_finite() or not 0 <= received <= ordered
            or not 1 <= ordered <= MAX_ROWS or any(q != q.to_integral_value() for q in (ordered, received))):
            raise IdentityReviewRequired()
    except (InvalidOperation, TypeError, ValueError):
        raise IdentityReviewRequired() from None

    candidates = frappe.get_all(
        "Purchase Receipt Item", {"purchase_order": scope.purchase_order, "purchase_order_item": scope.line,
                                  "docstatus": 1, "parenttype": "Purchase Receipt", "parentfield": "items"},
        ["parent", "name", "item_code", "warehouse"], limit_page_length=MAX_ROWS + 1,
    )
    if len(candidates) > received:
        raise IdentityReviewRequired()
    seen_lines, posted = set(), []
    for row in candidates:
        if row.name in seen_lines or row.item_code != item or row.warehouse != hold:
            raise IdentityReviewRequired()
        evidence = read_original_native_receipt_serials(
            ReceiptLine(scope.company, scope.warehouse, hold, row.parent, row.name, scope.product), native_supplier,
        )
        seen_lines.add(row.name)
        posted.extend(part.serial for part in evidence.rows)
        if len(posted) > received:
            raise IdentityReviewRequired()
    if len(posted) != received:
        raise IdentityReviewRequired()
    try:
        return int(ordered), tuple(serial_numbers(posted)) if posted else ()
    except AccessError:
        raise IdentityReviewRequired() from None


@dataclass(frozen=True)
class TrackedDeliveryObservation:
    scope: TrackedPurchaseOrderLine
    physically_seen: int
    verified: tuple[str, ...]


def review_native_tracked_purchase_line(
    scope: TrackedPurchaseOrderLine, native_supplier: str, observation: TrackedDeliveryObservation,
) -> SerialReceivingCounts:
    """Reconcile trusted physical observations only with their original native PO line.

    Both scopes must have been established by an authorized caller. This private
    read cannot validate an operator, persist an exception, or post any stock.
    """
    if (type(scope) is not TrackedPurchaseOrderLine or type(observation) is not TrackedDeliveryObservation
        or type(observation.scope) is not TrackedPurchaseOrderLine or observation.scope != scope):
        raise IdentityReviewRequired()
    ordered, posted = read_posted_native_order_serials(scope, native_supplier)
    return review_serial_receiving_counts(ordered, observation.physically_seen, observation.verified, posted)


def review_assigned_tracked_purchase_line(
    scope: TrackedPurchaseOrderLine, native_supplier: str, observation: TrackedDeliveryObservation,
) -> SerialReceivingCounts:
    """Check the current receiving assignment before reading trusted observation evidence.

    The internal caller still chooses an approved hold and supplies the scoped
    physical observation. This is not an endpoint or a supervisor approval path.
    """
    if type(scope) is not TrackedPurchaseOrderLine:
        raise IdentityReviewRequired()
    _, _, warehouse = receiving_warehouse_scope(scope.company, scope.warehouse)
    if not warehouse.active:
        raise IdentityReviewRequired()
    return review_native_tracked_purchase_line(scope, native_supplier, observation)
