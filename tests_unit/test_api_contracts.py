"""Offline contracts for SmartStock RPC methods and warehouse export privacy."""

import ast
import csv
import io
import re
import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401  (installs the test-only Frappe stub)

from smartstock import access, stock_reads, stock_report
from smartstock.access import AccessError
from smartstock.fixture_data import COMPANY_A, COMPANY_B

ROOT = Path(__file__).resolve().parents[1]


class ApiMethodContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse((ROOT / "smartstock/api/v1.py").read_text())
        cls.methods = {}
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and ast.unparse(decorator.func) == "frappe.whitelist":
                    options = {kw.arg: ast.literal_eval(kw.value) for kw in decorator.keywords}
                    cls.methods[node.name] = options.get("methods")

    def test_each_rpc_explicitly_accepts_one_method(self):
        for name, methods in self.methods.items():
            with self.subTest(name=name):
                self.assertIn(methods, (["GET"], ["POST"]))

    def test_client_literal_calls_match_server_methods(self):
        client = (ROOT / "frontend/src/api.ts").read_text()
        calls = set(re.findall(r'\(\s*"(GET|POST)"\s*,\s*"([a-z_]+)"', client))
        for name in ("list_counts", "stock_report_csv"):
            self.assertIn(("GET", name), calls)
        for method, name in calls:
            with self.subTest(name=name):
                self.assertEqual(self.methods.get(name), [method])

    def test_sensitive_changes_require_post_even_if_client_changes(self):
        for name in (
            "accept_invitation", "update_member", "transfer_ownership", "set_portal_access",
            "post_receipt", "count_stock", "confirm_pick", "dispatch_order", "issue_invoice",
            "record_supplier_payment", "record_customer_payment", "decide_datev_batch",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.methods[name], ["POST"])


class StockExportPrivacy(unittest.TestCase):
    def test_no_browser_session_cannot_read_an_export(self):
        framework = Row(local=Row(), db=Mock())
        with patch.object(access, "frappe", framework), self.assertRaises(AccessError) as denied:
            stock_report.stock_report(COMPANY_A)
        self.assertEqual(denied.exception.status, 401)
        framework.db.get_value.assert_not_called()

    def test_revoked_member_fails_before_any_export_reads(self):
        framework = Mock()
        framework.db.get_value.return_value = None
        with patch.object(access, "_active_actor", return_value={"login": "member"}), \
                patch.object(access, "frappe", framework), patch.object(stock_report, "frappe") as report_db, \
                self.assertRaises(AccessError) as denied:
            stock_report.stock_report(COMPANY_A)
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(framework.db.get_value.call_args.args[1], {"user": "member", "company": COMPANY_A, "active": 1})
        report_db.get_all.assert_not_called()
        report_db.db.sql.assert_not_called()

    def test_no_stock_permission_denies_before_warehouse_or_value_queries(self):
        with patch.object(stock_reads, "require_company_access", return_value=Row(capabilities=())), \
                patch.object(stock_report, "frappe") as db, self.assertRaises(AccessError) as denied:
            stock_report.stock_report(COMPANY_A)
        self.assertEqual(denied.exception.status, 403)
        db.get_all.assert_not_called()
        db.db.sql.assert_not_called()
        db.get_cached_value.assert_not_called()

    def test_assigned_employee_sees_quantities_without_valuation_in_rows_or_totals(self):
        # Exercise the query with a private in-memory dataset and SQLite's named parameters.
        sql = sqlite3.connect(":memory:")
        self.addCleanup(sql.close)
        sql.executescript("""
            CREATE TABLE `tabSmartStock Warehouse` (name, warehouse, company);
            CREATE TABLE `tabWarehouse` (name, warehouse_name, company, is_group);
            CREATE TABLE `tabSmartStock Location` (warehouse, location_code, erpnext_warehouse);
            CREATE TABLE `tabBin` (warehouse, item_code, actual_qty, reserved_stock, stock_value);
            CREATE TABLE `tabSmartStock Company Product` (company, item, sku, unit_code);
            CREATE TABLE `tabSmartStock Warehouse Assignment` (membership, warehouse);
            INSERT INTO `tabSmartStock Warehouse Assignment` VALUES ('member','w1'),('member','w1'),
                ('other','w2'),('member','w3');
            INSERT INTO `tabWarehouse` VALUES ('q','SmartStock Returns Quarantine','A',0);
            INSERT INTO `tabBin` VALUES ('q','i1',7,0,200);
        """)
        for index, company, erp in [(1, COMPANY_A, "A"), (2, COMPANY_A, "A"), (3, COMPANY_B, "B")]:
            warehouse, facility, shelf, item = (f"{key}{index}" for key in ("w", "f", "s", "i"))
            sql.execute("INSERT INTO `tabSmartStock Warehouse` VALUES (?,?,?)", (warehouse, facility, company))
            sql.execute("INSERT INTO `tabWarehouse` VALUES (?,?,?,0)", (facility, facility, erp))
            sql.execute("INSERT INTO `tabSmartStock Location` VALUES (?,?,?)", (warehouse, shelf, shelf))
            sql.execute("INSERT INTO `tabBin` VALUES (?,?,5,1,193.25)", (shelf, item))
            sql.execute("INSERT INTO `tabSmartStock Company Product` VALUES (?,?,?,'pcs')", (company, item, item))
        db = Mock()
        db.db.sql.side_effect = lambda query, params: sql.execute(re.sub(r"%\((\w+)\)s", r":\1", query), params).fetchall()
        employee = Row(company_id=COMPANY_A, erpnext_company="A", membership="member", capabilities=("view_stock",))
        with patch.object(stock_reads, "require_company_access", return_value=employee), patch.object(stock_report, "frappe", db):
            result = stock_report.stock_report(COMPANY_A)
            totals = stock_report.stock_totals(COMPANY_A)
        self.assertEqual(totals, {"on_hand": "5", "reserved": "1", "unavailable": "0", "value": None, "currency": ""})
        row, = csv.DictReader(io.StringIO(result["csv"]))
        self.assertEqual(row["warehouse"], "f1")
        self.assertEqual((row["on_hand"], row["reserved"], row["available"]), ("5", "1", "4"))
        self.assertEqual((row["stock_value"], row["currency"]), ("", ""))
        self.assertEqual((result["stock_value"], result["currency"]), (None, ""))
        db.get_cached_value.assert_not_called()


class OperatorScope(unittest.TestCase):
    def test_confidential_operator_routes_are_explicitly_scoped(self):
        from smartstock.security_recovery import OPERATION_PERMISSIONS, operations_for_role
        for role, read, write in (
            ("Cashier", "pos_result", "complete_checkout"),
            ("Receiver", "putaway_result", "confirm_putaway"),
            ("Dispatcher", "transfer_result", "request_transfer"),
        ):
            with self.subTest(role=role):
                for name in (read, write):
                    self.assertIn(name, operations_for_role(role))
                    self.assertNotIn(name, operations_for_role("Viewer"))
                    self.assertTrue(OPERATION_PERMISSIONS[name].sensitive)
                self.assertEqual(OPERATION_PERMISSIONS[read].methods, ("GET",))
                self.assertTrue(OPERATION_PERMISSIONS[write].requires_csrf)
