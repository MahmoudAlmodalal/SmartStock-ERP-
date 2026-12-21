"""Stock count tests. Run on a fixture site: bench run-tests --app smartstock."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, COMPANY_B, LOCATION_A1_A01, LOCATION_A1_B03, LOCATION_A2_A01, OWNER, PRODUCT_A, PRODUCT_B, VIEWER
from smartstock.members import AUDIT
from smartstock.stock_count import COUNT, SUPERVISED_COUNT_PROFILE, count_stock, list_counts
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_picking import reserved_orders
from smartstock.test_receiving import signed_in_as


def ledger():
    return frappe.db.count("Stock Ledger Entry")


def count(quantity, ref, location=LOCATION_A1_A01):
    return count_stock({"company_id": COMPANY_A, "location_id": location, "product_id": PRODUCT_A, "counted_quantity": quantity, "operation_reference": ref})


class TestStockCount(IntegrationTestCase):
    def test_a_surplus_and_a_shortage_are_posted_once_and_the_balance_equals_the_count(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            up = count(8, "c1")
            self.assertEqual((up["system_quantity"], up["counted_quantity"], up["difference"]), (5, 8, 3))
            self.assertEqual(balance()[0], "8")
            down = count(6, "c2")
            self.assertEqual((down["system_quantity"], down["difference"]), (8, -2))
            self.assertEqual(balance()[0], "6")
            self.assertEqual(frappe.db.get_value("Stock Entry", down["stock_entry"], "stock_entry_type"), "Material Issue")

    def test_supervised_profile_blocks_new_legacy_writes_but_retains_exact_history(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            with patch.dict(frappe.conf, {SUPERVISED_COUNT_PROFILE: {COMPANY_B: True}}):
                saved = count(6, "legacy-before-supervision")
            before = (ledger(), balance(), frappe.db.count(COUNT), frappe.db.count(AUDIT))
            with patch.dict(frappe.conf, {SUPERVISED_COUNT_PROFILE: {COMPANY_A: True}}):
                self.assertEqual(code(self, lambda: count(9, "new-supervised")), "count_review_required")
                self.assertEqual(code(self, lambda: count(6, "new-match")), "count_review_required")
                self.assertEqual(code(self, lambda: count(7, "legacy-before-supervision")), "idempotency_conflict")
                replay = count(6, "legacy-before-supervision")
                self.assertTrue(replay["replayed"])
                self.assertEqual(replay["stock_entry"], saved["stock_entry"])
                self.assertEqual(list_counts(COMPANY_A)["counts"][0]["count_id"], saved["count_id"])
            self.assertEqual((ledger(), balance(), frappe.db.count(COUNT), frappe.db.count(AUDIT)), before)

    def test_a_count_that_matches_posts_nothing(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(4)
            moves = ledger()
            result = count(4, "c3")
            self.assertEqual((result["difference"], result["stock_entry"]), (0, None))
            self.assertEqual(ledger(), moves)

    def test_a_repeat_with_the_same_reference_posts_no_second_correction(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            first = count(7, "c4")
            moves = ledger()
            again = count(7, "c4")
            self.assertTrue(again["replayed"])
            self.assertEqual((again["count_id"], again["stock_entry"]), (first["count_id"], first["stock_entry"]))
            self.assertEqual((ledger(), balance()[0]), (moves, "7"))

    def test_a_count_reference_cannot_be_reused_for_a_different_quantity_shelf_or_product(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            request = {
                "company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
                "counted_quantity": 7, "operation_reference": "count-conflict",
            }
            first = count_stock(request)
            self.assertEqual((first["company_id"], first["operation_reference"]), (COMPANY_A, "count-conflict"))
            audit_filters = {"company": COMPANY_A, "membership": first["count_id"], "action": "stock_counted"}
            moves = ledger()
            for change in (
                {"counted_quantity": 8},
                {"location_id": LOCATION_A1_B03},
                {"product_id": PRODUCT_B},
            ):
                with self.subTest(change=change):
                    self.assertEqual(code(self, lambda: count_stock(request | change)), "idempotency_conflict")
            replay = count_stock(request | {"counted_quantity": "7"})
            self.assertTrue(replay["replayed"])
            self.assertEqual((replay["company_id"], replay["operation_reference"]), (COMPANY_A, "count-conflict"))
            self.assertEqual((replay["count_id"], replay["stock_entry"]), (first["count_id"], first["stock_entry"]))
            self.assertEqual((ledger(), balance()[0]), (moves, "7"))
            self.assertEqual(frappe.db.count(COUNT, {"company": COMPANY_A, "operation_reference": "count-conflict"}), 1)
            self.assertEqual(frappe.db.count(AUDIT, audit_filters), 1)

    def test_an_empty_shelf_can_be_counted_up_and_a_count_below_the_reservation_is_refused(self):
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(count(3, "c5", LOCATION_A1_B03)["difference"], 3)
            reserved_orders("501-1\ti1\t2026-12-01\tRAM-001\t3")
            on_hand, reserved, _free = balance()
            moves = ledger()
            self.assertEqual(code(self, lambda: count(int(reserved) - 1, "c6")), "count_below_reserved")
            self.assertEqual((ledger(), balance()[0]), (moves, on_hand))
            self.assertEqual(count(int(reserved), "c7")["counted_quantity"], int(reserved))

    def test_count_history_distinguishes_matching_shelf_codes_across_warehouses(self):
        with signed_in_as(ADMINISTRATOR):
            north = count(0, "north-history", LOCATION_A1_A01)
            south = count(0, "south-history", LOCATION_A2_A01)
            rows = {r["count_id"]: r for r in list_counts(COMPANY_A)["counts"]}
            self.assertEqual((rows[north["count_id"]]["warehouse_name"], rows[north["count_id"]]["location_code"], rows[north["count_id"]]["sku"]),
                             ("North Receiving", "A-01", "RAM-001"))
            self.assertEqual((rows[south["count_id"]]["warehouse_name"], rows[south["count_id"]]["location_code"], rows[south["count_id"]]["sku"]),
                             ("South Receiving", "A-01", "RAM-001"))
            filtered = list_counts(COMPANY_A, LOCATION_A1_A01)["counts"]
            self.assertEqual([r["count_id"] for r in filtered], [north["count_id"]])

    def test_bad_input_and_other_roles_are_refused_and_the_list_shows_the_quantity_now(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            for bad in (-1, 1.5, "x", True, None):
                self.assertEqual(code(self, lambda bad=bad: count(bad, "c8")), "validation_error")
            self.assertEqual(code(self, lambda: count_stock({"company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A, "counted_quantity": 1})), "validation_error")
            count(9, "c9")
            row = list_counts(COMPANY_A)["counts"][0]
            self.assertEqual((row["counted_quantity"], row["quantity_now"]), (9, 9))
        with signed_in_as(OWNER):
            self.assertEqual(code(self, lambda: count(1, "c10")), "permission_denied")
        with signed_in_as(VIEWER):
            self.assertEqual(code(self, lambda: list_counts(COMPANY_A)), "permission_denied")
