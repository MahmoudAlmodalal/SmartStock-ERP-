"""Synthetic-only rehearsal for a put-away transfer and its operation record.

Not an HTTP endpoint or a live posting identity. Test transactions own commit.
"""

from decimal import Decimal, InvalidOperation
import re
from uuid import uuid4

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled
from smartstock.orders import _as_erpnext
from smartstock.putaway_movement import verified_putaway_movement
from smartstock.putaway_register import DOCTYPE, operation_key, recover_registered_putaway
from smartstock.putaway_route import resolve_putaway_route
from smartstock.supplier_purchase_receipt_evidence import ExpectedReceiptLine, verified_native_receipt_lines


PUTAWAY_COUNT_GUARD_PROFILE = "smartstock_blind_count_putaway_guard"


def _fixture_only():
    if not frappe.in_test or not re.fullmatch(r"fixture-[a-z0-9-]+-a\.smartstock\.localhost", frappe.local.site):
        raise AccessError("permission_denied", 403, "Put-away rehearsal requires a disposable test site.")


def _insufficient():
    return AccessError("putaway_quantity_unavailable", 409, "There are not enough verified units still on the incoming bench.")


def post_putaway_rehearsal(company_id, warehouse_id, product_id, location_id, reference, *, receipt, receipt_detail,
                           supplier, accepted_quantity, unit_rate, quantity, fixture_manifest=None):
    """Verify the complete fixture manifest, then post only the selected receipt child.

    The optional manifest is supplied by trusted test setup, not by an operator
    or HTTP request. Existing single-line fixtures still verify the entire receipt.
    """
    _fixture_only()
    company_id = public_uuid(company_id, "company_id")
    key = operation_key(company_id, reference)
    reference = key.split(":", 1)[1]
    if type(quantity) is not int or quantity < 1:
        raise _insufficient()
    route = resolve_putaway_route(company_id, warehouse_id, product_id, location_id)
    if (route.access.erpnext_company != "Fixture Company A"
        or frappe.db.get_value("SmartStock Company", company_id, "name", for_update=True) != company_id):
        raise AccessError("permission_denied", 403, "This is not the synthetic company.")
    route = resolve_putaway_route(company_id, warehouse_id, product_id, location_id)
    if route.access.erpnext_company != "Fixture Company A":
        raise AccessError("permission_denied", 403, "This is not the synthetic company.")
    expected_line = ExpectedReceiptLine(route.access.product.product_id, accepted_quantity, unit_rate)
    expected_receipt = (expected_line,) if fixture_manifest is None else fixture_manifest
    if (type(accepted_quantity) is not int or not isinstance(unit_rate, Decimal) or not unit_rate.is_finite()
        or not isinstance(expected_receipt, tuple) or not all(isinstance(line, ExpectedReceiptLine) for line in expected_receipt)
        or expected_line not in expected_receipt):
        raise AccessError("native_receipt_evidence_unverified", 409, "The source receipt line could not be verified.")
    source = verified_native_receipt_lines(route.access, receipt, supplier, route.incoming_hold, expected_receipt)
    selected = [line for line in source if line.receipt_line_id == receipt_detail and line.product_id == expected_line.product_id]
    if len(selected) != 1:
        raise AccessError("native_receipt_evidence_unverified", 409, "The source receipt line could not be verified.")

    existing = recover_registered_putaway(route, reference, receipt, receipt_detail, quantity, for_update=True)
    if existing:
        return existing

    if rehearsal_movement_guard_enabled(company_id, PUTAWAY_COUNT_GUARD_PROFILE):
        from smartstock.blind_count_receipt_guard import require_stock_scope_clear

        require_stock_scope_clear(company_id, route.location_id, route.access.product.product_id)

    source_qty = selected[0].quantity
    # Locking reads see the last committed register even if the request began before the company lock.
    record = frappe.qb.DocType(DOCTYPE)
    history = (frappe.qb.from_(record).select(record.location, record.operation_ref, record.quantity)
               .where((record.company == company_id) & (record.source_receipt == receipt)
                      & (record.source_detail == receipt_detail))
               .orderby(record.name).for_update().run(as_dict=True))
    applied = 0
    for row in map(frappe._dict, history):
        original = resolve_putaway_route(company_id, warehouse_id, product_id, row.location)
        prior = recover_registered_putaway(original, row.operation_ref, receipt, receipt_detail, row.quantity, for_update=True)
        if not prior:
            raise AccessError("putaway_movement_unverified", 409, "Prior put-away evidence could not be verified.")
        applied += prior.quantity
    if quantity > source_qty - applied:
        raise _insufficient()
    bin_ = frappe.db.get_value("Bin", {"item_code": route.access.product.erpnext_item, "warehouse": route.incoming_hold},
                              ["actual_qty", "reserved_stock"], as_dict=True, for_update=True)
    if not bin_:
        raise _insufficient()
    try:
        on_hand = Decimal(str(bin_.actual_qty))
        reserved = Decimal(str(bin_.reserved_stock or 0))
    except (InvalidOperation, ValueError):
        raise _insufficient() from None
    if not on_hand.is_finite() or not reserved.is_finite() or on_hand < quantity or reserved != 0:
        raise _insufficient()

    # Roll back the native entry as well as its register if either stage fails.
    savepoint = f"putaway_{uuid4().hex}"
    frappe.db.savepoint(savepoint)
    try:
        with _as_erpnext():
            move = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Transfer",
                                   "company": route.access.erpnext_company,
                                   "items": [{"item_code": route.access.product.erpnext_item, "qty": quantity,
                                              "s_warehouse": route.incoming_hold, "t_warehouse": route.shelf}]})
            move.flags.ignore_permissions = True
            move.insert()
            move.submit()
        checked = verified_putaway_movement(route, move.name, quantity)
        frappe.get_doc({"doctype": DOCTYPE, "company": company_id, "operation_ref": reference, "operation_key": key,
                        "product": route.access.product.product_id, "warehouse": route.access.warehouse_id,
                        "location": route.location_id, "incoming_hold": route.incoming_hold, "shelf": route.shelf,
                        "source_receipt": receipt, "source_detail": receipt_detail, "quantity": quantity,
                        "stock_entry": checked.voucher, "stock_entry_detail": checked.child,
                        "actor": route.access.actor}).insert(ignore_permissions=True)
        return checked
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise
