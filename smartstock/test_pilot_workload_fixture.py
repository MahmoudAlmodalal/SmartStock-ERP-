"""Integration proof for the read-only pilot workload fixture snapshot."""

import re

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import COMPANY_A
from smartstock.pilot_workload_fixture import snapshot


class TestPilotWorkloadFixtureIntegration(IntegrationTestCase):
    def test_disposable_workload_snapshot_reports_only_counts_and_never_adds_rows(self):
        if not re.fullmatch(r"fixture-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?-a\.smartstock\.localhost", frappe.local.site):
            self.skipTest("Requires isolated SmartStock fixture A.")
        tables = ("SmartStock Company Product", "SmartStock Order", "Stock Ledger Entry",
                  "SmartStock Warehouse", "SmartStock Company")
        before = [frappe.db.count(table) for table in tables]

        result = snapshot("2099-12-30")

        self.assertEqual(result["activity"], "requires_browser_evidence")
        self.assertEqual(result["workload_counts"]["companies"], 2)
        self.assertEqual(result["workload_counts"]["orders_per_day"], 0)
        self.assertGreaterEqual(result["workload_counts"]["skus"], 1)
        self.assertEqual(result["workload_counts"]["warehouses"],
                         frappe.db.count("SmartStock Warehouse", {"company": COMPANY_A, "active": 1}))
        self.assertIn("orders_per_day", result["below_minimum"])
        self.assertEqual(set(result), {"workload_counts", "below_minimum", "activity"})
        self.assertEqual([frappe.db.count(table) for table in tables], before)
