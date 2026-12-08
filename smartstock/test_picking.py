"""Picking tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, OWNER, PRODUCT_A, SINGLE_RECEIVER, VIEWER
from smartstock.orders import cancel_order, confirm_order, list_orders
from smartstock.picking import STAGING_NAME, confirm_pick, confirm_return, dispatch_order, get_pick_list, print_delivery_note, print_pick_list
from smartstock.test_orders import balance, code, put_stock, run
from smartstock.test_receiving import signed_in_as


def staging_bin():
    item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
    abbr = frappe.db.get_value("Company", frappe.db.get_value("Warehouse", shelf, "company"), "abbr")
    row = frappe.db.get_value("Bin", {"warehouse": f"{STAGING_NAME} - {abbr}", "item_code": item}, ["actual_qty", "reserved_stock"], as_dict=True)
    return (int(row.actual_qty), int(row.reserved_stock or 0)) if row else (0, 0)


def reserved_orders(*rows):
    frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
    put_stock(5)
    run(*rows)
    ids = [o["order_id"] for o in list_orders(COMPANY_A)["orders"]]
    for order in ids:
        confirm_order({"company_id": COMPANY_A, "order_id": order})
    return ids


class TestPicking(IntegrationTestCase):
    def test_pick_one_of_five_leaves_four_on_the_shelf_and_one_staged(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("P-1\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(balance(), ("5", "1", "4"))
            lines = get_pick_list(COMPANY_A, order)["lines"]
            self.assertEqual([(l["sku"], l["location_code"], l["quantity"]) for l in lines], [("RAM-001", "A-01", 1)])
            before = frappe.db.count("Stock Entry")
            result = confirm_pick({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(result["status"], "picked")
            self.assertEqual(balance(), ("4", "0", "4"))
            self.assertEqual(staging_bin(), (1, 1))
            self.assertEqual(frappe.db.count("Stock Entry"), before + 1)
            again = confirm_pick({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(again, result)
            self.assertEqual(frappe.db.count("Stock Entry"), before + 1)
            self.assertEqual(staging_bin(), (1, 1))
            self.assertEqual(get_pick_list(COMPANY_A, order)["lines"], result["lines"])
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": order})["status"], "return_pending")

    def test_an_unreserved_order_cannot_be_picked(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            run("P-2\ti1\t2026-12-01\tRAM-001\t1")
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            self.assertEqual(code(self, lambda: confirm_pick({"company_id": COMPANY_A, "order_id": order})), "order_state")
            self.assertEqual(code(self, lambda: get_pick_list(COMPANY_A, order)), "order_state")

    def test_other_roles_cannot_pick(self):
        for actor in (OWNER, VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: confirm_pick({"company_id": COMPANY_A, "order_id": LOCATION_A1_A01})), "permission_denied")
                self.assertEqual(code(self, lambda: get_pick_list(COMPANY_A, LOCATION_A1_A01)), "permission_denied")

    def test_dispatch_takes_the_staged_piece_out_and_a_repeat_changes_nothing(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("D-1\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(code(self, lambda: dispatch_order({"company_id": COMPANY_A, "order_id": order})), "order_state")
            confirm_pick({"company_id": COMPANY_A, "order_id": order})
            result = dispatch_order({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(result["status"], "dispatched")
            self.assertEqual(frappe.db.get_value("Delivery Note", result["delivery_note"], "docstatus"), 1)
            self.assertEqual(balance(), ("4", "0", "4"))
            self.assertEqual(staging_bin(), (0, 0))
            notes = frappe.db.count("Delivery Note")
            self.assertEqual(dispatch_order({"company_id": COMPANY_A, "order_id": order}), result)
            self.assertEqual(frappe.db.count("Delivery Note"), notes)
            self.assertEqual(staging_bin(), (0, 0))
            self.assertEqual(code(self, lambda: cancel_order({"company_id": COMPANY_A, "order_id": order})), "order_state")

    def test_cancel_after_pick_keeps_the_piece_unavailable_until_the_return_is_confirmed(self):
        with signed_in_as(ADMINISTRATOR):
            second, first = reserved_orders("R-1\ti1\t2026-12-01\tRAM-001\t1", "R-2\ti1\t2026-12-01\tRAM-001\t2")
            confirm_pick({"company_id": COMPANY_A, "order_id": first})
            self.assertEqual(balance(), ("4", "2", "2"))
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": first})["status"], "return_pending")
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": first})["status"], "return_pending")
            self.assertEqual(staging_bin(), (1, 1))
            self.assertEqual(balance(), ("4", "2", "2"))
            self.assertEqual(code(self, lambda: dispatch_order({"company_id": COMPANY_A, "order_id": first})), "order_state")
            result = confirm_return({"company_id": COMPANY_A, "order_id": first})
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(staging_bin(), (0, 0))
            self.assertEqual(balance(), ("5", "2", "3"))
            entries = frappe.db.count("Stock Entry")
            self.assertEqual(confirm_return({"company_id": COMPANY_A, "order_id": first})["status"], "cancelled")
            self.assertEqual(frappe.db.count("Stock Entry"), entries)
            self.assertEqual(code(self, lambda: confirm_return({"company_id": COMPANY_A, "order_id": second})), "order_state")

    def test_printouts_have_no_stock_effect_and_the_lieferschein_hides_shelves(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("L-1\ti1\t2026-12-01\tRAM-001\t1")
            ref = {"company_id": COMPANY_A, "order_id": order}
            self.assertEqual(code(self, lambda: print_delivery_note(COMPANY_A, order)), "order_state")
            confirm_pick(ref)
            counts = lambda: (frappe.db.count("Stock Entry"), frappe.db.count("Delivery Note"), frappe.db.count("Stock Reservation Entry"), balance(), staging_bin())
            before = counts()
            internal = print_pick_list(COMPANY_A, order)["html"]
            self.assertIn("Kommissionierliste", internal)
            self.assertIn("A-01", internal)
            self.assertEqual(counts(), before)
            dispatch_order(ref)
            before = counts()
            letter = print_delivery_note(COMPANY_A, order)["html"]
            self.assertIn("Lieferschein", letter)
            self.assertIn("RAM-001", letter)
            self.assertNotIn("A-01", letter)
            self.assertNotIn("Receiving", letter)
            self.assertIn("A-01", print_pick_list(COMPANY_A, order)["html"])
            self.assertEqual(print_delivery_note(COMPANY_A, order)["html"], letter)
            self.assertEqual(counts(), before)
