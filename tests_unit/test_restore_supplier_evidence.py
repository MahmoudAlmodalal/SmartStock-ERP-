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
        get_all = Mock(side_effect=[[{"name": "L1"}, {"name": "L2"}], [{"name": "P1"}]])
        with patch.object(restore.frappe, "get_all", get_all, create=True):
            values = restore.supplier_evidence_snapshot("company-a")
        self.assertEqual({key: record["count"] for key, record in values.items()}, {"native_bill_lots": 2, "price_proposals": 1})
        self.assertTrue(all(call.kwargs["filters"] == {"company": "company-a"} for call in get_all.call_args_list))
        self.assertIn("receipt_line_id", get_all.call_args_list[0].kwargs["fields"])
        self.assertIn("reviewed_by", get_all.call_args_list[1].kwargs["fields"])
