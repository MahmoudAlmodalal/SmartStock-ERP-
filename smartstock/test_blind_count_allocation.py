"""Sales allocation keeps new commitments off shelves protected by a rehearsal count."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import submit_first_count
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_B03, PRODUCT_A, SINGLE_RECEIVER
from smartstock.orders import ORDER, RESERVATION_GUARD_PROFILE, confirm_order, list_orders
from smartstock.stock_count import count_stock
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock, run
from smartstock.test_receiving import signed_in_as


class TestBlindCountAllocation(IntegrationTestCase):
    def test_reserve_only_from_alternate_shelf_and_do_not_report_a_count_block_as_shortage(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, RESERVATION_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(5)
            count_stock({"company_id": COMPANY_A, "location_id": LOCATION_A1_B03, "product_id": PRODUCT_A,
                         "counted_quantity": 3, "operation_reference": str(uuid4())})
            run("COUNT-ALT\ti1\t2026-12-01\tRAM-001\t2", "COUNT-BLOCKED\ti1\t2026-12-01\tRAM-001\t2",
                "COUNT-NOT-IN-STOCK\ti1\t2026-12-01\tRAM-001\t50")
            ids = {row["external_order_id"]: row["order_id"] for row in list_orders(COMPANY_A)["orders"]}
            with acting_as(SINGLE_RECEIVER):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                submit_first_count(attempt_request(baseline, 4))
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            result = confirm_order({"company_id": COMPANY_A, "order_id": ids["COUNT-ALT"]})
            self.assertEqual(result["status"], "confirmed")
            self.assertEqual([(row["location_id"], row["quantity"]) for row in result["reservations"]],
                             [(LOCATION_A1_B03, "2")])
            after_reserving = frappe.db.count("Stock Reservation Entry")
            blocked_id = ids["COUNT-BLOCKED"]
            self.assertEqual(code(self, lambda: confirm_order({"company_id": COMPANY_A, "order_id": blocked_id})),
                             "count_reservation_blocked")
            self.assertEqual(frappe.db.get_value(ORDER, blocked_id, "status"), "imported")
            absent = confirm_order({"company_id": COMPANY_A, "order_id": ids["COUNT-NOT-IN-STOCK"]})
            self.assertEqual(absent["status"], "shortage")
            self.assertEqual(frappe.db.count("Stock Reservation Entry"), after_reserving)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)
