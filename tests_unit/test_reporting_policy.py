"""SS-15 (#51): reporting, dashboards and business analytics."""

import unittest
from datetime import date, timedelta

from smartstock.reporting_policy import (
    AgingItem,
    ReportDefinition,
    ReportLine,
    ReportingError,
    SourceDocument,
    StockItem,
    Viewer,
    aging_bucket,
    aging_report,
    build_line,
    cashier_discrepancies,
    drill_down,
    performance_by,
    profitability,
    report_total,
    require_export_access,
    require_report_access,
    sales_summary,
    select_documents,
    slow_moving_value,
    stock_aging,
)

START, END = date(2026, 12, 1), date(2026, 12, 31)


def definition(**kw):
    kw.setdefault("metric", "sales")
    kw.setdefault("currency", "EUR")
    return ReportDefinition("December sales", period_start=START,
                            period_end=END,
                            source_doctypes=("Sales Invoice",), **kw)


def doc(doc_id="INV-1", amount=11900, **kw):
    kw.setdefault("posted_on", date(2026, 12, 10))
    kw.setdefault("currency", "EUR")
    return SourceDocument("Sales Invoice", doc_id, amount, **kw)


class DefinitionTest(unittest.TestCase):
    def test_reproducible_fingerprint(self):
        self.assertEqual(definition().fingerprint, definition().fingerprint)
        self.assertNotEqual(definition().fingerprint,
                            definition(include_reversals=True).fingerprint)
        self.assertNotEqual(definition().fingerprint,
                            definition(branch="Berlin").fingerprint)
        self.assertNotEqual(definition().fingerprint,
                            definition(version=2).fingerprint)
        with self.assertRaises(ReportingError):
            definition(currency="EURO")
        with self.assertRaises(ReportingError):
            ReportDefinition("x", "sales", "EUR", END, START, ("SI",))

    def test_selection_period_source_branch_cutoff(self):
        docs = (doc("INV-1"), doc("INV-2", posted_on=date(2026, 11, 30)),
                doc("INV-3", branch="Berlin"), doc("INV-4", branch="Munich"),
                SourceDocument("Payment", "PAY-1", 100, "EUR",
                               date(2026, 12, 10)))
        selected = select_documents(definition(branch="Berlin"), docs)
        self.assertEqual([d.document_id for d in selected], ["INV-3"])
        historical = select_documents(definition(), docs,
                                      cutoff=date(2026, 12, 9))
        self.assertEqual(historical, ())  # nothing posted by the cutoff

    def test_reversal_inclusion_rules(self):
        docs = (doc("INV-1"), doc("INV-1R", amount=-11900, is_reversal=True),
                doc("INV-2", amount=5000, reversed=True),
                doc("INV-2R", amount=-5000, is_reversal=True))
        excluded = select_documents(definition(), docs)
        self.assertEqual([d.document_id for d in excluded], ["INV-1"])
        netted = select_documents(definition(include_reversals=True), docs)
        self.assertEqual(sum(d.amount_cents for d in netted), 0)

    def test_mixed_currency_rejected_not_summed(self):
        with self.assertRaises(ReportingError):
            select_documents(definition(), (doc(), doc("INV-2", currency="USD")))


class DrillDownTest(unittest.TestCase):
    def test_line_reconciles_to_source_refs(self):
        line = build_line("Berlin", (doc("INV-1"), doc("INV-2", amount=100)))
        self.assertEqual(line.amount_cents, 12000)
        self.assertEqual(drill_down(line),
                         (("Sales Invoice", "INV-1", 11900),
                          ("Sales Invoice", "INV-2", 100)))
        self.assertEqual(report_total((line, build_line("Empty", ()))), 12000)

    def test_orphan_or_mismatched_total_rejected(self):
        with self.assertRaises(ReportingError):  # total without sources
            ReportLine("Magic", 99900, ())
        with self.assertRaises(ReportingError):  # sources do not sum to total
            ReportLine("Wrong", 1, (doc(),))


