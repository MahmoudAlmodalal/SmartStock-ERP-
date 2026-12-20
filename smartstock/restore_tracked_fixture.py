"""Verify exact linked native stock evidence on disposable restore sites only."""

import re
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import frappe

from smartstock.catalog import create_product
from smartstock.combined_opening_rehearsal import CombinedOpeningRow, compare_combined_opening
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, WAREHOUSE_A1
from smartstock.receipt_rules import batch_name
from smartstock.receipts import RECEIPT, post_receipt
from smartstock.restore_putaway_fixture import SOURCE, TARGET
from smartstock.restore_supplier_evidence import fingerprint_rows
from smartstock.tracked_putaway_match import Identity, ReceiptIdentityEvidence, ReceiptLine, reviewed_quantity


SKU = "RESTORE-TRACKED-LINK-FIXTURE"
EXPIRY = date(2099, 1, 31)
PAIRS = (
    ("RESTORE-LINKED-01", "RESTORE-LINK-LOT-01", "8dd4748e-35e5-4c88-b85b-ad3d62ed3ba9"),
    ("RESTORE-LINKED-02", "RESTORE-LINK-LOT-02", "6204be91-9e37-4061-9b0f-27eb35ffa46b"),
)


def _scope(pattern):
    if not re.fullmatch(pattern, frappe.local.site):
        raise ValueError("Tracked evidence requires a disposable fixture site.")
    company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
    shelf = frappe.db.get_value("SmartStock Location", {"name": LOCATION_A1_A01, "warehouse": WAREHOUSE_A1,
                                                        "active": 1}, "erpnext_warehouse")
    if company != "Fixture Company A" or not shelf:
        raise ValueError("The synthetic tracked-restore scope is missing.")
    return company, shelf


def _product():
    return frappe.db.get_value("SmartStock Company Product", {"company": COMPANY_A, "sku": SKU, "active": 1},
                               ["name", "item"], as_dict=True)


def seed_tracked():
    _scope(SOURCE)
    if _product():
        tracked_snapshot()
        return
    frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
    # Fixture bench command has no HTTP session. Only supply the synthetic identity;
    # catalog and receiving still check the configured roles and warehouse assignment.
    with patch("smartstock.access._active_actor", return_value={"login": ADMINISTRATOR, "name": ADMINISTRATOR}):
        product = create_product({"company_id": COMPANY_A, "sku": SKU, "name": "Synthetic tracked restore item",
                                  "tracking": "serial_batch", "unit_code": "pcs", "approved_rate": "10.00"})
    item = _product().item
    with patch("smartstock.access._active_actor", return_value={"login": BOTH_RECEIVER, "name": BOTH_RECEIVER}):
        for serial, lot, ref in PAIRS:
            status, _ = post_receipt({"company_id": COMPANY_A, "product_id": product["product_id"],
                                      "warehouse_id": WAREHOUSE_A1, "location_id": LOCATION_A1_A01,
                                      "operation_ref": ref, "quantity": "1", "expected_unit_code": "pcs",
                                      "serial_numbers": [serial], "batch_number": lot})
            if status != 201:
                raise ValueError("Expected a new synthetic tracked receipt.")
            frappe.db.set_value("Batch", batch_name(item, lot), "expiry_date", EXPIRY)
    tracked_snapshot()
    frappe.db.commit()


