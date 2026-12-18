"""Stock report tests. Run on a fixture site: bench run-tests --app smartstock."""

import csv
import io
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    COMPANY_B,
    LOCATION_A1_A01,
    OWNER,
    PRODUCT_A,
    SINGLE_RECEIVER,
    VIEWER,
)
from smartstock.operations_report import stock_ageing, summary
from smartstock.stock_count import count_stock
from smartstock.stock_reads import list_balances
from smartstock.stock_report import _cell, stock_report
from smartstock.fixture_data import LOCATION_A1_A01, LOCATION_A2_A01, PRODUCT_A
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, put_stock
from smartstock.test_receiving import signed_in_as


def rows(report):
    return list(csv.DictReader(io.StringIO(report["csv"])))


class TestStockReport(IntegrationTestCase):
    def test_summary_matches_scoped_csv_totals_without_rendering_a_download(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(6)
        for actor in (ADMINISTRATOR, OWNER):
            with self.subTest(actor=actor), signed_in_as(actor):
                report = stock_report(COMPANY_A)
                with patch("smartstock.stock_report.csv.writer", side_effect=AssertionError("unexpected CSV")):
                    stock = summary(COMPANY_A)["stock"]
                self.assertEqual(stock, {
                    "on_hand": report["total_on_hand"], "reserved": report["total_reserved"],
                    "unavailable": report["total_unavailable"], "value": report["stock_value"],
                    "currency": report["currency"],
                })
        with signed_in_as(SINGLE_RECEIVER), self.assertRaises(AccessError):
            summary(COMPANY_A)

    def test_operations_report_uses_the_site_day_for_defaults_and_the_ageing_limit(self):
        original_getdate = frappe.utils.getdate

        def site_getdate(value=None, *args, **kwargs):
            return date(2027, 1, 1) if value is None else original_getdate(value, *args, **kwargs)

        keys = ("business_date", "period_start", "period_end")
        with signed_in_as(ADMINISTRATOR), patch.object(frappe.utils, "getdate", side_effect=site_getdate):
            defaults = summary(COMPANY_A)
            self.assertEqual(tuple(defaults[key] for key in keys), ("2027-01-01",) * 3)
            manual = summary(COMPANY_A, "2026-12-12", "2026-12-31")
            self.assertEqual(tuple(manual[key] for key in keys), ("2027-01-01", "2026-12-12", "2026-12-31"))
            with self.assertRaises(AccessError) as bad_range:
                summary(COMPANY_A, "2026-12-12")
            self.assertIn("period_end", bad_range.exception.fields)
            with self.assertRaises(AccessError) as future:
                stock_ageing(COMPANY_A, "2027-01-02")
            self.assertEqual(future.exception.code, "validation_error")
            self.assertIn("as_of", future.exception.fields)

    def test_the_report_totals_match_the_erpnext_balance_and_the_stock_view(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(6)
            on_hand, reserved, free = balance()
            report = stock_report(COMPANY_A)
            line = next(r for r in rows(report) if r["shelf"] == "A-01" and r["sku"] == "RAM-001" and r["warehouse"] == "North Receiving")
            self.assertEqual((line["on_hand"], line["reserved"], line["available"]), (on_hand, reserved, free))
            self.assertEqual(report["total_on_hand"], str(sum(int(r["on_hand"]) for r in rows(report))))
            self.assertEqual(report["csv"].splitlines()[0], "warehouse,shelf,sku,unit,on_hand,reserved,available,unavailable,stock_value,currency")
            self.assertTrue(line["stock_value"])
        with signed_in_as(SINGLE_RECEIVER):
            mine = stock_report(COMPANY_A)
            view = list_balances(COMPANY_A)["balances"]
            self.assertEqual(sum(int(r["on_hand"]) for r in rows(mine)), sum(int(float(b["total_quantity"])) for b in view))
            self.assertTrue(all(row["stock_value"] == "" for row in rows(mine)))

    def test_a_count_correction_shows_in_the_report(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            count_stock({"company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A, "counted_quantity": 9, "operation_reference": "rep-1"})
            line = next(r for r in rows(stock_report(COMPANY_A)) if r["shelf"] == "A-01" and r["warehouse"] == "North Receiving")
            self.assertEqual(line["on_hand"], "9")

    def test_ageing_export_uses_the_same_shelf_labels_and_authorized_warehouse_scope_as_stock(self):
        def reported(report, field):
            return {(row["warehouse"], row["shelf"]): Decimal(row[field])
                    for row in rows(report) if row["sku"] == "RAM-001"}

        day = frappe.utils.nowdate()
        with signed_in_as(ADMINISTRATOR):
            put_stock(6)
            put_stock(4, location_id=LOCATION_A2_A01)
            current = reported(stock_report(COMPANY_A), "on_hand")
            self.assertEqual(current, {("North Receiving", "A-01"): Decimal(6), ("South Receiving", "A-01"): Decimal(4)})
            self.assertEqual(reported(stock_ageing(COMPANY_A, day), "quantity"), current)
            # signed_in_as rolls back the seeded stock when its context exits.
            with acting_as(OWNER):
                own = reported(stock_report(COMPANY_A), "on_hand")
                self.assertEqual(own, {("North Receiving", "A-01"): Decimal(6)})
                self.assertEqual(reported(stock_ageing(COMPANY_A, day), "quantity"), own)

    def test_a_viewer_or_a_member_of_another_company_gets_only_what_is_assigned(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(3)
        with signed_in_as(VIEWER):
            self.assertEqual(rows(stock_report(COMPANY_A)), [])
        with signed_in_as(OWNER):
            self.assertEqual(rows(stock_report(COMPANY_B)), [])
            self.assertTrue(all(r["warehouse"] == "North Receiving" for r in rows(stock_report(COMPANY_A))))

    def test_a_cell_that_looks_like_a_formula_is_neutralized(self):
        self.assertEqual([_cell(v) for v in ("=SUM(A1)", "+1", "-1", "@x", "RAM-001")], ["'=SUM(A1)", "'+1", "'-1", "'@x", "RAM-001"])
