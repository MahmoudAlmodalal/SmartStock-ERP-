"""Migration rehearsal tests on a fixture site with a synthetic export. Not a real legacy export."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import fixtures
from smartstock.migration import MigrationRefused, rehearse, rehearse_file

TABLES = ("SmartStock Company", "SmartStock Warehouse", "SmartStock Location", "SmartStock Company Membership", "SmartStock Company Product", "SmartStock Warehouse Assignment", "Item", "User")


COMPANY_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "smartstock-migration-test-company"))


def u(label):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "smartstock-migration-test-" + label))


def synthetic():
    company, hall, owner, viewer, worker = COMPANY_ID, u("hall"), u("owner"), u("viewer"), u("worker")
    return {
        "users": [{"id": owner, "email": "rehearsal-owner@example.test"}, {"id": viewer, "email": "rehearsal-viewer@example.test"}, {"id": worker, "email": "rehearsal-worker@example.test"}],
        "companies": [{"id": company, "name": "Rehearsal Co", "abbr": "RHC", "legal_name": "Rehearsal GmbH"}],
        "memberships": [
            {"company_id": company, "user_id": owner, "role": "Owner", "active": True},
            {"company_id": company, "user_id": viewer, "role": "Viewer", "active": True},
            {"company_id": company, "user_id": worker, "role": "Warehouse Employee", "active": True, "warehouse_ids": [hall]},
        ],
        "warehouses": [{"id": hall, "company_id": company, "name": "Rehearsal Hall"}],
        "locations": [{"id": u("r01"), "company_id": company, "warehouse_id": hall, "code": "R-01"}, {"id": u("r02"), "company_id": company, "warehouse_id": hall, "code": "R-02"}],
        "products": [
            {"id": u("p1"), "company_id": company, "sku": " rh-001 ", "name": "Rehearsal part", "unit": "pcs", "approved_rate": "12.50"},
            {"id": u("p2"), "company_id": company, "sku": "RH-002", "name": "Rehearsal part two", "unit": "pcs"},
        ],
    }


def counts():
    return {t: frappe.db.count(t) for t in TABLES}


class TestMigration(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Creating an ERPNext company commits, so it is made once here and not inside a test.
        fixtures._company("Rehearsal Co", "RHC", initialize=False)
        frappe.db.commit()

    def setUp(self):
        frappe.conf.smartstock_migration_target = True
        frappe.conf.pop("smartstock_accounting_destination", None)
        patcher = patch("smartstock.migration.commit", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        frappe.conf.pop("smartstock_migration_target", None)

    def test_a_site_that_is_not_marked_as_a_target_is_refused(self):
        frappe.conf.pop("smartstock_migration_target")
        before = counts()
        with self.assertRaises(MigrationRefused):
            rehearse(synthetic())
        self.assertEqual(counts(), before)

    def test_live_accounting_delivery_must_be_off(self):
        frappe.conf.smartstock_accounting_destination = "x.y"
        self.addCleanup(frappe.conf.pop, "smartstock_accounting_destination", None)
        with self.assertRaises(MigrationRefused):
            rehearse(synthetic())

    def test_a_failed_preflight_imports_nothing_and_says_why(self):
        e = synthetic()
        e["memberships"][0]["active"] = False
        before = counts()
        with self.assertRaises(MigrationRefused) as caught:
            rehearse(e)
        self.assertIn("owner_count", str(caught.exception))
        self.assertEqual(counts(), before)

    def test_a_cross_company_warehouse_assignment_is_refused_before_any_record_is_applied(self):
        e = synthetic()
        other_company, other_owner, other_warehouse = u("other-c"), u("other-o"), u("other-w")
        e["companies"].append({"id": other_company, "name": "Other synthetic company", "abbr": "OTR"})
        e["users"].append({"id": other_owner, "email": "other-rehearsal-owner@example.test"})
        e["memberships"].append({"company_id": other_company, "user_id": other_owner, "role": "Owner", "active": True})
        e["warehouses"].append({"id": other_warehouse, "company_id": other_company, "name": "Other synthetic warehouse"})
        e["memberships"][2]["warehouse_ids"] = [other_warehouse]
        before = counts()
        with patch("smartstock.migration._apply") as apply:
            with self.assertRaisesRegex(MigrationRefused, "warehouse_assignment_tenant_mismatch"):
                rehearse(e)
            apply.assert_not_called()
        self.assertEqual(counts(), before)

    def test_file_rehearsal_refuses_duplicate_fields_before_applying_any_data(self):
        before = counts()
        with TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.json"
            source.write_bytes(b'{"opening_stock": [{"quantity": 1, "quantity": 2}]}')
            with patch("smartstock.migration._apply") as apply:
                with self.assertRaisesRegex(MigrationRefused, "unique field names"):
                    rehearse_file(str(source))
                apply.assert_not_called()
        self.assertEqual(counts(), before)

    def test_file_rehearsal_accepts_a_utf8_bom_and_does_not_require_opening_stock(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.json"
            source.write_bytes(b"\xef\xbb\xbf" + json.dumps(synthetic()).encode())
            with patch("builtins.print") as output:
                rehearse_file(str(source))
        result = json.loads(output.call_args.args[0])
        self.assertTrue(result["reconciliation"]["match"])
        self.assertNotIn("opening_stock", result["reconciliation"])

    def test_the_import_reconciles_and_a_rerun_changes_no_counts_or_identifiers(self):
        e = synthetic()
        first = rehearse(e)
        self.assertTrue(first["reconciliation"]["match"])
        after = counts()
        ids = sorted(frappe.get_all("SmartStock Company Product", pluck="name"))
        second = rehearse(e)
        self.assertEqual(first, second)
        self.assertEqual(counts(), after)
        self.assertEqual(sorted(frappe.get_all("SmartStock Company Product", pluck="name")), ids)
        self.assertEqual(frappe.db.get_value("SmartStock Company Product", e["products"][0]["id"], "sku"), "RH-001")
        self.assertEqual(frappe.db.count("SmartStock Warehouse Assignment", {"warehouse": e["warehouses"][0]["id"]}), 1)

    def test_imported_users_have_no_password_session_or_welcome_mail(self):
        rehearse(synthetic())
        user = frappe.get_doc("User", "rehearsal-owner@example.test")
        self.assertEqual((user.send_welcome_email, user.enabled), (0, 1))
        self.assertFalse(frappe.db.exists("__Auth", {"doctype": "User", "name": user.name, "fieldname": "password"}))

    def test_an_interruption_rolls_everything_back_and_a_rerun_then_completes(self):
        e = synthetic()
        before = counts()
        real = fixtures._record
        calls = []

        def failing(*args, **kwargs):
            calls.append(1)
            if len(calls) == 9:
                raise RuntimeError("interrupted")
            return real(*args, **kwargs)

        with patch("smartstock.fixtures._record", failing):
            with self.assertRaises(RuntimeError):
                rehearse(e)
        self.assertEqual(counts(), before)
        self.assertTrue(rehearse(e)["reconciliation"]["match"])