def tracked_snapshot():
    company, shelf = _scope(f"{SOURCE}|{TARGET}")
    product = _product()
    if not product:
        raise ValueError("Missing synthetic tracked item.")
    currency = frappe.db.get_value("Company", company, "default_currency")
    ledger = frappe.get_all(
        "Stock Ledger Entry", filters={"company": company, "item_code": product.item, "is_cancelled": 0},
        fields=["name", "voucher_no", "voucher_type", "voucher_detail_no", "warehouse", "actual_qty", "stock_value_difference",
                "serial_and_batch_bundle"])
    if len(ledger) != len(PAIRS):
        raise ValueError("Expected exactly two native tracked receipt movements.")
    expected = [CombinedOpeningRow(COMPANY_A, product.name, LOCATION_A1_A01, serial, "EUR", Decimal(10), lot, EXPIRY)
                for serial, lot, _ in PAIRS]
    by_voucher = {}
    for serial, lot, reference in PAIRS:
        voucher = frappe.db.get_value(
            RECEIPT, {"company": COMPANY_A, "warehouse": WAREHOUSE_A1, "location": LOCATION_A1_A01,
                      "product": product.name, "actor": BOTH_RECEIVER, "operation_ref": reference}, "stock_entry",
        )
        if not voucher or voucher in by_voucher:
            raise ValueError("Expected distinct registered receipts for the two tracked source lines.")
        by_voucher[voucher] = Identity(serial, lot, 1)
    observed = []
    native_rows = []
    for movement in ledger:
        if (movement.warehouse != shelf or movement.actual_qty != 1 or movement.voucher_type != "Stock Entry"
                or not movement.serial_and_batch_bundle):
            raise ValueError("Unexpected synthetic tracked ledger scope or quantity.")
        identity = frappe.get_all(
            "Serial and Batch Entry",
            filters={"parent": movement.serial_and_batch_bundle, "parenttype": "Serial and Batch Bundle",
                     "parentfield": "entries", "docstatus": 1},
            fields=["serial_no", "batch_no", "qty"])
        if len(identity) != 1 or identity[0].qty != 1 or not identity[0].serial_no or not identity[0].batch_no:
            raise ValueError("Expected exactly one linked serial and lot per synthetic movement.")
        evidence = identity[0]
        expected_identity = by_voucher.pop(movement.voucher_no, None)
        detail = frappe.db.exists("Stock Entry Detail", {"name": movement.voucher_detail_no, "parent": movement.voucher_no,
                                  "parenttype": "Stock Entry", "parentfield": "items", "item_code": product.item,
                                  "t_warehouse": shelf})
        if not expected_identity or not detail:
            raise ValueError("The tracked movement must point to the registered receipt's native stock line.")
        scope = ReceiptLine(COMPANY_A, WAREHOUSE_A1, shelf, movement.voucher_no, movement.voucher_detail_no, product.name)
        if not evidence.batch_no.startswith(batch_name(product.item, "")):
            raise ValueError("The tracked lot must belong to this item's native namespace.")
        actual = Identity(evidence.serial_no, evidence.batch_no.removeprefix(batch_name(product.item, "")), 1)
        if reviewed_quantity(scope, ReceiptIdentityEvidence(scope, "serial_batch", (expected_identity,)), (actual,)) != 1:
            raise ValueError("The tracked identity must match its own receipt line.")
        # Neither a foreign bundle nor a stale serial card is valid shelf evidence,
        # even if the bundle children still repeat the expected serial and lot.
        bundle = movement.serial_and_batch_bundle
        if not frappe.db.exists("Serial and Batch Bundle", {
            "name": bundle, "company": company, "item_code": product.item, "warehouse": shelf,
            "voucher_type": movement.voucher_type, "voucher_no": movement.voucher_no,
            "voucher_detail_no": movement.voucher_detail_no, "type_of_transaction": "Inward",
            "docstatus": 1, "is_cancelled": 0, "is_rejected": 0, "total_qty": movement.actual_qty,
        }):
            raise ValueError("The native bundle must be submitted for this exact inbound receipt line.")
        if not frappe.db.exists("Stock Entry Detail", {"name": movement.voucher_detail_no,
                                                       "serial_and_batch_bundle": bundle}):
            raise ValueError("The native receipt line must link back to the ledger bundle.")
        if not frappe.db.exists("Serial No", {"name": evidence.serial_no, "company": company, "item_code": product.item,
                                               "warehouse": shelf, "status": "Active", "batch_no": evidence.batch_no}):
            raise ValueError("The native serial card must be active at this shelf in the matching lot.")
        native_batch = frappe.db.get_value("Batch", {"name": evidence.batch_no, "item": product.item},
                                           ["expiry_date"], as_dict=True)
        if not native_batch or not native_batch.expiry_date:
            raise ValueError("Missing native lot expiry for the synthetic tracked item.")
        expiry = date.fromisoformat(str(native_batch.expiry_date))
        observed.append(CombinedOpeningRow(COMPANY_A, product.name, LOCATION_A1_A01, evidence.serial_no, currency,
                                            Decimal(str(movement.stock_value_difference)),
                                            evidence.batch_no.removeprefix(batch_name(product.item, "")), expiry))
        native_rows.append({"ledger": movement.name, "voucher": movement.voucher_no, "line": movement.voucher_detail_no,
                            "bundle": movement.serial_and_batch_bundle,
                            "serial": evidence.serial_no, "batch": evidence.batch_no})
    if by_voucher or not compare_combined_opening(expected, observed)["match"]:
        raise ValueError("Restored native serial–lot links do not match the synthetic manifest.")
    return fingerprint_rows(native_rows)
