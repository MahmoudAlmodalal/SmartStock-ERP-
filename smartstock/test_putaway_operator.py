"""Disposable ERPNext checks of the same authenticated commands exposed to employees."""

import re
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import putaway_operator as api
from smartstock.access import AccessError, require_company_access
from smartstock.catalog import create_product
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    LOCATION_A1_A01,
    LOCATION_A1_B03,
    SINGLE_RECEIVER,
    VIEWER,
    WAREHOUSE_A1,
)
from smartstock.orders import _as_erpnext
from smartstock.receipt_rules import batch_name
from smartstock.restore_fixture import FIXTURE_SITE
from smartstock.test_invitations import acting_as
from smartstock.test_receiving import signed_in_as


class TestOperatorPutaway(IntegrationTestCase):
    def test_exact_receipt_split_replay_and_stock_ledger(self):
        self.exercise_split()

    def test_serial_and_batch_remain_bound_to_exact_receipt_and_transfers(self):
        self.exercise_split(tracked=True)

    def exercise_split(self, tracked=False):
        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Disposable site required.")
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        with acting_as(ADMINISTRATOR):
            company = require_company_access(COMPANY_A).erpnext_company
            self.assertEqual(company, "Fixture Company A")
            if tracked:
                frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            product = create_product({"company_id": COMPANY_A, "sku": "OPERATOR-PUTAWAY",
                                      **({"tracking": "serial_batch"} if tracked else {}),
                                      "name": "Put-away test", "unit_code": "pcs"})["product_id"]
            item = frappe.db.get_value("SmartStock Company Product", product, "item")
            uom = frappe.db.get_value("Item", item, "stock_uom")
            shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            parent = frappe.db.get_value("Warehouse", shelf, "parent_warehouse")
            name = frappe.db.get_value("Warehouse", parent, "warehouse_name")
            with _as_erpnext():
                hold = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{name} Incoming Hold",
                                       "parent_warehouse": parent, "is_group": 0, "company": company}).insert(ignore_permissions=True)
                supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Operator put-away test",
                                           "supplier_type": "Company", "supplier_group": frappe.db.get_value(
                                               "Supplier Group", {"is_group": 0}, "name")}).insert(ignore_permissions=True)
                native = {}
                serials = [f"PUT-{index}" for index in range(4)]
                if tracked:
                    batch = batch_name(item, "LOT1")
                    frappe.get_doc({"doctype": "Batch", "batch_id": batch, "item": item}).insert(ignore_permissions=True)
                    native = {"use_serial_batch_fields": 1, "serial_no": "\n".join(serials), "batch_no": batch}
                receipt = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                          "currency": frappe.db.get_value("Company", company, "default_currency"),
                                          "conversion_rate": 1, "items": [{"item_code": item, "qty": 4, "received_qty": 4,
                                                                          "rate": 10, "warehouse": hold.name, **native,
                                                                          "uom": uom, "stock_uom": uom, "conversion_factor": 1}]})
                receipt.flags.ignore_permissions = True
                receipt.insert()
                receipt.submit()
        route = {"company_id": COMPANY_A, "warehouse_id": WAREHOUSE_A1, "receipt": receipt.name,
                     "receipt_detail": receipt.items[0].name, "product_id": product, "location_id": LOCATION_A1_A01}
        ref = str(uuid4())
        body = dict(route, quantity=2, operation_ref=ref)
        if tracked:
            body.update(serial_numbers=serials[:2], batch_number="LOT1")
        with patch.dict(frappe.conf, {api.PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold.name}}}):
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(api.putaway_sources(COMPANY_A, WAREHOUSE_A1, receipt.name)["lines"][0]["product_id"], product)
                self.assertEqual(api.preview_putaway(**route)["remaining"], 4)
                if tracked:
                    with self.assertRaises(AccessError):
                        api.confirm_putaway(dict(body, batch_number="LOT2"))
                    with self.assertRaises(AccessError):
                        api.confirm_putaway(dict(body, serial_numbers=["UNKNOWN", serials[0]]))
                confirmed = api.confirm_putaway(body)
                self.assertEqual(confirmed, api.confirm_putaway(body))
                self.assertEqual(confirmed, api.putaway_result(COMPANY_A, WAREHOUSE_A1, ref))
                self.assertEqual(api.preview_putaway(**route)["remaining"], 2)
                for warehouse in (hold.name, shelf):
                    self.assertEqual(frappe.db.get_value("Bin", {"warehouse": warehouse, "item_code": item}, "actual_qty"), 2)
                with self.assertRaises(AccessError) as err:
                    api.confirm_putaway(dict(body, quantity=1))
                self.assertEqual(err.exception.code, "idempotency_conflict")
                with self.assertRaises(AccessError):
                    api.confirm_putaway(dict(body, quantity=3, operation_ref=str(uuid4())))
                if tracked:
                    with self.assertRaises(AccessError) as err:
                        api.confirm_putaway(dict(body, serial_numbers=serials[2:]))
                    self.assertEqual(err.exception.code, "idempotency_conflict")
                    with self.assertRaises(AccessError):
                        api.confirm_putaway(dict(body, operation_ref=str(uuid4())))
                    body["serial_numbers"] = serials[2:]
                api.confirm_putaway(dict(body, location_id=LOCATION_A1_B03, operation_ref=str(uuid4())))
                self.assertEqual(api.preview_putaway(**route)["remaining"], 0)
                self.assertEqual(frappe.db.count(api.DOCTYPE, {"source_receipt": receipt.name}), 2)
            with acting_as(VIEWER), self.assertRaises(AccessError):
                api.putaway_result(COMPANY_A, WAREHOUSE_A1, ref)
