import csv
import io
import unittest
from datetime import date
from types import SimpleNamespace

from smartstock.billing_rules import BillingReview, resolve_billing
from smartstock.datev_format import DatevFormatError, postings, render


class BillingRulesTests(unittest.TestCase):
    def test_domestic_consumer_and_cross_border_oss_use_distinct_approved_templates(self):
        consumer = {"country": "de", "buyer_type": "b2c", "name": "Customer"}
        profile = {"DE:b2c": {"template": "Domestic"}, "FR:b2c": {"template": "OSS France", "oss": True}}
        self.assertEqual(resolve_billing(consumer, profile)["template"], "Domestic")
        self.assertTrue(resolve_billing({**consumer, "country": "FR"}, profile)["oss"])
        with self.assertRaises(BillingReview):
            resolve_billing({**consumer, "country": "IT"}, profile)

    def test_cross_border_business_needs_vat_verification_evidence(self):
        profile = {"FR:b2b": {"template": "EU business"}}
        customer = {"country": "FR", "buyer_type": "b2b", "name": "Test GmbH", "vat_id": "fr 123456789"}
        with self.assertRaises(BillingReview):
            resolve_billing(customer, profile)
        resolved = resolve_billing({**customer, "verification_reference": "TEST-1"}, profile)
        self.assertEqual((resolved["vat_id"], resolved["template"]), ("FR123456789", "EU business"))


class DatevFormatTests(unittest.TestCase):
    def setUp(self):
        self.fields = ["Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz", "Kurs",
                       "Basisumsatz", "WKZ Basisumsatz", "Konto", "Gegenkonto (ohne BU-Schlüssel)",
                       "BU-Schlüssel", "Belegdatum", "Belegfeld 1"]
        self.header = ["EXTF", "700", "21", "Buchungsstapel", "13", "{timestamp}", "", "SS", "",
                       "", "1001", "456", "20260101", "4", "{period_start}", "{period_end}",
                       "Testbuchungen", "", "1", "", "0", "EUR"]
        self.posting_date = date(2026, 12, 9)
        self.accounts = {"debtors": "10000", "revenue": "8000", "tax": "1776"}

    @staticmethod
    def entry(account, debit, credit):
        return SimpleNamespace(account=account, account_currency="EUR", debit=debit, credit=credit)

    def test_gross_receivable_is_balanced_by_explicit_revenue_and_tax_rows(self):
        rows = postings([self.entry("debtors", 119, 0), self.entry("revenue", 0, 100), self.entry("tax", 0, 19)],
                        self.accounts, "debtors", "INV-001", self.posting_date)
        encoded = render(self.header, self.fields, rows, self.posting_date, self.posting_date, "20261209101000000")
        raw = encoded.decode("cp1252")
        self.assertTrue(raw.startswith('"EXTF";700;21;"Buchungsstapel";13;20261209101000000;'))
        lines = list(csv.reader(io.StringIO(raw), delimiter=";"))
        self.assertEqual(lines[0][14:16], ["20261209", "20261209"])
        self.assertEqual([row[:2] for row in lines[2:]], [["100,00", "H"], ["19,00", "H"]])
        self.assertEqual([row[6:11] for row in lines[2:]], [["8000", "10000", "", "0912", "INV-001"], ["1776", "10000", "", "0912", "INV-001"]])

    def test_credit_reverses_posting_and_missing_account_fails(self):
        entries = [self.entry("debtors", 0, 119), self.entry("revenue", 100, 0), self.entry("tax", 19, 0)]
        self.assertEqual([row["Soll/Haben-Kennzeichen"] for row in postings(entries, self.accounts, "debtors", "CR-1", self.posting_date)], ["S", "S"])
        with self.assertRaisesRegex(DatevFormatError, "Missing DATEV account mapping"):
            postings(entries, {"debtors": "10000"}, "debtors", "CR-1", self.posting_date)
        with self.assertRaisesRegex(DatevFormatError, "balanced receivable"):
            postings(entries[:-1], self.accounts, "debtors", "CR-1", self.posting_date)


