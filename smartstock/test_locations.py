"""Warehouse and location management tests. Run on a fixture site: bench run-tests --app smartstock."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.fixture_data import (
    ADMINISTRATOR,
    BOTH_RECEIVER,
    COMPANY_A,
    LOCATION_A1_A01,
    OWNER,
    SINGLE_RECEIVER,
    VIEWER,
    WAREHOUSE_A1,
    WAREHOUSE_A2,
    WAREHOUSE_B,
)
from smartstock.locations import (
    create_location,
    create_warehouse,
    list_company_locations,
    list_warehouses,
    update_location,
)
from smartstock.members import AUDIT
from smartstock.stock_reads import list_locations
from smartstock.test_invitations import acting_as
from smartstock.test_receiving import signed_in_as


def code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


def loc(warehouse=WAREHOUSE_A1, **fields):
    return create_location({"company_id": COMPANY_A, "warehouse_id": warehouse, "location_code": "40-10-2", **fields})


class TestLocations(IntegrationTestCase):
    def test_stock_shelf_names_only_read_the_current_page_parents(self):
        with signed_in_as(ADMINISTRATOR):
            parents = [
                frappe.db.get_value("SmartStock Warehouse", wid, "warehouse")
                for wid in (WAREHOUSE_A1, WAREHOUSE_A2)
            ]
            expected = [frappe.db.get_value("Warehouse", parent, "warehouse_name") for parent in parents]
            self.assertTrue(all(expected))
            self.assertEqual(len(set(expected)), 2)
            with (
                acting_as(BOTH_RECEIVER),
                patch.object(frappe, "get_all", wraps=frappe.get_all) as all_rows,
                patch.object(frappe.db, "get_value", wraps=frappe.db.get_value) as one_value,
            ):
                first = list_locations(COMPANY_A, search="A-01", page=1, page_size=1)
                second = list_locations(COMPANY_A, search="A-01", page=2, page_size=1)
                none = list_locations(COMPANY_A, search="A-01", page=3, page_size=1)
            self.assertEqual([r["total"] for r in (first, second, none)], [2, 2, 2])
            self.assertEqual([r["locations"][0]["warehouse_name"] for r in (first, second)], expected)
            self.assertEqual(none["locations"], [])
            calls = [c for c in all_rows.call_args_list if c.args and c.args[0] == "Warehouse"]
            self.assertEqual([c.args[1]["name"][1] for c in calls], [[parent] for parent in parents])
            self.assertFalse(any(c.args and c.args[0] == "Warehouse" for c in one_value.call_args_list))

    def test_same_code_in_two_warehouses_but_not_twice_in_one(self):
        with signed_in_as(ADMINISTRATOR):
            first = loc(WAREHOUSE_A1)
            second = loc(WAREHOUSE_A2)
            self.assertEqual(first["location_code"], "40-10-2")
            self.assertNotEqual(first["location_id"], second["location_id"])
            self.assertEqual(code(self, lambda: loc(WAREHOUSE_A1, location_code="40-10-2")), "duplicate_location")
            rows = list_company_locations(COMPANY_A, WAREHOUSE_A2)["locations"]
            self.assertIn("40-10-2", [r["location_code"] for r in rows])
            self.assertEqual({r["warehouse_id"] for r in rows}, {WAREHOUSE_A2})
            leaf = frappe.db.get_value("SmartStock Location", first["location_id"], "erpnext_warehouse")
            parent = frappe.db.get_value("SmartStock Warehouse", WAREHOUSE_A1, "warehouse")
            self.assertEqual(frappe.db.get_value("Warehouse", leaf, "parent_warehouse"), parent)

    def test_wrong_company_warehouse_and_bad_input_are_rejected(self):
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: loc(WAREHOUSE_B)), "permission_denied")
            self.assertEqual(code(self, lambda: list_company_locations(COMPANY_A, WAREHOUSE_B)), "permission_denied")
            for bad in ({"location_code": ""}, {"location_code": "a b"}, {"location_code": "x" * 33}, {"label": "y" * 101}, {"surprise": 1}):
                self.assertEqual(code(self, lambda b=bad: loc(**b)), "validation_error", bad)

    def test_only_administrators_manage_locations(self):
        for actor in (OWNER, VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: loc()), "permission_denied")
                self.assertEqual(code(self, lambda: list_warehouses(COMPANY_A)), "permission_denied")
                self.assertEqual(code(self, lambda: update_location({"company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "label": "x"})), "permission_denied")

    def test_create_warehouse_update_and_archive_are_audited(self):
        with signed_in_as(ADMINISTRATOR):
            made = create_warehouse({"company_id": COMPANY_A, "name": "Annex"})
            self.assertEqual(code(self, lambda: create_warehouse({"company_id": COMPANY_A, "name": "Annex"})), "duplicate_location")
            self.assertIn(made["warehouse_id"], [w["warehouse_id"] for w in list_warehouses(COMPANY_A)["warehouses"]])
            shelf = loc(made["warehouse_id"], location_code="A-01")
            updated = update_location({"company_id": COMPANY_A, "location_id": shelf["location_id"], "label": "Front shelf"})
            self.assertEqual(updated["label"], "Front shelf")
            archived = update_location({"company_id": COMPANY_A, "location_id": shelf["location_id"], "active": 0})
            self.assertFalse(archived["active"])
            restored = update_location({"company_id": COMPANY_A, "location_id": shelf["location_id"], "active": 1})
            self.assertTrue(restored["active"])
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "membership": shelf["location_id"]}), 4)
            self.assertEqual(code(self, lambda: update_location({"company_id": COMPANY_A, "location_id": WAREHOUSE_B, "label": "x"})), "location_not_found")

    def test_a_shelf_holding_stock_cannot_be_archived(self):
        with signed_in_as(ADMINISTRATOR):
            from smartstock.test_orders import put_stock
            put_stock(1)
            location = LOCATION_A1_A01
            self.assertEqual(code(self, lambda: update_location({"company_id": COMPANY_A, "location_id": location, "active": 0})), "location_not_empty")

    def test_archived_shelf_stays_out_of_receiving_reads_for_assigned_staff(self):
        with signed_in_as(ADMINISTRATOR):
            shelf = loc(WAREHOUSE_A1, location_code="Z-99")
            update_location({"company_id": COMPANY_A, "location_id": shelf["location_id"], "active": 0})
            with acting_as(SINGLE_RECEIVER):
                rows = list_locations(COMPANY_A, WAREHOUSE_A1, "Z-99")["locations"]
                self.assertEqual([r["active"] for r in rows], [False])
