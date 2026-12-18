"""Shelf-first warehouse view tests. Run on a fixture site: bench run-tests --app smartstock."""

from datetime import datetime
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.catalog import create_product, update_product
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    COMPANY_B,
    ITEM_A,
    ITEM_B,
    LOCATION_A1_A01,
    LOCATION_A2_A01,
    OWNER,
    PRODUCT_A,
    SINGLE_RECEIVER,
    VIEWER,
    WAREHOUSE_A1,
    WAREHOUSE_B,
)
from smartstock.picking import confirm_pick
from smartstock.stock_reads import list_balances, list_movements, list_products, list_shelf_contents
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, put_stock
from smartstock.test_picking import reserved_orders
from smartstock.test_receiving import signed_in_as


def issue_from_shelf(quantity: int) -> None:
    """Withdraw stock from the fixture shelf with a Material Issue, inside the test transaction."""
    shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
    item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    entry = frappe.get_doc(
        {
            "doctype": "Stock Entry",
            "stock_entry_type": "Material Issue",
            "company": frappe.db.get_value("Warehouse", shelf, "company"),
            "items": [{"item_code": item, "qty": quantity, "s_warehouse": shelf}],
        }
    )
    entry.flags.ignore_permissions = True
    entry.insert()
    entry.submit()


def filled(view):
    return [s for s in view["shelves"] if s["items"]]


