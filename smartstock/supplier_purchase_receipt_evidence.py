"""Read-only evidence for a prospective native Purchase Receipt route.

No SmartStock receiving, invoice or valuation path calls this yet. The first
rehearsal intentionally supports only accepted, whole, untracked shelf stock
in company currency, with a one-to-one stock UOM conversion.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError
from smartstock.receipt_rules import batch_name
from smartstock.tracked_putaway_match import IdentityReviewRequired, ReceiptIdentityEvidence, reviewed_quantity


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
