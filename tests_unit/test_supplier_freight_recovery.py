from dataclasses import replace
from unittest import TestCase

from smartstock.supplier_freight_recovery import FreightHistory, FreightIntent, review_freight_recovery


class TestFreightRecovery(TestCase):
    def setUp(self):
        self.request = FreightIntent("fixture-a", "operation-1", "synthetic-freight", "expense-row-1",
                                     "EUR", 6000, (("receipt-a", 3600), ("receipt-b", 2400)))

    def check(self, history, expected, *, request=None, complete=True, voucher=None):
        result = review_freight_recovery(request or self.request, history, verified_complete=complete)
        self.assertEqual((result.state, result.native_voucher), (expected, voucher))

    def test_absence_only_allows_new_review_with_complete_verified_history(self):
        self.check([], "history_unverified", complete=False)
        self.check([], "new_review_only")
        elsewhere = FreightHistory(replace(self.request, company="fixture-b"), "complete", "other-voucher")
        self.check([elsewhere], "new_review_only")

    def test_lost_acknowledgement_and_pending_repost_are_not_another_voucher(self):
        self.check([FreightHistory(self.request, "unresolved")], "recover_existing")
        for state, expected in (("repost_pending", "reconcile_existing"), ("repost_failed", "review_failed_repost"),
                                ("complete", "already_applied")):
            with self.subTest(state=state):
                self.check([FreightHistory(self.request, state, "same-voucher")], expected, voucher="same-voucher")

    def test_change_of_order_or_reference_cannot_submit_the_same_expense_twice(self):
        other_reference = replace(self.request, reference="operation-2", lots=tuple(reversed(self.request.lots)))
        self.check([FreightHistory(self.request, "complete", "old-voucher")], "already_applied",
                   request=other_reference, voucher="old-voucher")

    def test_a_second_24_leg_cannot_claim_the_same_expense_even_if_under_60_cap(self):
        second_leg = replace(self.request, amount_minor=2400, lots=(("receipt-b", 2400),))
        history = [FreightHistory(second_leg, "complete", "old-voucher")]
        self.check(history, "already_applied", request=replace(second_leg, reference="retry-other-ref"), voucher="old-voucher")
        self.check(history, "source_conflict", request=replace(self.request, reference="different-allocation"))
        self.check(history, "reference_conflict")

    def test_conflicting_register_or_missing_native_voucher_fails_closed(self):
        ambiguous = [FreightHistory(self.request, "unresolved"), FreightHistory(self.request, "complete", "other")]
        self.check(ambiguous, "history_unverified")
        self.check([FreightHistory(self.request, "repost_failed")], "history_unverified")

    def test_invalid_minor_units_or_duplicate_lots_do_not_pass(self):
        for bad in (replace(self.request, amount_minor=True), replace(self.request, lots=(("same", 3000), ("same", 3000))),
                    replace(self.request, lots=(("receipt-a", 5900),))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.check([], "new_review_only", request=bad)
