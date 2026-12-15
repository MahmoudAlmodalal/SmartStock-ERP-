"""Restore snapshot checks require native identities, not just totals."""

from types import SimpleNamespace as Row
import unittest
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import restore_tracked_fixture as fixture


class TestRestoreTrackedFixture(unittest.TestCase):
    def setUp(self):
        self.local = Row(site="fixture-ci-a.smartstock.localhost")
        self.db = Mock()
        self.get_all = Mock(side_effect=self.read_native_rows)
        self.db.get_value.side_effect = self.get_value
        self.ledger = []
        self.entries = {}
        for index, (serial, lot, _ref) in enumerate(fixture.PAIRS):
            bundle = f"bundle-{index}"
            self.ledger.append(Row(name=f"ledger-{index}", voucher_no=f"receipt-{index}", voucher_type="Stock Entry",
                                   warehouse="shelf", actual_qty=1, stock_value_difference=10, serial_and_batch_bundle=bundle))
            self.entries[bundle] = Row(serial_no=serial, batch_no=fixture.batch_name("item", lot), qty=1)
        for name, value in (("local", self.local), ("db", self.db), ("get_all", self.get_all)):
            self.enterContext(patch.object(fixture.frappe, name, value, create=True))

    def get_value(self, doctype, filters, fields, *, as_dict=False):
        if doctype == "SmartStock Company":
            self.assertEqual(filters, fixture.COMPANY_A)
            return "Fixture Company A"
        if doctype == "SmartStock Location":
            self.assertEqual(filters["warehouse"], fixture.WAREHOUSE_A1)
            self.assertEqual(filters["name"], fixture.LOCATION_A1_A01)
            return "shelf"
        if doctype == "SmartStock Company Product":
            self.assertEqual(filters["company"], fixture.COMPANY_A)
            return Row(name="product", item="item")
        if doctype == "Company":
            self.assertEqual(filters, "Fixture Company A")
            return "EUR"
        if doctype == "Batch":
            self.assertEqual(filters["item"], "item")
            return Row(expiry_date=fixture.EXPIRY)
        self.fail(f"Unexpected fixture query: {doctype}")

    def read_native_rows(self, doctype, *, filters, fields):
        if doctype == "Stock Ledger Entry":
            self.assertEqual(filters, {"company": "Fixture Company A", "item_code": "item", "is_cancelled": 0})
            return self.ledger
        self.assertEqual(doctype, "Serial and Batch Entry")
        self.assertEqual(filters["parenttype"], "Serial and Batch Bundle")
        return [self.entries[filters["parent"]]]

    def test_same_quantity_and_lots_but_swapped_pair_is_refused(self):
        source = fixture.tracked_snapshot()
        self.local.site = "restore-ci-test.smartstock.localhost"
        self.assertEqual(source, fixture.tracked_snapshot())
        self.assertEqual(source["count"], 2)
        first, second = self.entries.values()
        first.batch_no, second.batch_no = second.batch_no, first.batch_no
        with self.assertRaisesRegex(ValueError, "links do not match"):
            fixture.tracked_snapshot()

    def test_replacement_voucher_changes_fingerprint_even_with_unchanged_links(self):
        source = fixture.tracked_snapshot()
        self.local.site = "restore-ci-test.smartstock.localhost"
        self.ledger[0].voucher_no = "replacement-voucher"
        target = fixture.tracked_snapshot()
        self.assertEqual(source["count"], target["count"])
        self.assertNotEqual(source["sha256"], target["sha256"])

    def test_refuses_other_sites_before_any_reads_and_never_seeds_a_restore(self):
        self.local.site = "production.example.invalid"
        with self.assertRaisesRegex(ValueError, "disposable"):
            fixture.tracked_snapshot()
        self.local.site = "restore-ci-test.smartstock.localhost"
        with self.assertRaisesRegex(ValueError, "disposable"):
            fixture.seed_tracked()
        self.db.get_value.assert_not_called()
        self.get_all.assert_not_called()
