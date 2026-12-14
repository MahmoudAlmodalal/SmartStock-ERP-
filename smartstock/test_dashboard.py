"""Dashboard preference checks for the disposable tenant fixtures."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import MEMBERSHIP, AccessError, get_context, save_dashboard_view
from smartstock.fixture_data import ADMINISTRATOR, OWNER, COMPANY_A, COMPANY_B, VIEWER
from smartstock.test_receiving import signed_in_as


class TestDashboard(IntegrationTestCase):
    def test_preference_is_scoped_to_membership(self):
        with signed_in_as(OWNER):
            original = get_context(COMPANY_B).get("dashboard_view")
            save_dashboard_view(COMPANY_A, "inventory")
            self.assertEqual(get_context(COMPANY_A)["dashboard_view"], "inventory")
            self.assertEqual(get_context(COMPANY_B).get("dashboard_view"), original)
            with self.assertRaises(AccessError):
                save_dashboard_view(COMPANY_A, "sales")

    def test_role_change_hides_obsolete_view(self):
        with signed_in_as(ADMINISTRATOR):
            save_dashboard_view(COMPANY_A, "sales")
            self.assertEqual(get_context(COMPANY_A)["dashboard_view"], "sales")
            frappe.db.set_value(MEMBERSHIP, {"user": ADMINISTRATOR, "company": COMPANY_A}, "role", "Viewer")
            self.assertNotIn("dashboard_view", get_context(COMPANY_A))
            with self.assertRaises(AccessError):
                save_dashboard_view(COMPANY_A, "finance")

    def test_viewer_cannot_save_for_another_company(self):
        with signed_in_as(VIEWER):
            with self.assertRaises(AccessError):
                save_dashboard_view(COMPANY_B, "overview")
            with self.assertRaises(AccessError):
                save_dashboard_view(COMPANY_A, "unknown")
