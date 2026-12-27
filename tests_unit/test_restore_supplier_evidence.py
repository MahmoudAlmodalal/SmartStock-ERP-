import unittest
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import restore_supplier_evidence as restore


class TestSupplierRestoreEvidence(unittest.TestCase):
    def test_equal_counts_do_not_hide_swapped_receipts_repriced_lines_or_approval_loss(self):
        left = {"name": "l1", "invoice_line_id": "I1", "receipt_line_id": "R1", "unit_rate": "10"}
        right = {"name": "l2", "invoice_line_id": "I2", "receipt_line_id": "R2", "unit_rate": "12"}
        base = restore.fingerprint_rows([left, right])
        self.assertEqual(base, restore.fingerprint_rows([right, left]))
        for damaged in ([{**left, "receipt_line_id": "R2"}, {**right, "receipt_line_id": "R1"}],
                        [left, {**right, "unit_rate": "11"}], [left], [left, left]):
            self.assertNotEqual(restore.fingerprint_rows(damaged), base)
        approved = {"name": "P1", "review_status": "approved", "reviewed_by": "Independent reviewer"}
        self.assertNotEqual(restore.fingerprint_rows([approved]), restore.fingerprint_rows([{**approved, "review_status": "pending"}]))
        self.assertNotIn("Independent reviewer", str(restore.fingerprint_rows([approved])))

    def test_restore_checks_are_company_scoped_and_request_visible_evidence_fields(self):
        get_all = Mock(side_effect=[[{"name": "L1"}, {"name": "L2"}], [{"name": "P1"}],
                                    [{"name": "ORDER-1", "purchase_invoice": "PINV-1"}]])
        payment = {"payment_entry": "PAY-1", "reference": "sensitive-reference", "posting_date": "2026-12-17", "amount": "1.25"}
        get_value = Mock(return_value="ERPNext fixture")
        with patch.object(restore.frappe, "get_all", get_all, create=True), patch.object(
            restore.frappe, "db", Mock(get_value=get_value), create=True
        ), patch.object(restore, "invoice_payments", return_value=[payment]) as native_payments:
            values = restore.supplier_evidence_snapshot("company-a")
        self.assertEqual({key: record["count"] for key, record in values.items()},
                         {"native_bill_lots": 2, "price_proposals": 1, "native_payment_allocations": 1})
        self.assertTrue(all(call.kwargs["filters"]["company"] == "company-a" for call in get_all.call_args_list))
        self.assertEqual(get_all.call_args_list[2].kwargs["filters"]["purchase_invoice"], ["is", "set"])
        self.assertIn("receipt_line_id", get_all.call_args_list[0].kwargs["fields"])
        self.assertIn("reviewed_by", get_all.call_args_list[1].kwargs["fields"])
        native_payments.assert_called_once_with("PINV-1", "ERPNext fixture")
        get_value.assert_called_once_with("SmartStock Company", "company-a", "company")
        self.assertNotIn("sensitive-reference", str(values))

    def test_equal_total_payment_reallocation_still_changes_the_fingerprint(self):
        a = {"supplier_order": "O1", "purchase_invoice": "P1", "payment_entry": "PE1", "amount": "1.25"}
        b = {"supplier_order": "O2", "purchase_invoice": "P2", "payment_entry": "PE2", "amount": "6.75"}
        original = restore.fingerprint_rows([a, b])
        self.assertEqual(original, restore.fingerprint_rows([b, a]))
        self.assertNotEqual(original, restore.fingerprint_rows([{**a, "amount": b["amount"]},
                                                                 {**b, "amount": a["amount"]}]))
        self.assertNotEqual(original, restore.fingerprint_rows([{**a, "purchase_invoice": "P2"}, b]))
        self.assertNotEqual(original, restore.fingerprint_rows([a]))


