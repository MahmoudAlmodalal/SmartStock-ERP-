"""Warehouse scope and concurrent revocation checks without a running site."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import fulfillment_access as scope
from smartstock.access import AccessError


def reservation(shelf, qty=1, company="A"):
    return SimpleNamespace(warehouse=shelf, item_code="RAM", reserved_qty=qty, company=company, delivered_qty=0)


class TestFulfillmentScope(unittest.TestCase):
    def setUp(self):
        self.access = SimpleNamespace(
            actor="picker", company_id="A", erpnext_company="A", capabilities=("pick_orders", "dispatch_orders")
        )
        self.order = SimpleNamespace(company="A", sales_order="SO", status="confirmed", lines=[SimpleNamespace(quantity=1)])
        self.record = [{"shelf": "A-01", "location_id": "S1", "item_code": "RAM", "quantity": 1}]
        shelves = patch.object(scope, "_assigned_shelves", return_value={"A-01": "S1"})
        self.shelves = shelves.start()
        self.addCleanup(shelves.stop)

    def check(self, record, reservations):
        scope.check_assignment(self.access, self.order, record, reservations, "staging")

    def test_all_sources_must_be_assigned_even_if_only_one_line_is_requested(self):
        self.check([], [reservation("A-01")])
        with self.assertRaises(AccessError):
            self.check([], [reservation("A-01"), reservation("B-01")])
        with self.assertRaises(AccessError):
            self.check([], [reservation("A-01", company="B")])
        self.order.company = "B"
        with self.assertRaises(AccessError):
            self.check([], [reservation("A-01")])

    def test_earlier_pick_stays_in_scope_and_must_match_staging(self):
        self.order.status = "picking"
        self.order.lines[0].quantity = 2
        remaining = [reservation("A-01"), reservation("staging")]
        self.check(self.record, remaining)
        with self.assertRaises(AccessError):
            self.check(self.record, remaining + [reservation("staging")])
        with self.assertRaises(AccessError):
            self.check([{**self.record[0], "shelf": "B-01"}], remaining)
        self.order.status = "picked"
        self.order.lines[0].quantity = 1
        self.check(self.record, [reservation("staging")])
        with self.assertRaises(AccessError):
            self.check(self.record, remaining)
        with self.assertRaises(AccessError):
            self.check([{**self.record[0], "location_id": "other"}], [reservation("staging")])

    def test_no_delegated_dispatch_with_missing_or_previously_delivered_units(self):
        self.order.status = "picked"
        delivered = reservation("staging")
        delivered.delivered_qty = 1
        with self.assertRaises(AccessError):
            self.check(self.record, [delivered])
        self.order.lines[0].quantity = 2
        with self.assertRaises(AccessError):
            self.check(self.record, [reservation("staging")])

    def test_dispatcher_cannot_see_open_picks_or_assume_directly_staged_build_scope(self):
        self.access.capabilities = ("dispatch_orders",)
        with self.assertRaises(AccessError):
            self.check([], [reservation("A-01")])
        self.order.status = "picked"
        with self.assertRaises(AccessError):
            self.check([{**self.record[0], "shelf": "staging"}], [reservation("staging")])

    def test_revoked_while_waiting_for_company_lock(self):
        with (
            patch.object(scope, "require_company_access", return_value=self.access),
            patch.object(scope.frappe, "db", Mock(), create=True) as db,
            patch.object(scope, "_require_company_access", return_value=SimpleNamespace(capabilities=())) as recheck,
        ):
            with self.assertRaises(AccessError):
                scope.operator("A", "pick_orders")
            db.get_value.assert_called_once_with("SmartStock Company", "A", "name", for_update=True)
            recheck.assert_called_once_with("picker", "A", for_update=True)
