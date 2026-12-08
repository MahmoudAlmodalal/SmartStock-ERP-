"""Settings tests: one company rule with authorization, validation and audit."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, OWNER, VIEWER
from smartstock.members import AUDIT
from smartstock.settings import set_order_limit
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code, run
from smartstock.test_receiving import signed_in_as


class TestSettings(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.addCleanup(lambda: frappe.db.set_value("SmartStock Company", COMPANY_A, "max_line_quantity", 0))

    def test_owner_and_admin_set_the_limit_and_each_change_is_audited(self):
        with acting_as(OWNER):
            self.assertEqual(set_order_limit({"company_id": COMPANY_A, "max_line_quantity": 50})["max_line_quantity"], 50)
        self.assertEqual(set_order_limit({"company_id": COMPANY_A, "max_line_quantity": 10})["max_line_quantity"], 10)
        rows = frappe.get_all(AUDIT, filters={"company": COMPANY_A, "action": "order_limit"}, fields=["before", "after"], order_by="creation asc")
        self.assertEqual(len(rows), 2)
        self.assertIn("50", rows[0].after)
        self.assertEqual(frappe.db.get_value("SmartStock Company", COMPANY_A, "max_line_quantity"), 10)

    def test_bad_values_and_other_roles_are_rejected(self):
        for bad in (-1, "10", 100001, True):
            self.assertEqual(code(self, lambda b=bad: set_order_limit({"company_id": COMPANY_A, "max_line_quantity": b})), "validation_error")
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: set_order_limit({"company_id": COMPANY_A, "max_line_quantity": 5})), "permission_denied")
        self.assertEqual(int(frappe.db.get_value("SmartStock Company", COMPANY_A, "max_line_quantity") or 0), 0)

    def test_a_line_over_the_limit_goes_to_review_and_nothing_is_imported(self):
        set_order_limit({"company_id": COMPANY_A, "max_line_quantity": 3})
        result = run("S-1\ti1\t2026-12-01\tRAM-001\t4")
        self.assertEqual((result["orders_new"], result["orders_review"]), (0, 1))
        self.assertEqual(result["problems"][0]["reason"], "over_limit")
        self.assertEqual(frappe.db.count("SmartStock Order", {"company": COMPANY_A}), 0)
        result = run("S-2\ti1\t2026-12-01\tRAM-001\t3")
        self.assertEqual(result["orders_new"], 1)

    def test_zero_means_no_limit(self):
        set_order_limit({"company_id": COMPANY_A, "max_line_quantity": 0})
        self.assertEqual(run("S-3\ti1\t2026-12-01\tRAM-001\t999")["orders_new"], 1)
