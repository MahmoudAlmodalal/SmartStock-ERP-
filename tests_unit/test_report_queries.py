"""Run reporting projections over small relational fixtures without a Frappe site."""

import re
import sqlite3
import sys
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import stock_report
from smartstock.fixture_data import COMPANY_A

spec = spec_from_file_location("report_service", Path(__file__).parents[1] / "smartstock" / "operations_report.py")
operations_report = module_from_spec(spec)
with patch.dict(sys.modules, {
    "smartstock.datev": SimpleNamespace(_date=None),
    "smartstock.suppliers": SimpleNamespace(SUPPLIER_ORDER="SmartStock Supplier Order"),
}):
    spec.loader.exec_module(operations_report)


class TestReportQueries(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.access = SimpleNamespace(
            company_id=COMPANY_A, membership="member", erpnext_company="A", capabilities=("manage_catalog",)
        )
        self.db = Mock()
        self.db.sql.side_effect = lambda sql, params: self.conn.execute(
            re.sub(r"%\((\w+)\)s", r":\1", sql), params
        ).fetchall()
        for target, attr, replacement in (
            (stock_report.frappe, "db", self.db),
            (stock_report.frappe, "conf", {}),
            (stock_report.frappe, "get_cached_value", Mock(return_value="EUR")),
            (stock_report, "_require", Mock(return_value=self.access)),
        ):
            handle = patch.object(target, attr, replacement, create=True)
            handle.start()
            self.addCleanup(handle.stop)

    def test_stock_summary_and_export_scope_with_duplicates_quarantine_and_empty_rows(self):
        self.conn.executescript("""
            CREATE TABLE tabWarehouse(name, company, warehouse_name, is_group);
            CREATE TABLE `tabSmartStock Warehouse`(name, warehouse, company);
            CREATE TABLE `tabSmartStock Location`(warehouse, location_code, erpnext_warehouse);
            CREATE TABLE `tabSmartStock Company Product`(item, company, sku, unit_code);
            CREATE TABLE `tabSmartStock Warehouse Assignment`(membership, warehouse);
            CREATE TABLE tabBin(warehouse, item_code, actual_qty, reserved_stock, stock_value);
            INSERT INTO tabWarehouse VALUES ('w1','A','North',1),('w2','A','South',1),
                ('q','A','SmartStock Returns Quarantine',0);
            INSERT INTO `tabSmartStock Warehouse` VALUES ('one','w1','company'),('two','w2','company');
            INSERT INTO `tabSmartStock Location` VALUES ('one','A-1','s1'),('two','B-1','s2');
            INSERT INTO `tabSmartStock Company Product` VALUES ('ram','company','RAM','pcs'),('cpu','other','CPU','pcs');
            INSERT INTO `tabSmartStock Warehouse Assignment` VALUES ('member','one'), ('member','one');
            INSERT INTO tabBin VALUES ('s1','ram',3,1,15.25), ('s2','ram',4,0,20), ('q','ram',1,0,5),
                ('s1','cpu',40,0,400), ('s1','ram',0,0,123), ('staging','ram',12,0,40);
        """.replace("'company'", "'" + COMPANY_A + "'"))
        for caps, membership, totals, count in (
            (("manage_catalog",), "member", ("8", "1", "1", "40.25", "EUR"), 3),
            (("manage_memberships",), "member", ("3", "1", "0", "15.25", "EUR"), 1),
            (("view_stock",), "member", ("3", "1", "0", None, ""), 1),
            (("view_stock",), "unassigned", ("0", "0", "0", None, ""), 0),
        ):
            with self.subTest(caps=caps, membership=membership):
                self.access.capabilities, self.access.membership = caps, membership
                self.db.sql.reset_mock()
                summary = stock_report.stock_totals(COMPANY_A)
                self.assertEqual(tuple(summary.values()), totals)
                report = stock_report.stock_report(COMPANY_A)
                self.assertEqual(report["rows"], count)
                self.assertEqual(tuple(report[k] for k in (
                    "total_on_hand", "total_reserved", "total_unavailable", "stock_value", "currency",
                )), totals)
                self.assertEqual(self.db.sql.call_count, 2)
        stock_report.frappe.conf["smartstock_interwarehouse"] = {COMPANY_A: {"transit": "truck", "received": "other"}}
        self.conn.executescript("""
            INSERT INTO tabWarehouse VALUES ('truck','A','Transfer Transit',0),('other','B','Transfer Inbound',0);
            INSERT INTO tabBin VALUES ('truck','ram',2,0,10),('other','ram',25,0,125);
        """)
        self.access.capabilities = ("manage_catalog",)
        self.assertEqual(tuple(stock_report.stock_totals(COMPANY_A).values()), ("10", "1", "3", "50.25", "EUR"))
        self.access.capabilities = ("view_stock",)
        self.assertEqual(stock_report.stock_report(COMPANY_A)["rows"], 0)

    def test_aggregate_each_native_document_once_and_exclude_cancelled_or_unrelated_documents(self):
        self.conn.executescript("""
            CREATE TABLE `tabSmartStock Order`(company, sales_invoice, credit_note);
            CREATE TABLE `tabSmartStock Shipment`(company, sales_invoice, credit_note);
            CREATE TABLE `tabSmartStock Shipment Return`(company, credit_note);
            CREATE TABLE `tabSmartStock Repair`(company, sales_invoice);
            CREATE TABLE `tabSmartStock Supplier Order`(company, purchase_invoice, purchase_credit);
            CREATE TABLE `tabSales Invoice`(name, company, docstatus, posting_date, currency, grand_total, base_grand_total);
            CREATE TABLE `tabPurchase Invoice`(name, company, docstatus, posting_date, currency, grand_total, base_grand_total);
            INSERT INTO `tabSmartStock Order` VALUES ('company','sale','credit'),('other','wrong',NULL);
            INSERT INTO `tabSmartStock Shipment` VALUES ('company','sale','credit'), ('company','late',NULL);
            INSERT INTO `tabSmartStock Shipment Return` VALUES ('company','credit'),('company','part');
            INSERT INTO `tabSmartStock Repair` VALUES ('company','repair'),('company','cancel'),('company','foreign');
            INSERT INTO `tabSmartStock Supplier Order` VALUES ('company','bill','return');
            INSERT INTO `tabSales Invoice` VALUES
                ('sale','A',1,'2026-12-01','EUR',52,52), ('credit','A',1,'2026-12-10','EUR',-5,-5),
                ('part','A',1,'2026-12-31','EUR',-3,-3), ('repair','A',1,'2026-12-12','USD',10,9),
                ('cancel','A',2,'2026-12-01','EUR',2,2), ('foreign','B',1,'2026-12-01','EUR',3,3),
                ('wrong','A',1,'2026-12-01','EUR',4,4), ('late','A',1,'2027-01-01','EUR',5,5);
            INSERT INTO `tabPurchase Invoice` VALUES
                ('bill','A',1,'2026-12-01','EUR',20,20),('return','A',1,'2026-12-31','EUR',-4,-4);
        """.replace("'company'", "'" + COMPANY_A + "'"))
        args = self.access, "2026-12-01", "2026-12-31"
        self.assertEqual(operations_report._financial_totals(*args, sales=True), [
            {"currency": "EUR", "total": "44", "base_currency": "EUR", "base_total": "53"},
            {"currency": "USD", "total": "10"},
        ])
        self.assertEqual(operations_report._financial_totals(*args, sales=False), [{"currency": "EUR", "total": "16"}])
        self.assertEqual(self.db.sql.call_count, 2)
