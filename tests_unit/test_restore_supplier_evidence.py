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
