"""Migration rehearsal tests on a fixture site with a synthetic export. Not a real legacy export."""

from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import fixtures, migration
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

    def test_string_flags_and_empty_exports_cannot_authorize_import(self):
        before = counts()
        for marker in ("false", "0", "true", 2):
            with self.subTest(marker=marker), patch.dict(frappe.conf, {"smartstock_migration_target": marker}):
                with self.assertRaisesRegex(MigrationRefused, "not marked"):
                    rehearse(synthetic())
        with self.assertRaisesRegex(MigrationRefused, "no_companies"):
            rehearse({key: [] for key in synthetic()})
        self.assertEqual(counts(), before)

    def test_live_accounting_delivery_must_be_off(self):
        frappe.conf.smartstock_accounting_destination = "x.y"
        self.addCleanup(frappe.conf.pop, "smartstock_accounting_destination", None)
        with self.assertRaises(MigrationRefused):
            rehearse(synthetic())

    def test_enabled_amazon_profile_refuses_rehearsal_before_writes(self):
        before = counts()
        with patch.dict(frappe.conf, {"smartstock_amazon": {COMPANY_ID: {"enabled": True}}}), patch("smartstock.migration._apply") as apply:
            with self.assertRaisesRegex(MigrationRefused, "Amazon order intake must be off"):
                rehearse(synthetic())
            apply.assert_not_called()
        self.assertEqual(counts(), before)

    def test_disabled_amazon_profile_does_not_block_rehearsal(self):
        with patch.dict(frappe.conf, {"smartstock_amazon": {COMPANY_ID: {"enabled": False}}}):
            self.assertTrue(rehearse(synthetic())["reconciliation"]["match"])

    def test_a_failed_preflight_imports_nothing_and_says_why(self):
        e = synthetic()
        e["memberships"][0]["active"] = False
        before = counts()
        with self.assertRaises(MigrationRefused) as caught:
            rehearse(e)
        self.assertIn("owner_count", str(caught.exception))
        self.assertEqual(counts(), before)

    def test_disabled_sole_owner_is_refused_without_migration_writes(self):
        e = synthetic()
        e["users"][0]["enabled"] = False
        before = counts()
        with patch("smartstock.migration._apply") as apply:
            with self.assertRaisesRegex(MigrationRefused, "owner_user_disabled"):
                rehearse(e)
            apply.assert_not_called()
        self.assertEqual(counts(), before)

    def test_reconciliation_requires_the_same_enabled_target_owner(self):
        e = synthetic()
        result = rehearse(e)
        self.assertTrue(result["reconciliation"]["companies"][0]["enabled_owner_match"])
        before = counts()
        real_apply = migration._apply

        def disable_fixture_owner(export):
            real_apply(export)
            frappe.db.set_value("User", e["users"][0]["email"], "enabled", 0)

        with patch("smartstock.migration._apply", disable_fixture_owner):
            with self.assertRaisesRegex(MigrationRefused, r'"enabled_owner_match": false'):
                rehearse(e)
        self.assertEqual(frappe.db.get_value("User", e["users"][0]["email"], "enabled"), 1)
        self.assertEqual(counts(), before)

    def test_rehearsal_preserves_an_intentionally_disabled_non_owner(self):
        e = synthetic()
        e["users"][1]["enabled"] = False
        try:
            result = rehearse(e)
            self.assertTrue(result["reconciliation"]["companies"][0]["enabled_owner_match"])
            self.assertEqual(frappe.db.get_value("User", e["users"][1]["email"], "enabled"), 0)
        finally:
            rehearse(synthetic())  # Restore the baseline shared with other fixture tests.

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

    def test_duplicate_company_name_is_refused_before_either_company_is_written(self):
        e = synthetic()
        company, owner = u("name-clash-company"), u("name-clash-owner")
        e["companies"].append({"id": company, "name": " rehearsal CO ", "abbr": "DUP"})
        e["users"].append({"id": owner, "email": "duplicate-company-owner@example.test"})
        e["memberships"].append({"company_id": company, "user_id": owner, "role": "Owner", "active": True})
        before = counts()
        with patch("smartstock.migration._apply") as apply:
            with self.assertRaisesRegex(MigrationRefused, "duplicate_company_name"):
                rehearse(e)
            apply.assert_not_called()
        self.assertEqual(counts(), before)

    def test_a_conflicting_shelf_and_warehouse_name_is_refused_before_import(self):
        e = synthetic()
        e["warehouses"].append({"id": u("shelf-clash"), "company_id": COMPANY_ID, "name": "Rehearsal Hall R-01"})
        before = counts()
        with patch("smartstock.migration._apply") as apply:
            with self.assertRaisesRegex(MigrationRefused, "duplicate_warehouse_target"):
                rehearse(e)
            apply.assert_not_called()
        self.assertEqual(counts(), before)

    def test_target_company_mapping_cannot_be_reassigned_or_renamed_by_a_rehearsal(self):
        source = synthetic()
        rehearse(source)
        before = counts()
        different_id = json.loads(json.dumps(source).replace(COMPANY_ID, u("another-company-id")))
        different_name = synthetic()
        different_name["companies"][0]["name"] = "A different ERPNext company"
        for candidate, message in (
            (different_id, "already linked to a different SmartStock company ID"),
            (different_name, "already linked to a different ERPNext company"),
        ):
            with self.subTest(message=message), patch("smartstock.migration._apply") as apply:
                with self.assertRaisesRegex(MigrationRefused, message):
                    rehearse(candidate)
                apply.assert_not_called()
        self.assertEqual(counts(), before)
        self.assertEqual(frappe.db.get_value("SmartStock Company", COMPANY_ID, "company"), source["companies"][0]["name"])

    def test_an_existing_erpnext_company_must_match_the_export_abbreviation(self):
        e = synthetic()
        e["companies"][0]["abbr"] = "DIFF"
        before = counts()
        with patch("smartstock.migration._apply") as apply:
            with self.assertRaisesRegex(MigrationRefused, "exact name and abbreviation"):
                rehearse(e)
            apply.assert_not_called()
        self.assertEqual(counts(), before)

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

    def test_rerun_refuses_stale_warehouse_assignments_and_rolls_back_new_ones(self):
        e = synthetic()
        warehouse = e["warehouses"][0]["id"]
        success = rehearse(e)
        self.assertTrue(success["reconciliation"]["companies"][0]["warehouse_assignments_match"])
        filters = {"company": COMPANY_ID}
        member = frappe.db.get_value("SmartStock Company Membership", {**filters, "user": "rehearsal-worker@example.test"})
        owner = frappe.db.get_value("SmartStock Company Membership", {**filters, "user": "rehearsal-owner@example.test"})
        self.assertIsNotNone(member)
        self.assertIsNotNone(owner)
        before = counts()
        # Move the same warehouse in the source instead of adding another warehouse
        # to the company fixture shared with the subsequent migration tests.
        e["memberships"][2]["warehouse_ids"] = []
        e["memberships"][0]["warehouse_ids"] = [warehouse]
        with self.assertRaises(MigrationRefused) as refused:
            rehearse(e)
        result = json.loads(str(refused.exception))["reconciliation"]
        self.assertEqual(result["companies"][0]["found"], result["companies"][0]["expected"])
        self.assertFalse(result["companies"][0]["warehouse_assignments_match"])
        self.assertFalse(result["match"])
        self.assertEqual(counts(), before)
        self.assertEqual(frappe.get_all("SmartStock Warehouse Assignment", {"membership": member}, pluck="warehouse"), [warehouse])
        self.assertEqual(frappe.get_all("SmartStock Warehouse Assignment", {"membership": owner}, pluck="warehouse"), [])

    def test_tracked_target_item_refuses_opening_stock_before_writes(self):
        export = synthetic()
        rehearse(export)
        tracked = frappe.db.get_value("SmartStock Company Product", u("p2"), "item")
        self.assertIsNotNone(tracked)
        export["opening_stock"] = [
            {"company_id": COMPANY_ID, "product_id": u(product), "location_id": u("r01"),
             "quantity": 2, "valuation_rate": "7.10"}
            for product in ("p1", "p2")
        ]
        company = export["companies"][0]["name"]

        def posted_documents():
            # The shared fixture company may already have synthetic stock from another test.
            return {
                table: frappe.get_all(table, {"company": company}, pluck="name", order_by="name")
                for table in ("Stock Reconciliation", "Stock Ledger Entry", "GL Entry")
            }

        for field in ("has_serial_no", "has_batch_no"):
            with self.subTest(field=field):
                frappe.db.set_value("Item", tracked, {"has_serial_no": 0, "has_batch_no": 0, **{field: 1}})
                before = (counts(), posted_documents())
                with patch("smartstock.migration._apply") as apply:
                    with self.assertRaisesRegex(MigrationRefused, "^Opening stock row 2 maps to a tracked item") as refused:
                        rehearse(export)
                    apply.assert_not_called()
                self.assertNotIn(tracked, str(refused.exception))
                self.assertEqual((counts(), posted_documents()), before)

    def test_opening_stock_posts_exact_balances_once_and_refuses_changed_replay(self):
        e = synthetic()
        company = e["companies"][0]["name"]
        root = frappe.db.get_value("Account", {
            "company": company, "root_type": "Asset", "is_group": 1, "parent_account": ["is", "not set"],
        })
        self.assertTrue(root, "The fixture company must have an asset account tree.")
        account = frappe.get_doc({
            "doctype": "Account", "account_name": "SmartStock Rehearsal Opening Offset",
            "company": company, "parent_account": root, "is_group": 0,
        }).insert(ignore_permissions=True).name
        e["opening_stock"] = [
            {"company_id": COMPANY_ID, "product_id": e["products"][0]["id"], "location_id": e["locations"][0]["id"],
             "quantity": 3, "valuation_rate": "21.25"},
            {"company_id": COMPANY_ID, "product_id": e["products"][1]["id"], "location_id": e["locations"][1]["id"],
             "quantity": 2, "valuation_rate": "7.10"},
        ]
        docs = {"company": company, "purpose": "Opening Stock", "docstatus": 1}

        def bin_balances():
            rows = []
            for balance in e["opening_stock"]:
                item = frappe.db.get_value("SmartStock Company Product", balance["product_id"], "item")
                shelf = frappe.db.get_value("SmartStock Location", balance["location_id"], "erpnext_warehouse")
                stock = frappe.db.get_value("Bin", {"item_code": item, "warehouse": shelf}, ["actual_qty", "stock_value"], as_dict=True)
                self.assertIsNotNone(stock)
                rows.append((Decimal(str(stock.actual_qty)), Decimal(str(stock.stock_value))))
            return rows

        def ledger_ids():
            return {
                table: frappe.get_all(table, {"company": company, "is_cancelled": 0}, pluck="name", order_by="name")
                for table in ("Stock Ledger Entry", "GL Entry")
            }

        with patch.dict(frappe.conf, {"smartstock_migration_opening_accounts": {COMPANY_ID: account}}):
            first = rehearse(e)
            (opening,) = first["reconciliation"]["opening_stock"]
            self.assertEqual((opening["company_id"], opening["lines"], Decimal(opening["value"])),
                             (COMPANY_ID, 2, Decimal("77.95")))
            self.assertEqual(frappe.get_all("Stock Reconciliation", docs, pluck="name"), [opening["stock_reconciliation"]])
            self.assertEqual(frappe.db.get_value("Stock Reconciliation", opening["stock_reconciliation"], "expense_account"), account)
            expected = [(3, Decimal("63.75")), (2, Decimal("14.20"))]
            self.assertEqual(bin_balances(), expected)
            posted = ledger_ids()
            self.assertEqual(len(posted["Stock Ledger Entry"]), 2)
            self.assertTrue(posted["GL Entry"])
            self.assertEqual(opening["stock_ledger_rows"], 2)
            self.assertEqual(opening["general_ledger_rows"], len(posted["GL Entry"]))
            self.assertEqual(rehearse(e), first)

            # A correct Bin and submitted opening by themselves cannot prove
            # that the native accounting entry is still intact.
            offset = frappe.db.get_value("GL Entry", {
                "voucher_type": "Stock Reconciliation", "voucher_no": opening["stock_reconciliation"],
                "account": account, "is_cancelled": 0,
            })
            self.assertTrue(offset)
            frappe.db.savepoint("test_missing_offset")
            try:
                frappe.db.set_value("GL Entry", offset, "is_cancelled", 1)
                with self.assertRaisesRegex(MigrationRefused, "opening ledger"):
                    rehearse(e)
            finally:
                frappe.db.rollback(save_point="test_missing_offset")

            e["opening_stock"][0]["quantity"] = 4
            e["products"][0]["approved_rate"] = "99.99"
            with self.assertRaisesRegex(MigrationRefused, "balances differ from the posted opening"):
                rehearse(e)
            self.assertEqual(frappe.get_all("Stock Reconciliation", docs, pluck="name"), [opening["stock_reconciliation"]])
            self.assertEqual(bin_balances(), expected)
            self.assertEqual(ledger_ids(), posted)
            rate = frappe.db.get_value("SmartStock Company Product", e["products"][0]["id"], "approved_rate")
            self.assertEqual(Decimal(str(rate)), Decimal("12.50"))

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
