import unittest
from dataclasses import replace
from decimal import Decimal

from smartstock.supplier_price_amendment import AmendmentError, OpenPrice, PriceProposal, approve_outstanding_price


class TestSupplierPriceAmendment(unittest.TestCase):
    def setUp(self):
        self.current = OpenPrice("order-line-1", revision=2, currency="USD", open_units=4, unit_rate=Decimal(100))
        self.proposal = PriceProposal(self.current, Decimal(110), "Buyer", "New supplier confirmation")

    def test_reprices_exact_outstanding_units_but_does_not_change_previous_lots(self):
        historical = (6, Decimal(100))
        approved = approve_outstanding_price(self.current, self.proposal, reviewer="Reviewer")
        self.assertEqual(approved.original, self.current)
        self.assertEqual(approved.amended, OpenPrice("order-line-1", 3, "USD", 4, Decimal(110)))
        self.assertEqual((approved.proposed_by, approved.approved_by, approved.reason), ("Buyer", "Reviewer", "New supplier confirmation"))
        self.assertEqual((historical[0] * historical[1], approved.amended.open_units * approved.amended.unit_rate), (600, 440))

    def test_another_receipt_currency_or_pricing_revision_requires_a_new_proposal(self):
        for state in (replace(self.current, open_units=3), replace(self.current, currency="EUR"),
                      replace(self.current, unit_rate=Decimal(101)), replace(self.current, revision=3),
                      replace(self.current, order_line_id="unrelated-order-line")):
            with self.subTest(state=state), self.assertRaises(AmendmentError) as error:
                approve_outstanding_price(state, self.proposal, reviewer="Reviewer")
            self.assertEqual(error.exception.code, "stale_price_proposal")

    def test_approval_must_be_independent_and_open_quantities_are_required(self):
        for reviewer in ("Buyer", "buyer", "", " Buyer "):
            with self.subTest(reviewer=reviewer), self.assertRaises(AmendmentError) as error:
                approve_outstanding_price(self.current, self.proposal, reviewer=reviewer)
            self.assertEqual(error.exception.code, "independent_approval_required")
        closed = replace(self.current, open_units=0)
        with self.assertRaises(AmendmentError) as error:
            approve_outstanding_price(closed, replace(self.proposal, expected=closed), reviewer="Reviewer")
        self.assertEqual(error.exception.code, "no_open_units")

    def test_no_rounding_no_blank_reason_and_no_cosmetic_amendment(self):
        for price in (Decimal("0.00001"), Decimal(0), Decimal(-1), Decimal("NaN"), Decimal("Infinity"), Decimal(100)):
            with self.subTest(price=price), self.assertRaises(AmendmentError) as error:
                approve_outstanding_price(self.current, replace(self.proposal, new_unit_rate=price), reviewer="Reviewer")
            self.assertEqual(error.exception.code, "invalid_new_price")
        with self.assertRaises(AmendmentError) as error:
            approve_outstanding_price(self.current, replace(self.proposal, reason=" \n"), reviewer="Reviewer")
        self.assertEqual(error.exception.code, "price_reason_required")