class SalesSummaryTest(unittest.TestCase):
    def test_money_views_stay_distinct(self):
        summary = sales_summary(gross_receipts_cents=200000, refunds_cents=5000,
                                returns_cents=10000, credits_cents=2000,
                                collected_cents=150000, invoiced_cents=190000)
        self.assertEqual(summary.revenue_cents, 178000)
        self.assertEqual(summary.net_collections_cents, 145000)
        self.assertEqual(summary.outstanding_cents, 28000)
        self.assertEqual(summary.gross_receipts_cents, 200000)
        with self.assertRaises(ReportingError):
            sales_summary(gross_receipts_cents=100, refunds_cents=200,
                          returns_cents=0, credits_cents=0,
                          collected_cents=0, invoiced_cents=0)


class AgingTest(unittest.TestCase):
    def test_bucket_boundaries(self):
        as_of = date(2026, 12, 31)
        cases = [(0, "current"), (-5, "current"), (1, "1-30"), (30, "1-30"),
                 (31, "31-60"), (60, "31-60"), (61, "61-90"), (90, "61-90"),
                 (91, "90+")]
        for overdue, expected in cases:
            self.assertEqual(
                aging_bucket(as_of - timedelta(days=overdue), as_of), expected)

    def test_aging_report_buckets_and_overdue(self):
        as_of = date(2026, 12, 31)
        items = (AgingItem("INV-1", "Ada", 10000, date(2027, 1, 15)),
                 AgingItem("INV-2", "Ada", 5000, date(2026, 12, 1)),
                 AgingItem("INV-3", "Ben", 7000, date(2026, 9, 1)))
        report = aging_report(items, as_of=as_of)
        buckets = {name: total for name, total, _ in report.buckets}
        self.assertEqual(buckets["current"], 10000)
        self.assertEqual(buckets["1-30"], 5000)
        self.assertEqual(buckets["90+"], 7000)
        self.assertEqual(report.total_cents, 22000)
        self.assertEqual(report.overdue_cents, 12000)
        self.assertIn("INV-3", dict((n, ids) for n, _, ids in report.buckets)["90+"])


class StockAgingTest(unittest.TestCase):
    def test_slow_moving_and_value(self):
        as_of = date(2026, 12, 31)
        items = (StockItem("GPU-1", 2, 50000, date(2026, 6, 1),
                           date(2026, 6, 15)),
                 StockItem("SSD-1", 10, 8000, date(2026, 12, 1),
                           date(2026, 12, 30)),
                 StockItem("RAM-1", 0, 4000, date(2026, 1, 1),
                           date(2026, 1, 2)))
        lines = stock_aging(items, as_of=as_of, slow_moving_days=90)
        by_sku = {line.sku: line for line in lines}
        self.assertTrue(by_sku["GPU-1"].slow_moving)
        self.assertFalse(by_sku["SSD-1"].slow_moving)
        self.assertFalse(by_sku["RAM-1"].slow_moving)  # no stock on hand
        self.assertEqual(slow_moving_value(lines), 100000)
        self.assertEqual(lines[0].sku, "RAM-1")  # idlest first
        with self.assertRaises(ReportingError):
            stock_aging((StockItem("X-1", 1, 100, date(2027, 1, 1),
                                   date(2027, 1, 1)),), as_of=as_of)