class TestReceivableRestoreEvidence(unittest.TestCase):
    @staticmethod
    def _load_fixture():
        import importlib
        import sys
        from types import ModuleType

        names = ("frappe.utils", "frappe.utils.background_jobs", "frappe.utils.file_manager")
        modules = {name: ModuleType(name) for name in names}
        modules["frappe.utils.background_jobs"].get_jobs = lambda **_: {}
        modules["frappe.utils.file_manager"].get_content_hash = lambda content: content.hex()
        modules["frappe.utils.file_manager"].save_file = Mock()
        with patch.dict(sys.modules, {name: sys.modules.get(name, module) for name, module in modules.items()}):
            return importlib.import_module("smartstock.restore_fixture")

    @staticmethod
    def _schema():
        import sys
        from types import SimpleNamespace

        # The isolate reads only schema constants; native report/quote imports require bench.
        return patch.dict(sys.modules, {
            "smartstock.operations_report": SimpleNamespace(RECEIVABLES_REHEARSAL_PROFILE="smartstock_receivables_rehearsal"),
            "smartstock.quotes": SimpleNamespace(CUSTOMER="SmartStock Sales Customer"),
        })

    def test_profitability_restore_refuses_either_profile_on_both_disposable_sites(self):
        import sys
        from types import SimpleNamespace

        fixture = self._load_fixture()
        scope = "smartstock_order_cost_scope_rehearsal"
        preview = "smartstock_order_profitability_rehearsal"
        report = SimpleNamespace(ORDER_COST_SCOPE_REHEARSAL_PROFILE=scope, ORDER_PROFITABILITY_REHEARSAL_PROFILE=preview)
        with patch.dict(sys.modules, {"smartstock.operations_report": report}):
            for site in ("fixture-ci-a.smartstock.localhost", "restore-ci-scratch.smartstock.localhost"):
                with self.subTest(site=site), patch.object(fixture.frappe, "local", SimpleNamespace(site=site), create=True):
                    for conf in ({}, {scope: {}}, {preview: {"fixture": "do-not-print"}}):
                        with patch.object(fixture.frappe, "conf", conf, create=True):
                            if not conf:
                                self.assertIsNone(fixture.verify_profitability_preview_disabled())
                            else:
                                with self.assertRaisesRegex(ValueError, "Remove both profitability rehearsal settings") as error:
                                    fixture.verify_profitability_preview_disabled()
                                self.assertNotIn("do-not-print", str(error.exception))
            with patch.object(fixture.frappe, "local", SimpleNamespace(site="live.example.invalid"), create=True):
                with self.assertRaisesRegex(ValueError, "disposable site"):
                    fixture.verify_profitability_preview_disabled()

    def test_exact_dates_and_links_survive_without_exposing_the_synthetic_ids(self):
        fixture = self._load_fixture()

        class Row(dict):
            __getattr__ = dict.__getitem__

        earlier, later = "2026-12-18", "2026-12-19"
        original = Row(name="do-not-print-invoice", customer="do-not-print-customer", currency="EUR",
                       posting_date=earlier, due_date=later, grand_total=80, outstanding_amount=45)
        payment = Row(name="do-not-print-payment", reference_no="SYNTH-HTTPS-RECEIVABLES-35", posting_date=later)
        advance = Row(name="do-not-print-advance", reference_no="SYNTH-HTTPS-RECEIVABLES-ADVANCE-25", posting_date=later)
        credit = Row(name="do-not-print-credit", posting_date=later, grand_total=-20, outstanding_amount=-20)
        journal = Row(name="do-not-print-journal", posting_date=later)

        def ledger(kind, voucher, against_kind, against, amount, date):
            return Row(voucher_type=kind, voucher_no=voucher, against_voucher_type=against_kind,
                       against_voucher_no=against, posting_date=date, account="fixture-receivable",
                       account_currency="EUR", amount_in_account_currency=amount)

        rows = [
            ledger("Sales Invoice", original.name, "Sales Invoice", original.name, 80, earlier),
            ledger("Payment Entry", payment.name, "Sales Invoice", original.name, -35, later),
            ledger("Payment Entry", advance.name, "Payment Entry", advance.name, -25, later),
            ledger("Sales Invoice", credit.name, "Sales Invoice", credit.name, -20, later),
            ledger("Journal Entry", journal.name, "Journal Entry", journal.name, 5, later),
        ]

        def simulate(entries):
            get_value = Mock(side_effect=["Fixture Company A", "Synthetic HTTPS receivables test-only"])
            get_all = Mock(side_effect=[[original], [payment, advance], [credit], [journal], entries])
            with self._schema(), patch.object(fixture.frappe, "conf", {}, create=True), patch.object(
                fixture.frappe, "db", Mock(get_value=get_value), create=True
            ), patch.object(fixture.frappe, "get_all", get_all, create=True):
                result = fixture._receivables_evidence()
            self.assertEqual(get_all.call_args_list[-1].kwargs["filters"]["party"], original.customer)
            return result

        exact = simulate(rows)
        self.assertEqual(exact, simulate(list(reversed(rows))))
        self.assertEqual(exact["invoice"]["count"], 1)
        self.assertEqual(exact["ledger"]["count"], 5)
        self.assertTrue(exact["preview_disabled"])
        self.assertNotIn("do-not-print", str(exact))
        with self.assertRaisesRegex(ValueError, "amount, date, or source allocation"):
            simulate([rows[0], Row(rows[1], against_voucher_no=credit.name), *rows[2:]])
        with self.assertRaisesRegex(ValueError, "amount, date, or source allocation"):
            simulate([rows[0], Row(rows[1], posting_date=earlier), *rows[2:]])
        with self.assertRaisesRegex(ValueError, "mixed-currency"):
            simulate([*rows[:2], Row(rows[2], account_currency="USD"), *rows[3:]])

    def test_requires_the_preview_disabled_before_reading_fixture_records(self):
        fixture = self._load_fixture()
        db = Mock()
        with self._schema(), patch.object(fixture.frappe, "conf", {"smartstock_receivables_rehearsal": {"fixture": True}}, create=True),                 patch.object(fixture.frappe, "db", db, create=True):
            with self.assertRaisesRegex(ValueError, "must be disabled"):
                fixture._receivables_evidence()
        db.get_value.assert_not_called()
