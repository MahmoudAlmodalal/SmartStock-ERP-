import unittest
from datetime import date

from smartstock.reporting_policy import ReportingError
from smartstock.reporting_wiring import (
    aging_preview, cashier_discrepancy_preview, export_preview,
    parse_definition_row, parse_document_row, performance_preview,
    profitability_preview, run_report_preview, sales_summary_preview,
    slow_moving_days_from_config, stock_aging_preview, viewer_from_config,
)

CONFIG = {
    "smartstock_reporting_roles": {
        "owner1": "owner", "wh1": "warehouse", "bm1": "branch_manager"},
    "smartstock_reporting_branches": {"bm1": "Riyadh"},
}
DEF = {"name": "Jan sales", "metric": "sales", "currency": "sar",
       "period_start": "2026-01-01", "period_end": "2026-01-31",
       "source_doctypes": ["Sales Invoice"]}
DOCS = [
    {"doctype": "Sales Invoice", "document_id": "SI-1", "amount_cents": 1000,
     "currency": "SAR", "posted_on": "2026-01-05", "branch": "Riyadh"},
    {"doctype": "Sales Invoice", "document_id": "SI-2", "amount_cents": 500,
     "currency": "SAR", "posted_on": "2026-01-20", "branch": "Jeddah"},
    {"doctype": "Sales Invoice", "document_id": "SI-3", "amount_cents": 999,
     "currency": "SAR", "posted_on": "2026-02-01", "branch": "Riyadh"},
]


class ReportingWiringTests(unittest.TestCase):
    def setUp(self):
        self.owner = viewer_from_config(CONFIG, "owner1")
        self.definition = parse_definition_row(dict(DEF))

    def test_viewer_fail_closed(self):
        for cfg, user in (({}, "owner1"), (CONFIG, "ghost"), (None, "owner1")):
            with self.assertRaises(ReportingError):
                viewer_from_config(cfg, user)

    def test_branch_manager_gets_branch(self):
        self.assertEqual(viewer_from_config(CONFIG, "bm1").branch, "Riyadh")

    def test_definition_row_strict(self):
        with self.assertRaises(ReportingError):
            parse_definition_row({**DEF, "surprise": 1})
        with self.assertRaises(ReportingError):
            parse_definition_row({**DEF, "period_start": "not-a-date"})
        with self.assertRaises(ReportingError):
            parse_definition_row({**DEF, "include_reversals": "yes"})

    def test_document_row_rejects_float_cents(self):
        with self.assertRaises(ReportingError):
            parse_document_row({**DOCS[0], "amount_cents": 10.5})

    def test_run_preview_total_and_drill_down(self):
        out = run_report_preview(self.owner, self.definition, DOCS)
        self.assertEqual(out["total_cents"], 1500)
        self.assertEqual(out["document_count"], 2)
        self.assertEqual(sum(a for _, _, a in out["drill_down"]), 1500)
        self.assertEqual(len(out["fingerprint"]), 64)

    def test_historical_cutoff(self):
        out = run_report_preview(self.owner, self.definition, DOCS,
                                 cutoff="2026-01-10")
        self.assertEqual(out["total_cents"], 1000)

    def test_warehouse_denied_financial_metric(self):
        definition = parse_definition_row({**DEF, "metric": "profitability"})
        with self.assertRaises(ReportingError):
            run_report_preview(viewer_from_config(CONFIG, "wh1"),
                               definition, DOCS)

    def test_branch_manager_confined(self):
        bm = viewer_from_config(CONFIG, "bm1")
        with self.assertRaises(ReportingError):
            run_report_preview(bm, self.definition, DOCS)
        own = parse_definition_row({**DEF, "branch": "Riyadh"})
        self.assertEqual(run_report_preview(bm, own, DOCS)["total_cents"], 1000)

    def test_mixed_currency_rejected(self):
        with self.assertRaises(ReportingError):
            run_report_preview(self.owner, self.definition,
                               [{**DOCS[0], "currency": "EUR"}])

    def test_performance_by_branch(self):
        rows = performance_preview(self.owner, self.definition, DOCS,
                                   group_field="branch")
        self.assertEqual([(r[0], r[1]) for r in rows],
                         [("Jeddah", 500), ("Riyadh", 1000)])

    def test_aging_preview(self):
        definition = parse_definition_row(
            {**DEF, "metric": "receivables_aging"})
        out = aging_preview(self.owner, definition, [
            {"document_id": "SI-9", "party": "Acme", "amount_cents": 700,
             "due_on": "2026-01-01"}], as_of="2026-02-15")
        self.assertEqual(out["total_cents"], 700)
        self.assertEqual(out["overdue_cents"], 700)

    def test_stock_aging_and_slow_moving_config(self):
        definition = parse_definition_row({**DEF, "metric": "stock_aging"})
        out = stock_aging_preview(self.owner, definition, [
            {"sku": "pc-1", "quantity": 2, "unit_cost_cents": 300,
             "received_on": "2025-09-01", "last_movement_on": "2025-09-02"}],
            as_of=date(2026, 1, 31), config={})
        self.assertEqual(out["slow_moving_value_cents"], 600)
        with self.assertRaises(ReportingError):
            slow_moving_days_from_config({"smartstock_slow_moving_days": 0})

    def test_sales_summary_distinct_views(self):
        out = sales_summary_preview(self.owner, self.definition, {
            "gross_receipts_cents": 1200, "refunds_cents": 200,
            "returns_cents": 100, "credits_cents": 50,
            "collected_cents": 900, "invoiced_cents": 1100})
        self.assertEqual(out.revenue_cents, 950)
        self.assertEqual(out.net_collections_cents, 700)
        self.assertEqual(out.outstanding_cents, 50)

    def test_profitability_no_double_count(self):
        definition = parse_definition_row({**DEF, "metric": "profitability"})
        out = profitability_preview(self.owner, definition, {
            "invoiced_cents": 10000, "cogs_cents": 6000,
            "freight_cents": 500, "freight_capitalised_in_cogs": True,
            "costs_complete": False})
        self.assertEqual(out.profit_cents, 4000)
        self.assertTrue(out.provisional)

    def test_cashier_discrepancies(self):
        definition = parse_definition_row(
            {**DEF, "metric": "cashier_discrepancy"})
        out = cashier_discrepancy_preview(self.owner, definition, [
            {"cashier": "a", "expected_cents": 880, "counted_cents": 870},
            {"cashier": "b", "expected_cents": 100, "counted_cents": 100}])
        self.assertEqual(out, (("a", -10),))

    def test_export_permission_and_shape(self):
        out = export_preview(self.owner, self.definition, "csv", DOCS)
        self.assertEqual((out["format"], out["row_count"]), ("csv", 2))
        with self.assertRaises(ReportingError):
            export_preview(self.owner, self.definition, "xlsx", DOCS)


if __name__ == "__main__":
    unittest.main()
