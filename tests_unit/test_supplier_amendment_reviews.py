import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import supplier_amendment_reviews as reviews, supplier_order_pricing as pricing
from smartstock.fixture_data import COMPANY_A, PRODUCT_A


class TestIndependentSupplierPriceReview(unittest.TestCase):
    def setUp(self):
        self.proposal_id = "11111111-1111-4111-8111-111111111111"
        self.order_id = "22222222-2222-4222-8222-222222222222"
        self.payload = {"company_id": COMPANY_A, "proposal_id": self.proposal_id, "review_reason": "Verified supplier quote"}
        self.access = Row(company_id=COMPANY_A, erpnext_company="Native A", actor="owner@example.invalid",
                          membership="owner-row", capabilities=("review_supplier_price_proposals",))
        self.proposal = Row(supplier_order=self.order_id, order_line_id="line-1", product=PRODUCT_A,
                            currency="EUR", open_units=4, old_unit_rate="100", new_unit_rate="110",
                            price_revision=1, reason="Supplier quote", proposed_by="maker@example.invalid",
                            review_status="pending", reviewed_by=None, review_reason=None, approved_revision=0)
        self.db = Mock()
        self.db.get_value.side_effect = lambda doctype, *args, **kwargs: (
            self.proposal if doctype == reviews.PROPOSAL else "EUR" if doctype == "Company" else None)
        self.snapshot = Mock(return_value=("line-1", 4, "100", 1))
        flags = {reviews.PROPOSAL_PROFILE: {COMPANY_A: True}, reviews.APPROVED_PRICE_PROFILE: {COMPANY_A: True}}
        self.audit = Mock()
        for shim in (patch.object(reviews.frappe, "db", self.db, create=True),
                     patch.object(reviews.frappe, "conf", flags, create=True),
                     patch.object(reviews.frappe, "utils", Row(now_datetime=lambda: "synthetic-date"), create=True),
                     patch.object(reviews, "require_company_access", return_value=self.access),
                     patch.object(reviews, "_locked_order", return_value=Row(name=self.order_id)),
                     patch.object(reviews, "_open_price", self.snapshot), patch.object(reviews, "_record_audit", self.audit)):
            shim.start()
            self.addCleanup(shim.stop)

    def test_approval_records_effective_rate_only(self):
        self.assertEqual(reviews.approve_supplier_proposal(self.payload),
                         {"proposal_id": self.proposal_id, "status": "approved", "price_revision": 2})
        updated = self.db.set_value.call_args_list
        self.assertEqual(len(updated), 2)
        self.assertEqual(updated[1].args, ("SmartStock Supplier Order Line", "line-1", {"effective_unit_rate": "110",
                         "approved_price_proposal": self.proposal_id, "price_revision": 2}))
        self.audit.assert_called_once()
        self.db.commit.assert_not_called()

    def test_self_review_or_another_receipt_blocks_approval_before_writes(self):
        self.access.actor = self.proposal.proposed_by.upper()
        with self.assertRaises(reviews.AccessError) as denied:
            reviews.approve_supplier_proposal(self.payload)
        self.assertEqual(denied.exception.code, "independent_approval_required")
        self.access.actor = "owner@example.invalid"
        self.snapshot.return_value = ("line-1", 3, "100", 1)
        with self.assertRaises(reviews.AccessError) as stale:
            reviews.approve_supplier_proposal(self.payload)
        self.assertEqual(stale.exception.code, "stale_price_proposal")
        self.db.set_value.assert_not_called()
        self.audit.assert_not_called()

    def test_retry_of_confirmed_approval_does_not_write_again(self):
        self.proposal.review_status = "approved"
        self.proposal.reviewed_by = self.access.actor
        self.proposal.review_reason = self.payload["review_reason"]
        self.proposal.approved_revision = 2
        self.assertEqual(reviews.approve_supplier_proposal(self.payload)["price_revision"], 2)
        with self.assertRaises(reviews.AccessError):
            reviews.approve_supplier_proposal({**self.payload, "review_reason": "new reason"})
        self.snapshot.assert_not_called()
        self.db.set_value.assert_not_called()

    def test_effective_rate_requires_exact_approved_revision_and_independent_evidence(self):
        line = Row(name="line-1", price_revision=2, effective_unit_rate="110", agreed_unit_rate="100", approved_price_proposal=self.proposal_id)
        self.proposal.review_status = "approved"
        self.proposal.reviewed_by = self.access.actor
        self.proposal.review_reason = "Checked"
        self.proposal.reviewed_at = "synthetic-time"
        self.proposal.approved_revision = 2
        self.assertEqual(pricing.effective_unit_rate(self.access, self.order_id, PRODUCT_A, line, "EUR", for_update=True), "110")
        self.assertEqual(self.db.get_value.call_args.args[1], {"name": self.proposal_id, "company": COMPANY_A,
            "supplier_order": self.order_id, "product": PRODUCT_A, "order_line_id": "line-1"})
        self.proposal.reviewed_by = self.proposal.proposed_by
        with self.assertRaises(reviews.AccessError):
            pricing.effective_unit_rate(self.access, self.order_id, PRODUCT_A, line, "EUR", for_update=True)