class ProfitabilityTest(unittest.TestCase):
    def test_profit_after_freight_and_returns(self):
        result = profitability(invoiced_cents=200000, returns_cents=10000,
                               credits_cents=5000, cogs_cents=110000,
                               freight_cents=8000)
        self.assertEqual(result.revenue_cents, 185000)
        self.assertEqual(result.profit_cents, 67000)
        self.assertEqual(result.margin_bps, round(67000 * 10000 / 185000))
        self.assertFalse(result.provisional)

    def test_no_double_counting_capitalised_freight_or_bundle(self):
        capitalised = profitability(invoiced_cents=100000, cogs_cents=60000,
                                    freight_cents=8000,
                                    freight_capitalised_in_cogs=True)
        self.assertEqual(capitalised.freight_cents, 0)
        self.assertEqual(capitalised.profit_cents, 40000)
        bundle = profitability(invoiced_cents=100000, cogs_cents=60000,
                               bundle_component_cost_cents=15000,
                               bundle_components_in_cogs=True)
        self.assertEqual(bundle.profit_cents, 40000)  # not 25000
        separate = profitability(invoiced_cents=100000, cogs_cents=45000,
                                 bundle_component_cost_cents=15000)
        self.assertEqual(separate.profit_cents, 40000)

    def test_incomplete_costs_provisional_and_zero_revenue(self):
        result = profitability(invoiced_cents=100000, cogs_cents=60000,
                               costs_complete=False)
        self.assertTrue(result.provisional)
        zero = profitability(invoiced_cents=5000, returns_cents=5000,
                             cogs_cents=1000)
        self.assertIsNone(zero.margin_bps)
        self.assertEqual(zero.profit_cents, -1000)


class PerformanceAndDiscrepancyTest(unittest.TestCase):
    def test_performance_grouping_reconciles(self):
        docs = (doc("INV-1", branch="Berlin"), doc("INV-2", amount=100,
                                                   branch="Berlin"),
                doc("INV-3", amount=300, branch="Munich"))
        lines = performance_by(docs, key=lambda d: d.branch)
        self.assertEqual([(l.label, l.amount_cents) for l in lines],
                         [("Berlin", 12000), ("Munich", 300)])

    def test_cashier_discrepancies_worst_first(self):
        shifts = ({"cashier": "ada", "expected_cents": 10000,
                   "counted_cents": 9900},
                  {"cashier": "ben", "expected_cents": 10000,
                   "counted_cents": 10000},
                  {"cashier": "cy", "expected_cents": 10000,
                   "counted_cents": 10500})
        self.assertEqual(cashier_discrepancies(shifts),
                         (("cy", 500), ("ada", -100)))


class RoleScopeTest(unittest.TestCase):
    def test_financial_data_role_gated(self):
        profit = definition(metric="profitability")
        for role in ("owner", "finance", "auditor"):
            self.assertTrue(require_report_access(Viewer("u", role), profit))
        for role in ("warehouse", "sales", "purchasing", "technician_manager"):
            with self.assertRaises(ReportingError):
                require_report_access(Viewer("u", role), profit)
        # Warehouse still gets its operational report.
        self.assertTrue(require_report_access(
            Viewer("u", "warehouse"), definition(metric="stock_aging")))

    def test_branch_manager_confined_to_own_branch(self):
        manager = Viewer("u", "branch_manager", branch="Berlin")
        self.assertTrue(require_report_access(
            manager, definition(branch="Berlin")))
        with self.assertRaises(ReportingError):  # other branch
            require_report_access(manager, definition(branch="Munich"))
        with self.assertRaises(ReportingError):  # all branches
            require_report_access(manager, definition())
        with self.assertRaises(ReportingError):  # no branch on manager
            Viewer("u", "branch_manager")

    def test_export_formats_by_permission(self):
        owner = Viewer("u", "owner")
        for fmt in ("csv", "excel", "pdf"):
            self.assertTrue(require_export_access(owner, definition(), fmt))
        warehouse = Viewer("u", "warehouse")
        stock = definition(metric="stock_aging")
        self.assertTrue(require_export_access(warehouse, stock, "csv"))
        with self.assertRaises(ReportingError):
            require_export_access(warehouse, stock, "pdf")
        with self.assertRaises(ReportingError):
            require_export_access(owner, definition(), "xlsx")


if __name__ == "__main__":
    unittest.main()
