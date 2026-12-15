from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

import conftest  # noqa: F401

from smartstock import payables


class TestSupplierReturnCreditPreflight(TestCase):
    def setUp(self):
        self.access = SimpleNamespace(erpnext_company="Company A")
        self.original = {"name": "BILL-1", "company": "Company A", "docstatus": 1, "is_return": 0, "update_stock": 0}
        self.linked = {"return_against": "BILL-1", "company": "Company A", "docstatus": 1, "is_return": 1}

    def test_checks_the_submitted_company_bill_and_all_linked_submitted_credits(self):
        db = Mock()
        db.get_value.side_effect = ["BILL-1", None]
        with patch.object(payables.frappe, "db", db, create=True):
            payables.require_clear_supplier_return_credit(self.access, "BILL-1")
        self.assertEqual(db.get_value.call_args_list, [
            call("Purchase Invoice", self.original, "name", for_update=True),
            call("Purchase Invoice", self.linked, "name", for_update=True),
        ])
        db.set_value.assert_not_called()

    def test_absent_native_bill_or_existing_credit_requires_review(self):
        for answers, reads in (([None], 1), (["BILL-1", "CREDIT-1"], 2)):
            with self.subTest(answers=answers):
                db = Mock()
                db.get_value.side_effect = answers
                with patch.object(payables.frappe, "db", db, create=True), self.assertRaises(payables.AccessError) as error:
                    payables.require_clear_supplier_return_credit(self.access, "BILL-1")
                self.assertEqual((error.exception.code, error.exception.status), ("supplier_credit_review_required", 409))
                self.assertNotIn("CREDIT-1", str(error.exception))
                self.assertEqual(db.get_value.call_count, reads)
                db.set_value.assert_not_called()
                db.commit.assert_not_called()
