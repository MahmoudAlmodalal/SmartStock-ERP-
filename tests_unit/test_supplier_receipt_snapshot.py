"""Supplier receipt mutations must read the ledger after taking the order lock."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import suppliers
from smartstock.fixture_data import COMPANY_A, LOCATION_A1_A01, PRODUCT_A


class TestSupplierReceiptSnapshot(unittest.TestCase):
    order = "11111111-1111-4111-8111-111111111111"

    def test_replay_sees_a_receipt_committed_while_waiting_and_does_not_post(self):
        attempt = {"location": LOCATION_A1_A01, "stock_entry": "saved-entry",
                   "reference": "same-reference", "lines": {PRODUCT_A: 2}}
        body = {"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01,
                "reference": "same-reference", "lines": [{"product_id": PRODUCT_A, "quantity": 2}]}
        fresh = {"status": "partial", "stock_entry": "later-entry"}
        with (
            patch.object(suppliers, "_manager", return_value=SimpleNamespace(company_id=COMPANY_A)),
            patch.object(suppliers.frappe, "db", Mock(), create=True),
            patch.object(suppliers, "_locked_order", return_value=SimpleNamespace(name=self.order, status="partial")),
            patch.object(suppliers, "_receipts", side_effect=lambda _order, *, for_update=False: [attempt] if for_update else []),
            patch.object(suppliers, "_order_row", return_value=fresh) as result,
            patch.object(suppliers, "_receipt_lines", side_effect=AssertionError("replay reached posting work")),
            patch.object(suppliers.frappe, "get_doc", side_effect=AssertionError("replay wrote a document"), create=True),
        ):
            self.assertEqual(suppliers.receive_supplier_order(body),
                             {**fresh, "receipt_stock_entry": "saved-entry",
                              "receipt_company_id": COMPANY_A, "receipt_reference": "same-reference"})
        result.assert_called_once_with(self.order, for_update=True)

    def test_a_malformed_retry_does_not_acknowledge_or_post_a_delivery(self):
        line = {"product_id": PRODUCT_A, "quantity": 1}
        body = {"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01,
                "reference": "same-reference"}
        with (
            patch.object(suppliers, "_manager", return_value=SimpleNamespace(company_id=COMPANY_A)),
            patch.object(suppliers.frappe, "db", Mock(), create=True),
            patch.object(suppliers, "_locked_order", return_value=SimpleNamespace(name=self.order, status="partial")),
            patch.object(suppliers, "_receipts", side_effect=AssertionError("malformed retry reached replay lookup")),
            patch.object(suppliers.frappe, "get_doc", side_effect=AssertionError("malformed retry wrote a document"), create=True),
        ):
            for malformed in (None, [], [line, line], [line, None], [{**line, "quantity": True}],
                              [{**line, "quantity": 1.0}], [{**line, "note": "invalid"}]):
                with self.subTest(malformed=malformed), self.assertRaises(suppliers.AccessError) as denied:
                    suppliers.receive_supplier_order({**body, "lines": malformed})
                self.assertEqual((denied.exception.code, denied.exception.status), ("validation_error", 400))

    def test_receiving_everything_open_counts_a_concurrent_partial_delivery(self):
        with (
            patch.object(suppliers, "_lines", return_value=[(PRODUCT_A, 5)]) as lines,
            patch.object(suppliers, "_received", side_effect=lambda _order, *, for_update=False: {PRODUCT_A: 2} if for_update else {}) as received,
        ):
            self.assertEqual(suppliers._receipt_lines(self.order, None), {PRODUCT_A: 3})
        lines.assert_called_once_with(self.order, for_update=True)
        received.assert_called_once_with(self.order, for_update=True)

    def test_a_new_reference_cannot_claim_a_completed_orders_receipt(self):
        body = {"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01,
                "reference": "new-delivery", "lines": [{"product_id": PRODUCT_A, "quantity": 2}]}
        with (
            patch.object(suppliers, "_manager", return_value=SimpleNamespace(company_id=COMPANY_A)),
            patch.object(suppliers.frappe, "db", Mock(), create=True),
            patch.object(suppliers, "_locked_order", return_value=SimpleNamespace(name=self.order, status="received")),
            patch.object(suppliers, "_receipts", return_value=[]),
            patch.object(suppliers, "_order_row", return_value={"status": "received", "stock_entry": "other-entry"}),
            patch.object(suppliers.frappe, "get_doc", side_effect=AssertionError("closed order wrote a document"), create=True),
        ):
            with self.assertRaises(suppliers.AccessError) as denied:
                suppliers.receive_supplier_order(body)
            self.assertEqual((denied.exception.code, denied.exception.status), ("receipt_exceeds_order", 409))