class PayablesCutoffRehearsalTests(unittest.TestCase):
    def setUp(self):
        from contextlib import ExitStack, nullcontext
        from importlib import import_module
        import sys
        from unittest.mock import Mock, patch

        import conftest  # noqa: F401
        import frappe

        with patch.dict(sys.modules, {
            "smartstock.inventory_trace": SimpleNamespace(delivery_identities=None),
            "smartstock.repairs": SimpleNamespace(financial_rows=None),
        }):
            self.report = import_module("smartstock.operations_report")
        self.company = "b0000000-0000-4000-8000-000000000001"
        self.supplier = "b0000000-0000-4000-8000-000000000008"
        self.other_company = "b0000000-0000-4000-8000-000000000009"
        self.access = SimpleNamespace(company_id=self.company, erpnext_company="Fixture ERPNext A", capabilities={"manage_invoices"})
        self.local = SimpleNamespace(site="fixture-payable-a.smartstock.localhost")
        self.vendor = "Synthetic supplier"
        self.config = {
            self.report.PAYABLES_CUTOFF_REHEARSAL_PROFILE: {self.company: True},
            "smartstock_supplier_payables": {
                self.company: {"suppliers": {self.supplier: self.vendor}},
                self.other_company: {"suppliers": {self.supplier: "Other fixture supplier"}},
            },
        }
        self.execute = Mock()
        self.db = SimpleNamespace(exists=Mock(return_value=True), get_value=Mock(return_value=date(2026, 12, 12)))
        self.today = "2026-12-13"
        self.cutoff = "2026-12-12"
        self.invoice = {"voucher_type": "Purchase Invoice", "voucher_no": "SYNTH-PINV", "party": self.vendor,
                        "account_currency": "EUR", "invoiced": "90", "paid": "30", "credit_note": "0", "outstanding": "60"}
        self.advance = {"voucher_type": "Payment Entry", "voucher_no": "SYNTH-ADV", "party": self.vendor,
                        "account_currency": "EUR", "invoiced": "0", "paid": "15", "credit_note": "0", "outstanding": "-15"}
        self.execute.return_value = ([], [self.invoice, self.advance], None)
        stack = self.enterContext(ExitStack())
        native = "erpnext.accounts.report.accounts_payable.accounts_payable"
        stack.enter_context(patch.dict(sys.modules, {native: SimpleNamespace(execute=self.execute)}))
        stack.enter_context(patch.object(frappe, "local", self.local, create=True))
        stack.enter_context(patch.object(frappe, "conf", self.config, create=True))
        stack.enter_context(patch.object(frappe, "db", self.db, create=True))
        stack.enter_context(patch.object(frappe, "utils", SimpleNamespace(getdate=lambda: date.fromisoformat(self.today)), create=True))
        stack.enter_context(patch.object(self.report, "require_company_access", return_value=self.access))
        stack.enter_context(patch.object(self.report, "_as_erpnext", side_effect=nullcontext))

    def read(self):
        return self.report._supplier_payables_cutoff_preview(self.company, self.supplier, self.cutoff)

    def assert_code(self, expected):
        from smartstock.access import AccessError

        with self.assertRaises(AccessError) as failure:
            self.read()
        self.assertEqual(failure.exception.code, expected)

    def test_gate_does_not_touch_records_when_role_or_fixture_is_unavailable(self):
        self.access.capabilities = {"view_catalog"}
        self.assert_code("permission_denied")
        self.access.capabilities = {"manage_invoices"}
        self.local.site = "restore-payable.smartstock.localhost"
        self.assert_code("payables_cutoff_unavailable")
        self.local.site = "fixture-payable-a.smartstock.localhost"
        self.config[self.report.PAYABLES_CUTOFF_REHEARSAL_PROFILE] = {self.other_company: True}
        self.assert_code("payables_cutoff_unavailable")
        self.db.exists.assert_not_called()
        self.db.get_value.assert_not_called()
        self.execute.assert_not_called()

    def test_current_supplier_advances_are_separate_and_every_native_document_is_scoped(self):
        result = self.read()
        self.assertEqual(result["company_id"], self.company)
        self.assertEqual(result["supplier_id"], self.supplier)
        self.assertEqual(result["as_of"], self.cutoff)
        self.assertEqual([row["outstanding"] for row in result["invoices"]], ["60"])
        self.assertEqual(result["unallocated_advances"], [{"voucher": "SYNTH-ADV", "currency": "EUR", "unused": "15"}])
        query = self.execute.call_args.args[0]
        self.assertEqual(query, {"company": "Fixture ERPNext A", "party_type": "Supplier", "party": [self.vendor],
                                 "report_date": self.cutoff, "ageing_based_on": "Due Date", "age_as_on": "Report Date",
                                 "show_future_payments": 0, "in_party_currency": 1})
        payable = self.db.get_value.call_args.args[1]
        payment = self.db.exists.call_args.args[1]
        self.assertEqual(payable["company"], "Fixture ERPNext A")
        self.assertEqual(payable["supplier"], self.vendor)
        self.assertEqual(payable["posting_date"], ["<=", self.cutoff])
        self.assertEqual(payment["party"], self.vendor)
        self.assertEqual(payment["company"], "Fixture ERPNext A")
        self.assertEqual(payment["payment_type"], "Pay")

    def test_signed_zero_is_canonical_without_muting_negative_allocations(self):
        self.execute.return_value = ([], [{**self.invoice, "invoiced": "60.00",
                                           "paid": "-0.00", "credit_note": "-0.000"},
                                          {**self.advance, "invoiced": "-0.00", "credit_note": "-0.0"}], None)
        result = self.read()
        self.assertEqual(result["invoices"][0]["allocated_payments"], "0.00")
        self.assertEqual(result["invoices"][0]["allocated_credits"], "0.000")
        self.assertEqual(result["unallocated_advances"][0]["unused"], "15")

        self.execute.return_value = ([], [{**self.invoice, "paid": "-0.01"}], None)
        self.assert_code("payables_cutoff_unverified")

    def test_supplier_options_exclude_unmapped_rows_and_return_no_contact_data(self):
        from unittest.mock import Mock, patch

        import frappe

        self.config["smartstock_supplier_payables"][self.company]["suppliers"]["alias-a"] = "Ambiguous"
        self.config["smartstock_supplier_payables"][self.company]["suppliers"]["alias-b"] = "Ambiguous"
        allowed = SimpleNamespace(name=self.supplier, supplier_name="Synthetic Supplier", email="never-export")
        get_all = Mock(side_effect=[[self.vendor], [allowed]])
        with patch.object(frappe, "get_all", get_all, create=True):
            result = self.report._supplier_payables_rehearsal_options(self.company, " Synthetic ")
        get_all.assert_any_call("Supplier", {"name": ["in", [self.vendor]]}, pluck="name")
        self.assertEqual(get_all.call_args.kwargs["filters"], {
            "company": self.company, "name": ["in", [self.supplier]], "supplier_name": ["like", "%Synthetic%"],
        })
        self.assertEqual(result, {"company_id": self.company, "business_date": self.today, "search": "Synthetic",
                                  "has_more": False, "suppliers": [{"supplier_id": self.supplier, "display_name": "Synthetic Supplier"}]})
        self.execute.assert_not_called()

    def test_unused_supplier_credit_is_separate_and_internal_only(self):
        credit = {"voucher_type": "Purchase Invoice", "voucher_no": "SYNTH-DEBIT", "party": self.vendor,
                  "account_currency": "EUR", "invoiced": "0", "paid": "0", "credit_note": "20", "outstanding": "-20"}
        baseline = self.read()
        self.execute.return_value = ([], [self.invoice, self.advance, credit], None)
        self.db.get_value.side_effect = lambda _kind, _filters, fields, **_args: (
            {"return_against": "SYNTH-PINV", "grand_total": "-20"} if isinstance(fields, list)
            else date(2026, 12, 12))
        result = self.report._supplier_payables_cutoff_preview(
            self.company, self.supplier, self.cutoff, include_unused_credit_notes=True)
        self.assertEqual(result.pop("unallocated_credit_notes"), [
            {"voucher": "SYNTH-DEBIT", "invoice": "SYNTH-PINV", "currency": "EUR", "unused": "20"},
        ])
        self.assertEqual(result, baseline)
        _, filters, _ = self.db.get_value.call_args.args
        self.assertEqual(filters, {"name": "SYNTH-DEBIT", "company": "Fixture ERPNext A", "docstatus": 1,
                                   "posting_date": ["<=", self.cutoff], "supplier": self.vendor,
                                   "currency": "EUR", "is_return": 1, "update_stock": 0,
                                   "update_outstanding_for_self": 1})
        self.db.exists.assert_any_call("Purchase Invoice", {
            "name": "SYNTH-PINV", "company": "Fixture ERPNext A", "docstatus": 1,
            "posting_date": ["<=", self.cutoff], "supplier": self.vendor, "currency": "EUR", "is_return": 0,
        })
        self.assert_code("payables_cutoff_unverified")

    def test_unknown_original_partial_credit_and_mismatched_total_fail_closed(self):
        from smartstock.access import AccessError

        sample = {"voucher_type": "Purchase Invoice", "voucher_no": "SYNTH-DEBIT", "party": self.vendor,
                  "account_currency": "EUR", "invoiced": "0", "paid": "0", "credit_note": "20", "outstanding": "-20"}

        for change, note in (
            ({}, None), ({}, {"return_against": "", "grand_total": "-20"}),
            ({}, {"return_against": "SYNTH-DEBIT", "grand_total": "-20"}),
            ({}, {"return_against": "OTHER-COMPANY-PINV", "grand_total": "-20"}),
            ({}, {"return_against": "SYNTH-PINV", "grand_total": "-19"}),
            ({"outstanding": "-10"}, {"return_against": "SYNTH-PINV", "grand_total": "-20"}),
            ({"account_currency": "USD"}, {"return_against": "SYNTH-PINV", "grand_total": "-20"}),
        ):
            with self.subTest(change=change, note=note):
                self.execute.return_value = ([], [self.invoice, {**sample, **change}], None)
                self.db.get_value.side_effect = lambda _kind, _scope, fields, **_args: (
                    note if isinstance(fields, list) else date(2026, 12, 12))
                self.db.exists.side_effect = lambda kind, scope: (
                    kind != "Purchase Invoice"
                    or (scope.get("name") != "OTHER-COMPANY-PINV" and scope.get("currency") != "USD"))
                with self.assertRaises(AccessError) as failure:
                    self.report._supplier_payables_cutoff_preview(
                        self.company, self.supplier, self.cutoff, include_unused_credit_notes=True)
                self.assertEqual(failure.exception.code, "payables_cutoff_unverified")

    def test_only_explicit_supplier_credit_view_opts_in(self):
        from unittest.mock import patch

        from smartstock.access import AccessError

        with patch.object(self.report, "_supplier_payables_cutoff_preview") as project:
            self.report.supplier_payables_rehearsal_snapshot(self.company, self.supplier, self.cutoff)
            project.assert_called_once_with(self.company, self.supplier, self.cutoff, include_unused_credit_notes=False)
            self.report.supplier_payables_rehearsal_snapshot(self.company, self.supplier, self.cutoff, credit_view="1")
            project.assert_called_with(self.company, self.supplier, self.cutoff, include_unused_credit_notes=True)
            for invalid in ("", "2", "true", True, None):
                with self.subTest(invalid=invalid), self.assertRaises(AccessError):
                    self.report.supplier_payables_rehearsal_snapshot(self.company, self.supplier, self.cutoff, invalid)
            self.assertEqual(project.call_count, 2)

    def test_invalid_supplier_mapping_never_opens_the_native_report(self):
        for invalid in (["not a profile"], {self.company: {"suppliers": [self.vendor]}}):
            with self.subTest(invalid=invalid):
                self.config["smartstock_supplier_payables"] = invalid
                self.assert_code("supplier_not_found")
        self.execute.assert_not_called()
        self.db.get_value.assert_not_called()

    def test_untrusted_native_row_rejects_the_whole_snapshot(self):
        for field, invalid in (("party", "Different supplier"), ("account_currency", "not-currency"),
                               ("voucher_type", "Journal Entry"), ("outstanding", "NaN")):
            with self.subTest(field=field):
                self.execute.return_value = ([], [self.invoice, {**self.advance, field: invalid}], None)
                self.assert_code("payables_cutoff_unverified")
        self.execute.return_value = ([], [self.invoice, self.invoice], None)
        self.assert_code("payables_cutoff_unverified")