class TestShelfContents(IntegrationTestCase):
    def test_the_shelf_totals_match_the_bin_and_the_stock_view(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(6)
            on_hand, reserved, free = balance()
            view = list_shelf_contents(COMPANY_A)
            shelf = next(s for s in view["shelves"] if s["location_code"] == "A-01" and s["items"])
            self.assertEqual(
                (shelf["totals"]["on_hand"], shelf["totals"]["reserved"], shelf["totals"]["available"]),
                (on_hand, reserved, free),
            )
            self.assertEqual((view["totals"]["on_hand"], view["totals"]["available"]), (on_hand, free))
            self.assertEqual(shelf["items"][0]["sku"], "RAM-001")
            self.assertTrue(shelf["items"][0]["name"])

    def test_a_withdrawal_lowers_the_shelf_and_warehouse_totals(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            before = list_shelf_contents(COMPANY_A)["totals"]
            issue_from_shelf(2)
            after = list_shelf_contents(COMPANY_A)["totals"]
            self.assertEqual(int(before["on_hand"]) - int(after["on_hand"]), 2)
            self.assertEqual(int(before["available"]) - int(after["available"]), 2)
            shelf = next(s for s in filled(list_shelf_contents(COMPANY_A)) if s["location_code"] == "A-01")
            self.assertEqual(shelf["totals"]["on_hand"], "3")

    def test_search_matches_a_shelf_code_and_a_sku(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(4)
            by_shelf = list_shelf_contents(COMPANY_A, search="a-01")
            self.assertTrue(by_shelf["shelves"])
            self.assertTrue(all(s["location_code"] == "A-01" for s in by_shelf["shelves"]))
            by_sku = list_shelf_contents(COMPANY_A, search="ram-001")
            self.assertTrue(by_sku["shelves"])
            self.assertTrue(all(i["sku"] == "RAM-001" for s in by_sku["shelves"] for i in s["items"]))
            self.assertEqual(by_sku["totals"]["on_hand"], "4")
            self.assertEqual(list_shelf_contents(COMPANY_A, search="nothing-here")["shelves"], [])

    def test_movement_history_pages_without_repeating_or_adding_another_warehouse(self):
        with signed_in_as(ADMINISTRATOR):
            for quantity in range(1, 13):
                put_stock(quantity, LOCATION_A1_A01)
            put_stock(99, LOCATION_A2_A01)
            parent = frappe.db.get_value("SmartStock Warehouse", WAREHOUSE_A1, "warehouse")
            expected_name = frappe.db.get_value("Warehouse", parent, "warehouse_name")
            self.assertTrue(expected_name)
            with acting_as(SINGLE_RECEIVER):
                latest = list_movements(COMPANY_A, page=1, page_size=10)
                older = list_movements(COMPANY_A, page=2, page_size=10)
                self.assertEqual((latest["total"], older["total"]), (12, 12))
                self.assertEqual((len(latest["movements"]), len(older["movements"])), (10, 2))
                rows = latest["movements"] + older["movements"]
                self.assertEqual(len({row["movement_id"] for row in rows}), 12)
                self.assertEqual({row["location_id"] for row in rows}, {LOCATION_A1_A01})
                self.assertEqual({row["sku"] for row in rows}, {"RAM-001"})
                self.assertEqual({row["warehouse_name"] for row in rows}, {expected_name})
                self.assertEqual({row["location_code"] for row in rows}, {"A-01"})
                self.assertEqual(sorted(int(row["quantity"]) for row in rows), list(range(1, 13)))

    def test_archived_product_remains_identifiable_in_authorized_stock_history(self):
        with signed_in_as(ADMINISTRATOR):
            def location_movements():
                return list_movements(COMPANY_A, product_id=PRODUCT_A, location_id=LOCATION_A1_A01, page_size=100)["movements"]

            # The catalog administrator can prepare stock but has no warehouse assignment.
            with acting_as(SINGLE_RECEIVER):
                prior = {row["movement_id"] for row in location_movements()}
            put_stock(3, LOCATION_A1_A01)
            put_stock(5, LOCATION_A2_A01)
            with acting_as(SINGLE_RECEIVER):
                movement, = [row for row in location_movements() if row["movement_id"] not in prior]
                before_archive = list_products(COMPANY_A, search="RAM-001", active="1")["products"]
            self.assertEqual(movement["quantity"], "3")
            self.assertIn(PRODUCT_A, [row["product_id"] for row in before_archive])
            archived_product = update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "active": 0})
            self.assertFalse(archived_product["active"])
            with acting_as(SINGLE_RECEIVER):
                catalog = list_products(COMPANY_A, search="RAM-001", active="1")["products"]
                ledger = list_movements(COMPANY_A, product_id=PRODUCT_A)["movements"]
            self.assertNotIn(PRODUCT_A, [row["product_id"] for row in catalog])
            archived = next(row for row in ledger if row["movement_id"] == movement["movement_id"])
            self.assertEqual(archived, movement)
            self.assertEqual(archived["sku"], "RAM-001")
            self.assertEqual({row["location_id"] for row in ledger}, {LOCATION_A1_A01})

    def test_movement_time_is_utc_using_the_site_timezone(self):
        with signed_in_as(ADMINISTRATOR):
            shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            ledger_filters = {"warehouse": shelf, "item_code": ITEM_A}
            prior = set(frappe.get_all("Stock Ledger Entry", ledger_filters, pluck="name"))
            put_stock(1)
            current = set(frappe.get_all("Stock Ledger Entry", ledger_filters, pluck="name"))
            movement, = current - prior
            # Pin only the synthetic ledger row; the test has no site settings to reset.
            frappe.db.set_value("Stock Ledger Entry", movement, "posting_datetime", datetime(2026, 7, 1, 0, 30))
            with acting_as(SINGLE_RECEIVER), patch.object(frappe.utils, "get_system_timezone", return_value="Europe/Berlin"):
                result = list_movements(COMPANY_A, location_id=LOCATION_A1_A01, product_id=PRODUCT_A, page_size=100)
            row = next(r for r in result["movements"] if r["movement_id"] == movement)
            self.assertEqual(row["posted_at"], "2026-06-30T22:30:00Z")

    def test_warehouse_reads_item_names_in_one_company_batch(self):
        with signed_in_as(ADMINISTRATOR):
            extra = create_product({
                "company_id": COMPANY_A,
                "sku": "WAREHOUSE-NAME-BATCH",
                "name": "Unstocked batch fixture",
                "unit_code": "pcs",
            })
            item = frappe.db.get_value("SmartStock Company Product", extra["product_id"], "item")
            label = frappe.db.get_value("Item", ITEM_A, "item_name")
            put_stock(4)
            with (
                patch.object(frappe, "get_all", wraps=frappe.get_all) as all_rows,
                patch.object(frappe.db, "get_value", wraps=frappe.db.get_value) as one_value,
            ):
                result = list_shelf_contents(COMPANY_A, search=label)
            calls = [c for c in all_rows.call_args_list if c.args and c.args[0] == "Item"]
            self.assertEqual(len(calls), 1)
            names = calls[0].args[1]["name"][1]
            self.assertIn(ITEM_A, names)
            self.assertIn(item, names)
            self.assertNotIn(ITEM_B, names)
            self.assertFalse(any(c.args and c.args[0] == "Item" for c in one_value.call_args_list))
            self.assertEqual(result["totals"]["on_hand"], "4")
            self.assertEqual(result["shelves"][0]["items"][0]["name"], label)

    def test_balance_search_only_loads_names_for_relevant_stock(self):
        with signed_in_as(ADMINISTRATOR):
            extra = create_product({
                "company_id": COMPANY_A,
                "sku": "STOCK-UNSTOCKED-NAME",
                "name": "Explicit zero quantity fixture",
                "unit_code": "pcs",
            })
            extra_item = frappe.db.get_value("SmartStock Company Product", extra["product_id"], "item")
            label = frappe.db.get_value("Item", ITEM_A, "item_name")
            put_stock(4)
            with acting_as(SINGLE_RECEIVER), patch.object(frappe, "get_all", wraps=frappe.get_all) as reads:
                stocked = list_balances(COMPANY_A, search=label)["balances"]
                zero = list_balances(COMPANY_A, product_id=extra["product_id"], search="zero quantity")["balances"]
            names = [c.args[1]["name"][1] for c in reads.call_args_list if c.args and c.args[0] == "Item"]
            self.assertEqual(names, [[ITEM_A], [extra_item]])
            self.assertEqual([(b["name"], b["total_quantity"]) for b in stocked], [(label, "4")])
            self.assertEqual([(b["name"], b["total_quantity"]) for b in zero], [("Explicit zero quantity fixture", "0")])

    def test_exact_barcode_reads_only_stock_in_assigned_warehouses(self):
        # Use one session for rollback; change only the app actor for the second read.
        code = "000918273645"
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "barcode", code)
            put_stock(4)
            put_stock(6, LOCATION_A2_A01)
            all_stock = list_shelf_contents(COMPANY_A, search=code)
            self.assertEqual(all_stock["totals"]["on_hand"], "10")
            with acting_as(SINGLE_RECEIVER):
                result = list_shelf_contents(COMPANY_A, warehouse_id=WAREHOUSE_A1, search=f" {code} ")
                assigned = list_shelf_contents(COMPANY_A, search=code)
                self.assertEqual(assigned["totals"]["on_hand"], "4")
                self.assertEqual([s["location_id"] for s in assigned["shelves"]], [LOCATION_A1_A01])
                self.assertEqual(result["totals"]["on_hand"], "4")
                self.assertEqual([s["location_id"] for s in result["shelves"]], [LOCATION_A1_A01])
                self.assertNotIn("barcode", result["shelves"][0]["items"][0])
                self.assertEqual(list_shelf_contents(COMPANY_A, search=code[:-1])["shelves"], [])
                self.assertEqual(list_shelf_contents(COMPANY_A, search=code.lstrip("0"))["shelves"], [])
                balances = list_balances(COMPANY_A, search=f" {code} ")["balances"]
                self.assertEqual(len(balances), 1)
                self.assertEqual(balances[0]["sku"], "RAM-001")
                self.assertEqual(balances[0]["total_quantity"], "4")
                self.assertEqual([row["location_id"] for row in balances[0]["locations"]], [LOCATION_A1_A01])
                self.assertNotIn("barcode", balances[0])
                self.assertEqual(list_balances(COMPANY_A, search=code[:-1])["balances"], [])
                self.assertEqual(list_balances(COMPANY_A, search=code.lstrip("0"))["balances"], [])

    def test_opening_a_shelf_does_not_include_the_other_shelf_with_its_printed_code(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(3)
            put_stock(7, LOCATION_A2_A01)
            exact = list_shelf_contents(COMPANY_A, location_id=LOCATION_A1_A01)
            self.assertEqual(exact["totals"]["on_hand"], "3")
            self.assertEqual([s["location_id"] for s in exact["shelves"]], [LOCATION_A1_A01])
            self.assertIsNone(exact["staging"])
            self.assertNotIn("unavailable", exact["totals"])
            with self.assertRaises(AccessError) as wrong:
                list_shelf_contents(COMPANY_A, warehouse_id=WAREHOUSE_A1, location_id=LOCATION_A2_A01)
            self.assertEqual(wrong.exception.code, "location_not_found")
        with signed_in_as(SINGLE_RECEIVER):
            with self.assertRaises(AccessError) as wrong:
                list_shelf_contents(COMPANY_A, location_id=LOCATION_A2_A01)
            self.assertEqual(wrong.exception.code, "location_not_found")

    def test_scope_follows_role_and_company(self):
        from smartstock.fixture_data import WAREHOUSE_A1

        with signed_in_as(VIEWER):
            self.assertEqual(list_shelf_contents(COMPANY_A)["shelves"], [])
        with signed_in_as(SINGLE_RECEIVER):
            view = list_shelf_contents(COMPANY_A)
            self.assertTrue(view["shelves"])
            self.assertEqual({s["warehouse_id"] for s in view["shelves"]}, {WAREHOUSE_A1})
        with signed_in_as(OWNER):
            view = list_shelf_contents(COMPANY_B)
            self.assertNotIn(WAREHOUSE_A1, {s["warehouse_id"] for s in view["shelves"]})

    def test_a_warehouse_filter_outside_the_assignment_is_denied(self):
        with signed_in_as(SINGLE_RECEIVER):
            with self.assertRaises(AccessError) as caught:
                list_shelf_contents(COMPANY_A, warehouse_id=WAREHOUSE_B)
            self.assertEqual(caught.exception.code, "permission_denied")

    def test_an_empty_shelf_is_listed_with_zero_totals(self):
        with signed_in_as(ADMINISTRATOR):
            view = list_shelf_contents(COMPANY_A)
            empty = [s for s in view["shelves"] if not s["items"]]
            self.assertTrue(empty)
            self.assertEqual(empty[0]["totals"]["on_hand"], "0")

    def test_picked_pieces_move_to_staging_and_out_of_the_shelf_totals(self):
        with signed_in_as(ADMINISTRATOR):
            scan = "000918273646"
            frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "barcode", scan)
            (order,) = reserved_orders("ST-1\ti1\t2026-12-01\tRAM-001\t2")
            shelf_before = list_shelf_contents(COMPANY_A)["totals"]["on_hand"]
            confirm_pick({"company_id": COMPANY_A, "order_id": order})
            view = list_shelf_contents(COMPANY_A)
            self.assertLess(int(view["totals"]["on_hand"]), int(shelf_before))
            self.assertEqual(view["staging"]["totals"]["on_hand"], "2")
            self.assertEqual(view["staging"]["items"][0]["sku"], "RAM-001")
            by_scan = list_shelf_contents(COMPANY_A, search=scan)
            self.assertEqual(by_scan["staging"]["totals"]["on_hand"], "2")
            self.assertEqual([i["sku"] for i in by_scan["staging"]["items"]], ["RAM-001"])
            self.assertIsNone(list_shelf_contents(COMPANY_A, search=scan[:-1])["staging"])
            self.assertIsNone(list_shelf_contents(COMPANY_A, warehouse_id=WAREHOUSE_A1)["staging"])
