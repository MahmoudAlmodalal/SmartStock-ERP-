"""Validate acknowledgement and conflict paths without loading ERPNext."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock.access import AccessError
from smartstock.fixture_data import COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A, PRODUCT_B
from smartstock.stock_count import COUNT, count_stock


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.request = {
            "company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
            "counted_quantity": 7, "operation_reference": "saved-count",
        }
        db = Mock()
        self.changes = Mock()
        record = SimpleNamespace(name="count-1", location=LOCATION_A1_A01, product=PRODUCT_A,
                                 system_quantity=5, counted_quantity=7, difference=2, stock_entry="entry-1")
        self.enterContext(patch("smartstock.stock_count._counter", return_value=SimpleNamespace(company_id=COMPANY_A)))
        self.enterContext(patch("smartstock.stock_count.frappe.db", db, create=True))
        self.find = self.enterContext(patch("smartstock.stock_count.frappe.get_all", return_value=["count-1"], create=True))
        self.get = self.enterContext(patch("smartstock.stock_count.frappe.get_doc", return_value=record, create=True))
        self.enterContext(patch("smartstock.stock_count._record_audit", self.changes))

    def test_exact_request_returns_saved_entry_without_a_new_audit(self):
        response = count_stock(self.request | {"counted_quantity": "7"})
        self.assertEqual((response["count_id"], response["stock_entry"], response["replayed"]), ("count-1", "entry-1", True))
        self.find.assert_called_once_with(COUNT, filters={"count_key": COMPANY_A + ":saved-count"}, pluck="name")
        self.get.assert_called_once_with(COUNT, "count-1")
        self.changes.assert_not_called()

    def test_a_changed_quantity_shelf_or_product_is_rejected(self):
        for changed in ({"counted_quantity": 8}, {"location_id": LOCATION_A1_B03}, {"product_id": PRODUCT_B}):
            with self.subTest(changed=changed), self.assertRaises(AccessError) as error:
                count_stock(self.request | changed)
            self.assertEqual((error.exception.code, error.exception.status), ("idempotency_conflict", 409))
        self.changes.assert_not_called()
