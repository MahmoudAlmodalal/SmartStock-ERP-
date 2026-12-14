"""Rehearsal picks may use an unrelated shelf without touching a disputed one."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import submit_first_count
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A, SINGLE_RECEIVER
from smartstock.picking import PICK_GUARD_PROFILE, confirm_pick, get_pick_list
from smartstock.stock_count import count_stock
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code
from smartstock.test_picking import reserved_orders, staging_bin
from smartstock.test_receiving import signed_in_as


class TestBlindCountPicking(IntegrationTestCase):
    def test_disputed_shelf_keeps_reservation_while_other_shelf_can_be_picked(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, PICK_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            count_stock({"company_id": COMPANY_A, "location_id": LOCATION_A1_B03, "product_id": PRODUCT_A,
                         "counted_quantity": 2, "operation_reference": str(uuid4())})
            (order,) = reserved_orders("COUNT-SHELF-PICK\ti1\t2026-12-01\tRAM-001\t6")
            scope = {"company_id": COMPANY_A, "order_id": order}
            lines = {row["location_id"]: row for row in get_pick_list(**scope)["lines"]}
            self.assertEqual({loc: row["quantity"] for loc, row in lines.items()},
                             {LOCATION_A1_A01: 5, LOCATION_A1_B03: 1})
            with acting_as(SINGLE_RECEIVER):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                submit_first_count(attempt_request(baseline, 4))
            before = (balance(), staging_bin(), frappe.db.count("Stock Ledger Entry"))
            self.assertEqual(code(self, lambda: confirm_pick(scope)), "count_discrepancy_pending")
            self.assertEqual((balance(), staging_bin(), frappe.db.count("Stock Ledger Entry")), before)
            available = {key: lines[LOCATION_A1_B03][key] for key in ("location_id", "sku", "quantity", "reservation_id")}
            result = confirm_pick(scope | {"picked": [available]})
            self.assertEqual(result["status"], "picking")
            self.assertEqual(balance(), before[0])
            self.assertEqual(staging_bin(), (1, 1))
            (remaining,) = get_pick_list(**scope)["lines"]
            self.assertEqual((remaining["location_id"], remaining["reservation_id"], remaining["quantity"]),
                             (LOCATION_A1_A01, lines[LOCATION_A1_A01]["reservation_id"], 5))
