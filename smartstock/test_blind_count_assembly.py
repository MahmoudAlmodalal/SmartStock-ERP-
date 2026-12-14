"""Count protection for assembly component reservation and picking on ERPNext fixtures."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.assembly import ASSEMBLY_COUNT_GUARD_PROFILE, cancel_build, confirm_build_return, pick_build, release_build
from smartstock.assembly_parts import FAILED, REPLACED, change_component
from smartstock.blind_count_attempts import submit_first_count
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_B03, PRODUCT_A, SINGLE_RECEIVER
from smartstock.stock_count import count_stock
from smartstock.test_assembly import make_bom
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


def record_shelf_discrepancy():
    with acting_as(SINGLE_RECEIVER):
        baseline = open_quantity_baseline(baseline_request())["baseline_id"]
        submit_first_count(attempt_request(baseline, 4))


class TestBlindCountAssembly(IntegrationTestCase):
    def test_assembly_reserves_on_an_alternate_shelf_without_touching_disputed_components(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, ASSEMBLY_COUNT_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(5)
            count_stock({"company_id": COMPANY_A, "location_id": LOCATION_A1_B03, "product_id": PRODUCT_A,
                         "counted_quantity": 3, "operation_reference": str(uuid4())})
            bom = make_bom(2)
            stock_before = balance()
            record_shelf_discrepancy()
            build = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})
            other_shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_B03, "erpnext_warehouse")
            self.assertEqual(build["status"], "released")
            self.assertEqual([(row["warehouse"], row["quantity"]) for row in build["reservations"]], [(other_shelf, 2)])
            before = (frappe.db.count("Work Order"), frappe.db.count("Stock Reservation Entry"))
            self.assertEqual(code(self, lambda: release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})),
                             "count_reservation_blocked")
            self.assertEqual((frappe.db.count("Work Order"), frappe.db.count("Stock Reservation Entry")), before)
            self.assertEqual(pick_build({"company_id": COMPANY_A, "work_order": build["work_order"],
                                         "operation_reference": "REHEARSAL-ALTERNATE"})["status"], "picked")
            self.assertEqual(balance(), stock_before)

    def test_component_count_prevents_pick_without_cancelling_prior_work_order_reservation(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, ASSEMBLY_COUNT_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(5)
            build = release_build({"company_id": COMPANY_A, "bom": make_bom(2), "quantity": 1})
            filters = {"voucher_type": "Work Order", "voucher_no": build["work_order"], "docstatus": 1}
            original = frappe.get_all("Stock Reservation Entry", filters, pluck="name")
            self.assertEqual(len(original), 1)
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            record_shelf_discrepancy()
            self.assertEqual(code(self, lambda: pick_build({"company_id": COMPANY_A, "work_order": build["work_order"],
                                                            "operation_reference": "BLOCKED-PICK"})), "count_discrepancy_pending")
            self.assertEqual(frappe.get_all("Stock Reservation Entry", filters, pluck="name"), original)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_disputed_shelf_blocks_replacement_and_inspected_return(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, ASSEMBLY_COUNT_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(7)
            released = release_build({"company_id": COMPANY_A, "bom": make_bom(2), "quantity": 1})
            build = {"company_id": COMPANY_A, "work_order": released["work_order"]}
            pick_build({**build, "operation_reference": "pick"})
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            part = {**build, "item_code": item, "serial": ""}
            change_component({**part, "operation_reference": "fail", "reason": "damaged"}, FAILED)
            record_shelf_discrepancy()
            before = (balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Reservation Entry", {"docstatus": 1}))
            replace = {**part, "operation_reference": "replace"}
            self.assertEqual(code(self, lambda: change_component(replace, REPLACED)), "work_order_state")
            cancel_build(build)
            self.assertEqual(code(self, lambda: confirm_build_return({**build, "inspected": True})), "count_discrepancy_pending")
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry"),
                              frappe.db.count("Stock Reservation Entry", {"docstatus": 1})), before)
