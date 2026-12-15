import unittest
from decimal import Decimal
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import supplier_bill_readback as readback, suppliers
from smartstock.fixture_data import COMPANY_A


class TestSupplierBillReadback(unittest.TestCase):
    order_id = "11111111-1111-4111-8111-111111111111"

    def setUp(self):
        self.access = Row(company_id=COMPANY_A, erpnext_company="Native A", capabilities=("manage_invoices",))
        self.db = Mock()
        self.db.get_value.return_value = Row(supplier="ss-supplier", purchase_invoice="INV", invoice_reference="BILL1")
        self.db.get_values.return_value = [Row(invoice_line_id="I1", receipt_line_id="R1", stock_entry="S1",
                                              billed_quantity=2, unit_rate="10.00", currency="EUR")]
        self.items = [Row(name="I1", item_code="RAM", qty=2, rate=10)]
        self.originals = [{"receipt_line_id": "R1", "stock_entry": "S1", "item_code": "RAM", "product_id": "P1",
                           "qty": Decimal(2), "rate": Decimal(10)}]
        self.products = Mock(return_value=[Row(name="P1", item="RAM", sku="RAM-07")])
        for shim in (patch.object(readback, "require_company_access", return_value=self.access),
                     patch.object(readback.frappe, "db", self.db, create=True),
                     patch.object(readback.frappe, "get_all", self.products, create=True),
                     patch.object(readback, "_verified_native_items", return_value=("EUR", self.items)),
                     patch.object(suppliers, "_receipts", return_value=[{"stock_entry": "S1"}]),
                     patch.object(readback.payables, "posted_receipt_bill_lines", return_value=self.originals)):
            shim.start()
            self.addCleanup(shim.stop)

    def test_verifies_known_child_allocation_without_writing_or_returning_all_bill_coverage(self):
        result = readback.invoice_lot_evidence(COMPANY_A, self.order_id)
        self.assertEqual(result, {"order_id": self.order_id, "scope": "linked_invoice_only", "status": "verified",
                                 "purchase_invoice": "INV", "currency": "EUR", "lines": [
                                     {"stock_entry": "S1", "receipt_line_id": "R1", "item_code": "RAM", "sku": "RAM-07",
                                      "quantity": 2, "unit_rate": "10", "posted_on": None, "shelf_code": None}]})
        self.products.assert_called_once_with("SmartStock Company Product",
                                              filters={"company": COMPANY_A, "name": ["in", ["P1"]]},
                                              fields=["name", "item", "sku"])
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()
        self.assertEqual(self.db.get_value.call_args.args[1], {"name": self.order_id, "company": COMPANY_A})

    def test_a_missing_or_mismatched_label_keeps_the_verified_native_item(self):
        for products in ([], [Row(name="P1", item="OTHER", sku="WRONG-SKU")], [Row(name="P1", item="RAM", sku="")]):
            self.products.return_value = products
            result = readback.invoice_lot_evidence(COMPANY_A, self.order_id)
            self.assertEqual(result["status"], "verified")
            self.assertEqual({"sku": result["lines"][0]["sku"], "item_code": result["lines"][0]["item_code"]},
                             {"sku": None, "item_code": "RAM"})

    def test_origin_shelf_needs_the_original_native_target_and_same_company(self):
        self.originals[0].update(location_id="L1", target_warehouse="A-01 - SSA", posted_on="2026-12-14")
        for owned, target, expected in ((["W1"], "A-01 - SSA", "A-01"),
                                        (["W1"], "Other shelf", None),
                                        ([], "A-01 - SSA", None)):
            self.products.side_effect = lambda doctype, **_: {
                "SmartStock Company Product": [Row(name="P1", item="RAM", sku="RAM-07")],
                "SmartStock Location": [Row(name="L1", warehouse="W1", erpnext_warehouse=target, location_code="A-01")],
                "SmartStock Warehouse": owned,
            }[doctype]
            result = readback.invoice_lot_evidence(COMPANY_A, self.order_id)
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["lines"][0]["posted_on"], "2026-12-14")
            self.assertEqual(result["lines"][0]["shelf_code"], expected)
        self.products.assert_any_call("SmartStock Warehouse", filters={"company": COMPANY_A, "name": ["in", ["W1"]]}, pluck="name")

    def test_missing_or_stale_links_do_not_mean_unbilled(self):
        stored = self.db.get_values.return_value[0]
        for data in ([], [Row(**{**vars(stored), "stock_entry": "wrong"})], [Row(**{**vars(stored), "unit_rate": "11"})],
                     [Row(**{**vars(stored), "billed_quantity": 3})]):
            self.db.get_values.return_value = data
            self.assertEqual(readback.invoice_lot_evidence(COMPANY_A, self.order_id),
                             {"order_id": self.order_id, "scope": "linked_invoice_only", "status": "unverified"})

    def test_warehouse_staff_cannot_read_purchase_invoice_references(self):
        self.access.capabilities = ("view_catalog",)
        with self.assertRaises(readback.AccessError) as error:
            readback.invoice_lot_evidence(COMPANY_A, self.order_id)
        self.assertEqual(error.exception.code, "permission_denied")
        self.db.get_value.assert_not_called()
        self.products.assert_not_called()
