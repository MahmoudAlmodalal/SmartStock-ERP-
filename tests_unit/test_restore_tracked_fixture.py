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
        self.vouchers = {}
        self.details = {}
        self.detail_bundles = {}
        self.bundles = {}
        self.cards = {}
        self.db.exists.side_effect = self.exists
        for index, (serial, lot, ref) in enumerate(fixture.PAIRS):
            bundle = f"bundle-{index}"
            voucher, detail = f"receipt-{index}", f"detail-{index}"
            self.vouchers[ref] = voucher
            self.details[detail] = voucher
            self.ledger.append(Row(name=f"ledger-{index}", voucher_no=voucher, voucher_type="Stock Entry",
                                   voucher_detail_no=detail, warehouse="shelf", actual_qty=1,
                                   stock_value_difference=10, serial_and_batch_bundle=bundle))
            native_lot = fixture.batch_name("item", lot)
            self.entries[bundle] = Row(serial_no=serial, batch_no=native_lot, qty=1)
            self.detail_bundles[detail] = bundle
            self.bundles[bundle] = {"name": bundle, "company": "Fixture Company A", "item_code": "item",
                                    "warehouse": "shelf", "voucher_type": "Stock Entry", "voucher_no": voucher,
                                    "voucher_detail_no": detail, "type_of_transaction": "Inward",
                                    "docstatus": 1, "is_cancelled": 0, "is_rejected": 0, "total_qty": 1}
            self.cards[serial] = {"name": serial, "company": "Fixture Company A", "item_code": "item",
                                  "warehouse": "shelf", "status": "Active", "batch_no": native_lot}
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
        if doctype == fixture.RECEIPT:
            self.assertEqual(filters, {"company": fixture.COMPANY_A, "warehouse": fixture.WAREHOUSE_A1,
                                       "location": fixture.LOCATION_A1_A01, "product": "product",
                                       "actor": fixture.BOTH_RECEIVER, "operation_ref": filters["operation_ref"]})
            return self.vouchers.get(filters["operation_ref"])
        if doctype == "Batch":
            self.assertEqual(filters["item"], "item")
            return Row(expiry_date=fixture.EXPIRY)
        self.fail(f"Unexpected fixture query: {doctype}")

    def exists(self, doctype, filters):
        name = filters["name"]
        if doctype == "Serial and Batch Bundle":
            return bool(self.bundles.get(name)) and self.bundles[name] == filters
        if doctype == "Serial No":
            return bool(self.cards.get(name)) and self.cards[name] == filters
        self.assertEqual(doctype, "Stock Entry Detail")
        if "serial_and_batch_bundle" in filters:
            self.assertEqual(set(filters), {"name", "serial_and_batch_bundle"})
            return self.detail_bundles.get(name) == filters["serial_and_batch_bundle"]
        self.assertEqual(filters, {"name": filters["name"], "parent": filters["parent"], "parenttype": "Stock Entry",
                                   "parentfield": "items", "item_code": "item", "t_warehouse": "shelf"})
        return self.details.get(filters["name"]) == filters["parent"]

    def read_native_rows(self, doctype, *, filters, fields):
        if doctype == "Stock Ledger Entry":
            self.assertEqual(filters, {"company": "Fixture Company A", "item_code": "item", "is_cancelled": 0})
            return self.ledger
        self.assertEqual(doctype, "Serial and Batch Entry")
        self.assertEqual(filters, {"parent": filters["parent"], "parenttype": "Serial and Batch Bundle",
                                   "parentfield": "entries", "docstatus": 1})
        return [self.entries[filters["parent"]]]

    def test_same_quantity_and_lots_but_swapped_pair_is_refused(self):
        source = fixture.tracked_snapshot()
        self.local.site = "restore-ci-test.smartstock.localhost"
        self.assertEqual(source, fixture.tracked_snapshot())
        self.assertEqual(source["count"], 2)
        first, second = self.entries.values()
        first.batch_no, second.batch_no = second.batch_no, first.batch_no
        with self.assertRaisesRegex(ValueError, "does not match this receipt line"):
            fixture.tracked_snapshot()

    def test_replacement_voucher_changes_fingerprint_even_with_unchanged_links(self):
        source = fixture.tracked_snapshot()
        self.local.site = "restore-ci-test.smartstock.localhost"
        self.ledger[0].voucher_no = "replacement-voucher"
        with self.assertRaisesRegex(ValueError, "registered receipt"):
            fixture.tracked_snapshot()
        self.vouchers[fixture.PAIRS[0][2]] = "replacement-voucher"
        self.details[self.ledger[0].voucher_detail_no] = "replacement-voucher"
        self.bundles[self.ledger[0].serial_and_batch_bundle]["voucher_no"] = "replacement-voucher"
        target = fixture.tracked_snapshot()
        self.assertEqual(source["count"], target["count"])
        self.assertNotEqual(source["sha256"], target["sha256"])

    def test_whole_valid_serial_lot_pairs_cannot_swap_between_registered_receipts(self):
        self.ledger[0].serial_and_batch_bundle, self.ledger[1].serial_and_batch_bundle = (
            self.ledger[1].serial_and_batch_bundle, self.ledger[0].serial_and_batch_bundle,
        )
        with self.assertRaisesRegex(ValueError, "does not match this receipt line"):
            fixture.tracked_snapshot()

    def test_fails_when_a_ledger_claims_the_other_receipts_native_child(self):
        self.ledger[0].voucher_detail_no = self.ledger[1].voucher_detail_no
        with self.assertRaisesRegex(ValueError, "registered receipt"):
            fixture.tracked_snapshot()

    def test_does_not_accept_lot_text_without_the_exact_item_namespace(self):
        first = next(iter(self.entries.values()))
        first.batch_no = fixture.PAIRS[0][1]
        with self.assertRaisesRegex(ValueError, "native namespace"):
            fixture.tracked_snapshot()

    def test_matching_entries_do_not_pass_if_bundle_is_cancelled_or_points_to_another_line(self):
        bundle = self.bundles[self.ledger[0].serial_and_batch_bundle]
        for field, value in (("is_cancelled", 1), ("docstatus", 0), ("voucher_detail_no", "detail-1"),
                             ("type_of_transaction", "Outward"), ("is_rejected", 1), ("total_qty", 2)):
            with self.subTest(field=field), patch.dict(bundle, {field: value}):
                with self.assertRaisesRegex(ValueError, "submitted for this exact inbound receipt line"):
                    fixture.tracked_snapshot()

    def test_requires_native_receipt_to_link_back_to_the_same_bundle(self):
        self.detail_bundles["detail-0"] = "bundle-1"
        with self.assertRaisesRegex(ValueError, "link back to the ledger bundle"):
            fixture.tracked_snapshot()

    def test_requires_serial_card_in_same_shelf_and_lot_and_active(self):
        card = self.cards[fixture.PAIRS[0][0]]
        for field, value in (("status", "Delivered"), ("warehouse", "quarantine"), ("batch_no", "other-lot"),
                             ("company", "another company")):
            with self.subTest(field=field), patch.dict(card, {field: value}):
                with self.assertRaisesRegex(ValueError, "active at this shelf in the matching lot"):
                    fixture.tracked_snapshot()

    def test_refuses_other_sites_before_any_reads_and_never_seeds_a_restore(self):
        self.local.site = "production.example.invalid"
        with self.assertRaisesRegex(ValueError, "disposable"):
            fixture.tracked_snapshot()
        self.local.site = "restore-ci-test.smartstock.localhost"
        with self.assertRaisesRegex(ValueError, "disposable"):
            fixture.seed_tracked()
        self.db.get_value.assert_not_called()
        self.get_all.assert_not_called()
