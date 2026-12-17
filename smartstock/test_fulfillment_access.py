"""Exercise delegated actions against real fixture reservations, memberships and ledger effects."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import MEMBERSHIP, require_company_access
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    COMPANY_B,
    OWNER,
    SINGLE_RECEIVER,
    VIEWER,
)
from smartstock.invoice import issue_invoice
from smartstock.orders import list_orders
from smartstock.picking import (
    assigned_pick_list,
    confirm_pick,
    dispatch_order,
    get_pick_list,
    print_delivery_note,
)
from smartstock.test_invitations import acting_as
from smartstock.test_members import change, code
from smartstock.test_picking import reserved_orders, staging_bin


class TestFulfillmentAccess(IntegrationTestCase):
    def setUp(self):
        super().setUp()
        # Keep the whole multi-actor workflow in one transaction and undo the
        # reservation and assignment changes before the next scenario.
        self.addCleanup(frappe.db.rollback)

    def prepare(self):
        with acting_as(ADMINISTRATOR):
            (order,) = reserved_orders("ASSIGN-1\ti1\t2026-12-01\tRAM-001\t1")
            change(SINGLE_RECEIVER, pick_orders=1)
        return {"company_id": COMPANY_A, "order_id": order}

    def test_separate_grants_no_sales_finance_or_partial_shipment_access(self):
        body = self.prepare()
        with acting_as(SINGLE_RECEIVER):
            picked = assigned_pick_list(COMPANY_A, "ASSIGN-1")
            self.assertEqual(picked["order_id"], body["order_id"])
            self.assertNotIn("sales_invoice", picked)
            self.assertEqual(code(self, lambda: list_orders(COMPANY_A)), "permission_denied")
            self.assertEqual(code(self, lambda: assigned_pick_list(COMPANY_B, "ASSIGN-1")), "permission_denied")
            self.assertEqual(confirm_pick(body)["status"], "picked")
            self.assertEqual(code(self, lambda: dispatch_order(body)), "permission_denied")
        with acting_as(OWNER):
            change(SINGLE_RECEIVER, pick_orders=0, dispatch_orders=1)
        with acting_as(SINGLE_RECEIVER):
            self.assertEqual(code(self, lambda: confirm_pick(body)), "permission_denied")
            self.assertEqual(assigned_pick_list(COMPANY_A, picked["display_code"])["status"], "picked")
            self.assertEqual(code(self, lambda: dispatch_order({**body, "lines": []})), "permission_denied")
            before = frappe.db.count("Delivery Note")
            result = dispatch_order(body)
            self.assertEqual(result["status"], "dispatched")
            self.assertEqual(dispatch_order(body), result)
            self.assertEqual(frappe.db.count("Delivery Note"), before + 1)
            self.assertEqual(code(self, lambda: issue_invoice(body)), "permission_denied")
            self.assertEqual(code(self, lambda: print_delivery_note(**body)), "permission_denied")

    def test_unassigned_shelf_blocks_lookup_and_posting_even_after_pick(self):
        body = self.prepare()
        with acting_as(OWNER):
            change(SINGLE_RECEIVER, dispatch_orders=1)
        membership = frappe.db.get_value(MEMBERSHIP, {"company": COMPANY_A, "user": SINGLE_RECEIVER})
        frappe.db.delete("SmartStock Warehouse Assignment", {"membership": membership})
        with acting_as(SINGLE_RECEIVER):
            self.assertEqual(code(self, lambda: assigned_pick_list(COMPANY_A, "ASSIGN-1")), "order_not_found")
            self.assertEqual(code(self, lambda: get_pick_list(**body)), "permission_denied")
            self.assertEqual(code(self, lambda: confirm_pick(body)), "permission_denied")
        with acting_as(ADMINISTRATOR):
            confirm_pick(body)
        with acting_as(SINGLE_RECEIVER):
            self.assertEqual(code(self, lambda: dispatch_order(body)), "permission_denied")
            self.assertEqual(staging_bin(), (1, 1))

    def test_viewer_grants_rejected_and_demotions_clear_grants(self):
        with acting_as(OWNER):
            self.assertEqual(code(self, lambda: change(VIEWER, pick_orders=1)), "validation_error")
            change(SINGLE_RECEIVER, pick_orders=1, dispatch_orders=1)
            change(SINGLE_RECEIVER, role="Viewer")
            change(SINGLE_RECEIVER, role="Warehouse Employee")
        with acting_as(SINGLE_RECEIVER):
            caps = require_company_access(COMPANY_A).capabilities
            self.assertNotIn("pick_orders", caps)
            self.assertNotIn("dispatch_orders", caps)