class OrderProfitabilityRulesTests(unittest.TestCase):
    def _project(self, **changes):
        from smartstock.profitability import order_profitability

        facts = {"currency": "EUR", "billed_goods": "300.00", "billed_freight": "20.00", "issued_credits": "100.00",
                 "shipped_cogs": "180.00", "returned_cogs": "60.00", "outbound_carrier": "14.00",
                 "return_carrier": "2.00", "carrier_credits": "0.00"}
        return order_profitability(**{**facts, **changes})

    def test_split_shipment_example_keeps_tax_and_customer_refund_out_of_margin(self):
        from decimal import Decimal

        result = self._project()
        self.assertEqual(result, {
            "currency": "EUR", "net_revenue": Decimal("220.00"), "net_cogs": Decimal("120.00"),
            "net_carrier_cost": Decimal("16.00"), "gross_profit": Decimal("100.00"), "gross_profit_pct": Decimal("45.45"),
            "contribution_after_freight": Decimal("84.00"), "contribution_pct": Decimal("38.18"),
            "provisional": False, "missing_cost_evidence": (),
        })

    def test_price_only_credit_does_not_reverse_cost_and_carrier_credit_reduces_freight(self):
        from decimal import Decimal

        result = self._project(returned_cogs="0", return_carrier="0", carrier_credits="3")
        self.assertEqual((result["net_cogs"], result["gross_profit"], result["net_carrier_cost"],
                          result["contribution_after_freight"]), tuple(map(Decimal, ("180", "40", "11", "29"))))

    def test_missing_evidence_is_distinct_from_confirmed_zero(self):
        from decimal import Decimal

        unknown_freight = self._project(return_carrier=None)
        self.assertEqual(unknown_freight["gross_profit"], Decimal("100"))
        self.assertIsNone(unknown_freight["contribution_after_freight"])
        self.assertEqual(unknown_freight["missing_cost_evidence"], ("return_carrier",))
        self.assertTrue(unknown_freight["provisional"])
        unknown_cogs = self._project(returned_cogs=None)
        self.assertIsNone(unknown_cogs["gross_profit_pct"])
        self.assertIsNone(unknown_cogs["contribution_pct"])
        self.assertFalse(self._project(return_carrier="0")["provisional"])

    def test_zero_or_negative_revenue_has_no_percentages_but_retains_signed_amounts(self):
        from decimal import Decimal

        for credit, profit in (("320", "-120"), ("330", "-130")):
            with self.subTest(credit=credit):
                result = self._project(issued_credits=credit)
                self.assertEqual(result["gross_profit"], Decimal(profit))
                self.assertIsNone(result["gross_profit_pct"])
                self.assertIsNone(result["contribution_pct"])

    def test_refuses_mixed_currency_text_negative_or_unverified_revenue(self):
        for change in ({"currency": "EUR+USD"}, {"billed_freight": 20.0}, {"issued_credits": "-1"},
                       {"billed_goods": None}, {"carrier_credits": "1e3"}, {"billed_goods": "NaN"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self._project(**change)


class DeliveryCostReconciliationTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import DeliveryCostEvidence

        self.ship_one = DeliveryCostEvidence("company", "order", "EUR", "SHIP-A", None, "-120.00", "120.00")
        self.ship_two = DeliveryCostEvidence("company", "order", "EUR", "SHIP-B", None, "-60.00", "60.00")
        self.returned = DeliveryCostEvidence("company", "order", "EUR", "RETURN-A", "SHIP-A", "60.00", "-60.00")

    def _match(self, evidence, shipments=("SHIP-A", "SHIP-B"), returns=None):
        from smartstock.profitability import match_delivery_costs

        return match_delivery_costs("company", "order", "EUR", shipments=shipments,
                                    original_by_return={"RETURN-A": "SHIP-A"} if returns is None else returns,
                                    evidence=evidence)

    def test_reconciles_exact_costs_independent_of_row_order(self):
        self.assertEqual(self._match([self.returned, self.ship_two, self.ship_one]),
                         {"shipped_cogs": "180.00", "returned_cogs": "60.00", "missing_vouchers": ()})
        verified_no_returns = self._match([self.ship_one, self.ship_two], returns={})
        self.assertEqual(verified_no_returns["returned_cogs"], "0")

    def test_missing_expected_return_does_not_expose_partial_shipment_cost(self):
        self.assertEqual(self._match([self.ship_one, self.ship_two]),
                         {"shipped_cogs": None, "returned_cogs": None, "missing_vouchers": ("RETURN-A",)})

    def test_out_of_scope_duplicate_or_wrong_direction_is_refused(self):
        from dataclasses import replace

        for changed in (replace(self.ship_two, company="other"), replace(self.ship_two, order="other"),
                        replace(self.ship_two, currency="USD"), replace(self.ship_two, voucher="UNRELATED"),
                        replace(self.ship_two, voucher="SHIP-A"), replace(self.returned, return_against="SHIP-B"),
                        replace(self.returned, cogs_debit_less_credit="-59.99"),
                        replace(self.returned, stock_value_difference="-60.00", cogs_debit_less_credit="60.00")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self._match([self.ship_one, changed])

    def test_refuses_invalid_expected_scope(self):
        for shipments, returns in ((("SHIP-A", "SHIP-A"), {}), (("SHIP-A",), {"SHIP-A": "SHIP-A"}),
                                   (("SHIP-A",), {"RETURN-A": "UNRELATED"}), ((), {})):
            with self.subTest(shipments=shipments, returns=returns), self.assertRaises(ValueError):
                self._match([], shipments, returns)

class SingleDispatchStockValueTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import PostedDispatchStockRow, StockDispatchLine

        # The same SKU can leave two different shelves on different details.
        self.first = StockDispatchLine("LINE-1", "RAM", "A-01", "2")
        self.second = StockDispatchLine("LINE-2", "RAM", "A-02", "1")
        self.move1 = PostedDispatchStockRow("Company A", "SYNTH-DN", "LINE-1", "RAM", "A-01", "-2", "-120.00")
        self.move2 = PostedDispatchStockRow("Company A", "SYNTH-DN", "LINE-2", "RAM", "A-02", "-1", "-60.01")

    def match(self, rows, *, lines=None):
        from smartstock.profitability import match_dispatch_stock_value

        return match_dispatch_stock_value("Company A", "SYNTH-DN",
                                          lines=(self.first, self.second) if lines is None else lines, rows=rows)

    def test_exact_ordered_or_unordered_rows_keep_values_and_quantities_per_detail(self):
        self.assertEqual(self.match([self.move2, self.move1]),
                         {"stock_value_difference": "-180.01", "missing_details": ()})

    def test_missing_rows_leave_the_entire_value_unknown_not_zero_or_partial(self):
        self.assertEqual(self.match([self.move1]), {"stock_value_difference": None, "missing_details": ("LINE-2",)})
        self.assertEqual(self.match([]), {"stock_value_difference": None, "missing_details": ("LINE-1", "LINE-2")})

    def test_only_a_posted_exact_zero_cost_movement_can_contribute_zero(self):
        from dataclasses import replace

        self.assertEqual(self.match([replace(self.move1, value_change="-0.00")], lines=[self.first]),
                         {"stock_value_difference": "0.00", "missing_details": ()})

    def test_mixed_contents_including_repeated_sku_on_wrong_shelf_are_rejected(self):
        from dataclasses import replace

        for change in (
            {"company": "Company B"}, {"voucher": "OTHER-DN"}, {"detail": "OTHER-LINE"}, {"warehouse": "A-01"},
            {"item": "OTHER-ITEM"}, {"quantity_change": "-2"}, {"quantity_change": "1"},
            {"quantity_change": "-0.5"}, {"value_change": "60.01"}, {"value_change": "NaN"},
            {"value_change": None},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.match([self.move1, replace(self.move2, **change)])

    def test_duplicate_rows_or_expected_details_and_unsupported_units_are_rejected(self):
        from dataclasses import replace

        for lines, rows in (
            ([self.first, self.second], [self.move1, self.move1, self.move2]),
            ([self.first, self.first], [self.move1]), ([replace(self.first, quantity="0")], []),
            ([replace(self.first, quantity="1.5")], []), ([replace(self.first, quantity="NaN")], []),
            ([replace(self.first, detail="")], []), ([], []), ([self.first] * 101, []),
            ([self.first, self.second], [self.move1] * 101),
        ):
            with self.subTest(lines=len(lines), rows=len(rows)), self.assertRaises(ValueError):
                self.match(rows, lines=lines)

class SingleDispatchCOGSProjectionTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import PostedDispatchGLRow

        self.cogs1 = PostedDispatchGLRow("GL-1", "Company A", "SYNTH-DN", "COGS-A", "EUR", "120.00", "0.00")
        self.cogs2 = PostedDispatchGLRow("GL-2", "Company A", "SYNTH-DN", "COGS-A", "EUR", "60.01", "0")
        self.offset = PostedDispatchGLRow("GL-3", "Company A", "SYNTH-DN", "STOCK-A", "EUR", "0.00", "180.01")
        self.entries = [self.cogs1, self.cogs2, self.offset]

    def match(self, entries=None, **changes):
        from smartstock.profitability import match_stocked_dispatch_cogs

        sources = {"stock_value_difference": "-180.01", "expense_accounts": ["COGS-A"],
                   "inventory_accounts": ["STOCK-A"], "entries": self.entries if entries is None else entries}
        return match_stocked_dispatch_cogs("Company A", "ORDER-A", "EUR", "SYNTH-DN", **{**sources, **changes})

    def test_independent_balanced_gl_and_stock_produce_one_exact_cost(self):
        self.assertEqual(self.match([self.offset, self.cogs2, self.cogs1]),
                         {"shipped_cogs": "180.01", "returned_cogs": "0", "missing_vouchers": ()})

    def test_missing_stock_or_eligible_gl_does_not_report_zero_or_a_partial_expense(self):
        unknown = {"shipped_cogs": None, "returned_cogs": None, "missing_vouchers": ("SYNTH-DN",)}
        self.assertEqual(self.match(stock_value_difference=None), unknown)
        self.assertEqual(self.match(stock_value_difference="0", entries=[]), unknown)
        self.assertEqual(self.match(entries=[self.cogs1, self.cogs2]), unknown)
        self.assertEqual(self.match(expense_accounts=["COGS-A", "COGS-B"]), unknown)

    def test_balanced_postings_that_do_not_match_stock_or_unbalanced_entries_are_rejected(self):
        from dataclasses import replace

        with self.assertRaises(ValueError):
            self.match(stock_value_difference="-180")
        with self.assertRaises(ValueError):
            self.match(entries=[self.cogs1, self.cogs2, replace(self.offset, credit="180")])
        with self.assertRaises(ValueError):
            self.match(stock_value_difference="180.01")

    def test_wrong_scope_account_direction_malformed_amount_or_duplicate_does_not_count(self):
        from dataclasses import replace

        for change in ({"company": "Company B"}, {"voucher": "OTHER-DN"}, {"currency": "USD"},
                       {"identity": self.cogs2.identity}, {"account": "SHIPPING"},
                       {"debit": "0", "credit": "120"}, {"debit": "NaN"}, {"credit": "0.01"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.match(entries=[replace(self.cogs1, **change), self.cogs2, self.offset])

    def test_expected_expense_and_stock_accounts_must_not_overlap(self):
        for settings in ({"expense_accounts": ["COGS-A", "COGS-A"]}, {"inventory_accounts": []},
                         {"inventory_accounts": ["COGS-A"]}, {"inventory_accounts": [""]}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.match(**settings)

class SplitDispatchSourceScopeTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import (ExpectedSalesOrderStockLine, PostedSplitDispatchLine,
                                              RegisteredSplitDispatch, StockDispatchLine)

        self.ordered = [ExpectedSalesOrderStockLine("SO1", "RAM", "2"), ExpectedSalesOrderStockLine("SO2", "RAM", "1")]
        self.reg = [RegisteredSplitDispatch("COMPANY", "ORDER", "SHIP1", "DN-1", (("RAM", "2"),)),
                    RegisteredSplitDispatch("COMPANY", "ORDER", "SHIP2", "DN-2", (("RAM", "1"),))]
        self.posted = [
            PostedSplitDispatchLine("ERP COMPANY", "SALES-ORDER", "SO1", "DN-1", StockDispatchLine("DN-A", "RAM", "S1", "1")),
            PostedSplitDispatchLine("ERP COMPANY", "SALES-ORDER", "SO2", "DN-1", StockDispatchLine("DN-B", "RAM", "S2", "1")),
            PostedSplitDispatchLine("ERP COMPANY", "SALES-ORDER", "SO1", "DN-2", StockDispatchLine("DN-C", "RAM", "S3", "1")),
        ]

    def match(self, **changes):
        from smartstock.profitability import match_split_dispatch_scope

        inputs = {"ordered": self.ordered, "shipments": self.reg, "posted": self.posted, **changes}
        return match_split_dispatch_scope("COMPANY", "ERP COMPANY", "ORDER", "SALES-ORDER", **inputs)

    def test_two_shipments_of_same_sku_preserve_exact_source_rows_and_shelves(self):
        result = self.match(posted=self.posted[::-1], shipments=self.reg[::-1])
        self.assertEqual(list(result), ["DN-1", "DN-2"])
        self.assertEqual([(line.detail, line.warehouse) for line in result["DN-1"]], [("DN-A", "S1"), ("DN-B", "S2")])
        self.assertEqual(result["DN-2"], (self.posted[2].stock_line,))

    def test_missing_delivery_or_short_native_delivery_is_refused(self):
        from dataclasses import replace

        for p in (self.posted[:-1], self.posted[1:], [
            self.posted[0], self.posted[1], replace(self.posted[2], stock_line=replace(self.posted[2].stock_line, quantity="0.5")),
        ]):
            with self.subTest(p=p), self.assertRaises(ValueError):
                self.match(posted=p)

    def test_total_sku_is_not_enough_if_native_sales_order_line_quantities_do_not_match(self):
        from dataclasses import replace

        changed = [self.posted[0], replace(self.posted[1], sales_detail="SO1"), self.posted[2]]
        with self.assertRaises(ValueError):
            self.match(posted=changed)
        with self.assertRaises(ValueError):
            self.match(shipments=[replace(self.reg[0], item_quantities=(("RAM", "1"),)),
                                  replace(self.reg[1], item_quantities=(("RAM", "2"),))])

    def test_cross_scope_or_unregistered_duplicate_details_are_refused(self):
        from dataclasses import replace

        for edits in ({"company": "OTHER"}, {"sales_order": "OTHER"}, {"sales_detail": "OTHER"},
                      {"voucher": "OTHER"}, {"stock_line": self.posted[0].stock_line}):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.match(posted=[*self.posted[:2], replace(self.posted[2], **edits)])
        for edits in ({"company": "OTHER"}, {"order": "OTHER"}, {"shipment": "SHIP1"}, {"voucher": "DN-1"},
                      {"item_quantities": (("RAM", "1"), ("RAM", "1"))}):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.match(shipments=[self.reg[0], replace(self.reg[1], **edits)])

class RestockedReturnSourceScopeTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import (PostedRestockDetail, PostedReturnDetail, RegisteredRestockedReturn,
                                              StockDispatchLine)

        self.shipments = {"DN-A": (StockDispatchLine("A-LINE", "RAM", "OUT", "2"),),
                          "DN-B": (StockDispatchLine("B-LINE", "RAM", "OUT", "1"),)}
        self.registered = RegisteredRestockedReturn("TENANT", "ORD", "REG-1", "DN-A", "RET-X", "RESTOCK-X",
                                                   "QUARANTINE", "SALE-1", (("RAM", "1"),))
        self.returned = PostedReturnDetail("ERP CO", "RET-X", "DN-A", "RET-LINE", "A-LINE", "RAM", "QUARANTINE", "-1")
        self.stock = PostedRestockDetail("ERP CO", "RESTOCK-X", "STOCK-LINE", "RAM", "QUARANTINE", "SALE-1", "1")

    def match(self, **change):
        from smartstock.profitability import match_restocked_return_scope

        values = {"dispatches": self.shipments, "returns": [self.registered],
                  "posted_returns": [self.returned], "restock_rows": [self.stock]}
        return match_restocked_return_scope("TENANT", "ERP CO", "ORD", **{**values, **change})

    def test_accepts_exact_linked_physical_return_and_restock_no_monetary_inference(self):
        self.assertEqual(self.match(), {"RET-X": "DN-A"})

    def test_same_sku_on_a_different_split_shipment_does_not_establish_provenance(self):
        from dataclasses import replace

        for changed in ({"original_detail": "B-LINE"}, {"return_against": "DN-B"}, {"native_company": "OTHER"},
                        {"quantity": "1"}, {"quantity": "-2"}, {"item": "OTHER"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.match(posted_returns=[replace(self.returned, **changed)])

    def test_movement_to_wrong_shelf_or_handling_type_is_not_proof_of_restock(self):
        from dataclasses import replace

        for changed in ({"destination": "SCRAP"}, {"source": "OTHER"}, {"native_company": "TENANT"},
                        {"quantity": "2"}, {"entry": "OTHER-ENTRY"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.match(restock_rows=[replace(self.stock, **changed)])
        with self.assertRaises(ValueError):
            self.match(restock_rows=[])
        with self.assertRaises(ValueError):
            self.match(restock_rows=[self.stock, self.stock])

    def test_multiple_linked_returns_cannot_exceed_original_quantity_or_reuse_stock_entry(self):
        from dataclasses import replace

        second = replace(self.registered, return_id="REG-2", return_voucher="RET-Y", restock_entry="RESTOCK-Y")
        third = replace(self.registered, return_id="REG-3", return_voucher="RET-Z", restock_entry="RESTOCK-Z")
        second_line = replace(self.returned, voucher="RET-Y", detail="RET-LINE-Y")
        third_line = replace(self.returned, voucher="RET-Z", detail="RET-LINE-Z")
        second_move = replace(self.stock, entry="RESTOCK-Y", detail="STOCK-LINE-Y")
        third_move = replace(self.stock, entry="RESTOCK-Z", detail="STOCK-LINE-Z")
        self.assertEqual(self.match(returns=[second, self.registered], posted_returns=[second_line, self.returned],
                                    restock_rows=[second_move, self.stock]),
                         {"RET-X": "DN-A", "RET-Y": "DN-A"})
        with self.assertRaises(ValueError):
            self.match(returns=[self.registered, second, third], posted_returns=[self.returned, second_line, third_line],
                       restock_rows=[self.stock, second_move, third_move])
        with self.assertRaises(ValueError):
            self.match(returns=[self.registered, replace(second, restock_entry="RESTOCK-X")])

class RestockedReturnCOGSProjectionTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import PostedDispatchGLRow

        self.expense = PostedDispatchGLRow("GL-A", "ERP", "RET", "COST", "EUR", "0.00", "60.00")
        self.inventory = PostedDispatchGLRow("GL-B", "ERP", "RET", "STOCK", "EUR", "60.00", "0.00")

    def match(self, **changes):
        from smartstock.profitability import match_restocked_return_cogs

        defaults = {"stock_value_difference":"60.00", "expense_accounts":["COST"],
                    "inventory_accounts":["STOCK"], "entries":[self.expense, self.inventory]}
        return match_restocked_return_cogs("ERP", "ORDER", "EUR", "DN", "RET", **{**defaults, **changes})

    def test_exact_inbound_stock_equals_posted_inventory_debit_and_cost_credit(self):
        self.assertEqual(self.match(), {"returned_cogs":"60.00", "missing_vouchers":()})

    def test_zero_or_a_partial_ledger_is_not_evidence_of_a_known_amount(self):
        missing = {"returned_cogs":None, "missing_vouchers":("RET",)}
        self.assertEqual(self.match(stock_value_difference=None), missing)
        self.assertEqual(self.match(stock_value_difference="0", entries=[]), missing)
        self.assertEqual(self.match(entries=[self.inventory]), missing)

    def test_does_not_count_restock_transfer_financial_credit_or_other_company_rows(self):
        from dataclasses import replace

        for change in ({"voucher":"RESTOCK"}, {"voucher":"CREDIT-NOTE"}, {"company":"OTHER"}, {"currency":"USD"},
                       {"identity":self.inventory.identity}, {"account":"CARRIER"}, {"debit":"60", "credit":"0"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.match(entries=[replace(self.expense, **change), self.inventory])

    def test_differences_or_wrong_movement_direction_fail_closed(self):
        from dataclasses import replace

        for wrong in ("59.99", "60.01", "-60"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.match(stock_value_difference=wrong)
        with self.assertRaises(ValueError):
            self.match(entries=[self.expense, replace(self.inventory, debit="59")])
        with self.assertRaises(ValueError):
            self.match(inventory_accounts=["COST"])

class OrderRevenueProjectionTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import PostedOrderRevenueEvidence

        self.a = PostedOrderRevenueEvidence("ERP", "ORD", "EUR", "INV-A", "DN-A", None,
                                            "200.00", "10.00", "21.00", "210.00", "21.00", "231.00",
                                            posted_goods="200.00", posted_freight="10.00")
        self.b = PostedOrderRevenueEvidence("ERP", "ORD", "EUR", "INV-B", "DN-B", None,
                                            "100.00", "10.00", "11.00", "110.00", "11.00", "121.00",
                                            posted_goods="100.00", posted_freight="10.00")
        self.credit = PostedOrderRevenueEvidence("ERP", "ORD", "EUR", "CREDIT-A", "DN-A", "INV-A",
                                                 "-100.00", "0.00", "-10.00", "-100.00", "-10.00", "-110.00")
        self.entries = [self.a, self.b, self.credit]

    def match(self, **changes):
        from smartstock.profitability import match_order_revenue

        defaults = {"invoice_by_delivery":{"DN-A":"INV-A","DN-B":"INV-B"},
                    "original_by_credit":{"CREDIT-A":"INV-A"}, "entries":self.entries}
        return match_order_revenue("ERP", "ORD", "EUR", **{**defaults, **changes})

    def test_retained_billed_freight_after_buyer_credit_is_included_but_tax_is_not(self):
        self.assertEqual(self.match(entries=self.entries[::-1]),
                         {"net_revenue":"220.00", "net_goods":"200.00", "net_billed_freight":"20.00",
                          "sales_tax":"22.00", "missing_vouchers":()})

    def test_no_partial_net_revenue_when_exact_credit_or_invoice_is_missing(self):
        for entries, missing in (([self.a,self.b], ("CREDIT-A",)), ([self.a,self.credit], ("INV-B",)),
                                 ([self.credit], ("INV-A","INV-B"))):
            with self.subTest(missing=missing):
                self.assertEqual(self.match(entries=entries), {"net_revenue":None,"net_goods":None,
                    "net_billed_freight":None,"sales_tax":None,"missing_vouchers":missing})

    def test_other_delivery_company_order_credit_link_or_duplicate_is_rejected(self):
        from dataclasses import replace

        for change in ({"company":"OTHER"},{"order":"OTHER"},{"currency":"USD"},{"delivery":"DN-B"},
                       {"credit_against":"INV-B"},{"voucher":"PAYMENT"},{"voucher":"INV-A"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.match(entries=[self.a, self.b, replace(self.credit, **change)])
        with self.assertRaises(ValueError):
            self.match(entries=[self.a,self.b,self.credit,self.credit])

    def test_independent_revenue_tax_and_receivable_each_must_match_invoice_amounts(self):
        from dataclasses import replace

        for change in ({"posted_revenue":"220"},{"posted_tax":"20"},{"posted_receivable":"230"},{"billed_freight":"-10"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.match(entries=[replace(self.a, **change),self.b,self.credit])

    def test_equal_combined_income_cannot_hide_wrong_freight_ledger_or_missing_leg(self):
        from dataclasses import replace

        for legs in ({"posted_goods": "199", "posted_freight": "11"},
                     {"posted_goods": "210", "posted_freight": "0"},
                     {"posted_goods": None}, {"posted_freight": None}):
            with self.subTest(legs=legs), self.assertRaises(ValueError):
                self.match(entries=[replace(self.a, **legs), self.b, self.credit])

    def test_only_a_verified_freight_credit_reduces_retained_freight(self):
        from dataclasses import replace

        credited = replace(self.credit, billed_freight="-5.00", sales_tax="-10.50", posted_revenue="-105.00",
                           posted_tax="-10.50", posted_receivable="-115.50", posted_goods="-100.00",
                           posted_freight="-5.00")
        self.assertEqual(self.match(entries=[self.a, self.b, credited]),
                         {"net_revenue": "215.00", "net_goods": "200.00", "net_billed_freight": "15.00",
                          "sales_tax": "21.50", "missing_vouchers": ()})
        with self.assertRaises(ValueError):
            self.match(entries=[self.a, self.b, replace(credited, posted_goods="-105.00", posted_freight="0")])

    def test_linked_credits_cannot_in_total_exceed_one_original_component(self):
        from dataclasses import replace

        extra = replace(self.credit, voucher="CREDIT-A2", goods_net="-100.01",
                        posted_revenue="-100.01", posted_receivable="-110.01")
        with self.assertRaises(ValueError):
            self.match(entries=[*self.entries,extra], original_by_credit={"CREDIT-A":"INV-A","CREDIT-A2":"INV-A"})


class PostedCarrierExpenseTests(unittest.TestCase):
    def setUp(self):
        from smartstock.profitability import PostedCarrierChargeEvidence

        self.bills = {"DN-A": ("PI-A", "LINE-A", "PARCEL"), "DN-B": ("PI-B", "LINE-B", "PARCEL"),
                      "RET": ("PI-R", "LINE-R", "PARCEL")}
        self.credits = {"PI-R": [("DEBIT-R", "CREDIT-LINE")]}
        def entry(movement, voucher, line, charge, original=None, original_line=None):
            return PostedCarrierChargeEvidence("ERP", "ORD", "EUR", movement, voucher, line, "PARCEL",
                                               original, original_line, charge, charge, charge)
        self.rows = [entry("DN-A", "PI-A", "LINE-A", "8.00"), entry("DN-B", "PI-B", "LINE-B", "6.00"),
                     entry("RET", "PI-R", "LINE-R", "2.00"),
                     entry("RET", "DEBIT-R", "CREDIT-LINE", "-2.00", "PI-R", "LINE-R")]

    def match(self, **changes):
        from smartstock.profitability import match_order_carrier_cost

        args = {"shipments": ("DN-A", "DN-B"), "original_by_return": {"RET": "DN-A"},
                "bills_by_movement": self.bills, "credits_by_original": self.credits, "entries": self.rows}
        return match_order_carrier_cost("ERP", "ORD", "EUR", **{**args, **changes})

    def test_exact_linked_supplier_credit_reduces_only_carrier_cost(self):
        self.assertEqual(self.match(entries=self.rows[::-1]),
                         {"outbound_carrier": "14.00", "return_carrier": "2.00", "carrier_credits": "2.00",
                          "net_carrier_cost": "14.00", "missing_vouchers": ()})
        self.assertEqual(self.match(credits_by_original={}, entries=self.rows[:-1])["net_carrier_cost"], "16.00")

    def test_unknown_carrier_cost_is_not_zero_or_partial_when_a_required_row_is_absent(self):
        for i, row in enumerate(self.rows):
            with self.subTest(voucher=row.voucher):
                self.assertEqual(self.match(entries=self.rows[:i] + self.rows[i + 1:]),
                                 {"outbound_carrier": None, "return_carrier": None, "carrier_credits": None,
                                  "net_carrier_cost": None, "missing_vouchers": (row.voucher,)})

    def test_other_invoice_supplier_scope_or_wrong_ledger_never_reduces_charge(self):
        from dataclasses import replace

        for change in ({"original": "PI-A"}, {"original_line": "LINE-A"}, {"supplier": "OTHER"},
                       {"company": "OTHER"}, {"order": "OTHER"}, {"currency": "USD"},
                       {"voucher": "PAYMENT"}, {"movement": "DN-B"}, {"line": "OTHER"},
                       {"expense_debit_less_credit": "2.00"}, {"payable_credit_less_debit": "-1.00"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.match(entries=[*self.rows[:-1], replace(self.rows[-1], **change)])
        with self.assertRaises(ValueError):
            self.match(entries=[*self.rows, self.rows[-1]])

    def test_linked_credits_cannot_exceed_original_even_when_order_total_remains_positive(self):
        from dataclasses import replace

        excess = replace(self.rows[-1], voucher="DEBIT-EXCESS", line="OTHER-CREDIT",
                         signed_line_cost="-0.01", expense_debit_less_credit="-0.01", payable_credit_less_debit="-0.01")
        with self.assertRaises(ValueError):
            self.match(entries=[*self.rows, excess], credits_by_original={"PI-R": [
                ("DEBIT-R", "CREDIT-LINE"), ("DEBIT-EXCESS", "OTHER-CREDIT")]})

    def test_missing_mapping_duplicate_bill_and_foreign_return_are_refused(self):
        for change in ({"bills_by_movement": {"DN-A": self.bills["DN-A"]}},
                       {"bills_by_movement": {**self.bills, "DN-B": self.bills["DN-A"]}},
                       {"original_by_return": {"RET": "OTHER"}},
                       {"credits_by_original": {"OTHER": [("DEBIT-R", "CREDIT-LINE")]}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.match(**change)
