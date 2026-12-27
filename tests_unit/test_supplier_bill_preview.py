from decimal import Decimal
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import suppliers
from smartstock.fixture_data import COMPANY_A


class TestSupplierBillPreview(unittest.TestCase):
    order_id = "11111111-1111-4111-8111-111111111111"

    def test_scoped_preview_never_reads_or_posts_for_an_unapproved_role_or_disabled_company(self):
        body = {"company_id": COMPANY_A, "order_id": self.order_id,
                "lines": [{"receipt_line_id": "LOT-A-LINE", "quantity": 2}]}
        for capabilities, profile in ((("view_catalog",), {COMPANY_A: True}),
                                      (("manage_invoices",), {COMPANY_A: "true"})):
            with (
                patch.object(suppliers, "require_company_access", return_value=SimpleNamespace(
                    company_id=COMPANY_A, capabilities=capabilities)),
                patch.object(suppliers.frappe, "conf", {suppliers.SUPPLIER_BILL_PREVIEW_PROFILE: profile}, create=True),
                patch.object(suppliers, "_receipts", side_effect=AssertionError("Unauthorized receipt read")),
                self.assertRaises(suppliers.AccessError) as denied,
            ):
                suppliers.preview_supplier_bill(body)
            self.assertEqual(denied.exception.code, "permission_denied")

    def test_partial_lot_preview_uses_exact_reference_without_invoice_or_stock_writes(self):
        body = {"company_id": COMPANY_A, "order_id": self.order_id,
                "lines": [{"receipt_line_id": "LOT-A-LINE", "quantity": 2}]}
        access = SimpleNamespace(company_id=COMPANY_A, erpnext_company="Native A", capabilities=("manage_invoices",))
        db = Mock()
        db.exists.return_value = None
        db.get_value.side_effect = [SimpleNamespace(status="partial", invoice_reference=None,
                                                  invoice_amount=0, purchase_invoice=None), "EUR"]
        native = [{"receipt_line_id": "LOT-A-LINE", "stock_entry": "LOT-A", "qty": Decimal(6), "rate": Decimal("110.00")}]
        with (
            patch.object(suppliers, "require_company_access", return_value=access),
            patch.object(suppliers.frappe, "conf", {suppliers.SUPPLIER_BILL_PREVIEW_PROFILE: {COMPANY_A: True}}, create=True),
            patch.object(suppliers.frappe, "db", db, create=True),
            patch.object(suppliers, "_receipts", return_value=[{"stock_entry": "LOT-A"}]),
            patch.object(suppliers.payables, "posted_receipt_bill_lines", return_value=native) as read,
            patch.object(suppliers.frappe, "get_doc", side_effect=AssertionError("Preview posted a document"), create=True),
        ):
            result = suppliers.preview_supplier_bill(body)
        self.assertEqual((result["receipt_subtotal"], result["currency"], result["posted"]), ("220.00", "EUR", False))
        self.assertEqual(result["lines"][0]["stock_entry"], "LOT-A")
        read.assert_called_once_with(access, [{"stock_entry": "LOT-A"}], for_update=False)
        db.set_value.assert_not_called()
        db.commit.assert_not_called()

    def test_legacy_preview_holds_if_order_has_a_partial_bill_register(self):
        body = {"company_id": COMPANY_A, "order_id": self.order_id,
                "lines": [{"receipt_line_id": "LOT-A-LINE", "quantity": 2}]}
        access = SimpleNamespace(company_id=COMPANY_A, capabilities=("manage_invoices",))
        db = Mock()
        db.get_value.return_value = SimpleNamespace(status="partial", invoice_reference=None, invoice_amount=0,
                                                    purchase_invoice=None)
        db.exists.return_value = "fixture-partial-claim"
        with (
            patch.object(suppliers, "require_company_access", return_value=access),
            patch.object(suppliers.frappe, "conf", {suppliers.SUPPLIER_BILL_PREVIEW_PROFILE: {COMPANY_A: True}}, create=True),
            patch.object(suppliers.frappe, "db", db, create=True),
            patch.object(suppliers, "_receipts", side_effect=AssertionError("Read legacy balances after a partial bill")),
            self.assertRaises(suppliers.AccessError) as blocked,
        ):
            suppliers.preview_supplier_bill(body)
        self.assertEqual(blocked.exception.code, "invoice_reconciliation_pending")
