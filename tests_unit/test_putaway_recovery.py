import unittest
from dataclasses import replace

from smartstock.putaway_recovery import PutAwayHistory, PutAwayIntent, PutAwayReview, review_putaway


class TestPutAwayRecovery(unittest.TestCase):
    def setUp(self):
        self.intent = PutAwayIntent("company-a", "move-1", "receipt-1", "row-1", "sku-a", "incoming", "A-01", 2)
        self.posted = PutAwayHistory(self.intent, "native-transfer-1")

    def review(self, intent, *history, accepted=4, verified=True, route=True):
        return review_putaway(intent, history, accepted_quantity=accepted, verified_history=verified, verified_route=route)

    def test_replaying_same_two_pieces_recovers_original_voucher_without_new_review(self):
        self.assertEqual(self.review(self.intent), PutAwayReview("new_review_only"))
        self.assertEqual(self.review(self.intent, self.posted), PutAwayReview("already_posted", "native-transfer-1"))

    def test_a_distinct_transfer_can_move_only_the_unmoved_remainder(self):
        next_move = replace(self.intent, reference="move-2", shelf="B-03")
        self.assertEqual(self.review(next_move, self.posted), PutAwayReview("new_review_only"))
        self.assertEqual(self.review(replace(next_move, quantity=3), self.posted),
                         PutAwayReview("quantity_exceeds_accepted_remainder"))
        self.assertEqual(self.review(next_move, self.posted, PutAwayHistory(next_move, "native-transfer-2")),
                         PutAwayReview("already_posted", "native-transfer-2"))

    def test_unresolved_submission_blocks_same_line_even_with_new_reference(self):
        pending = PutAwayHistory(self.intent, None)
        for intent in (self.intent, replace(self.intent, reference="move-2")):
            self.assertEqual(self.review(intent, pending), PutAwayReview("recover_existing"))

    def test_same_reference_does_not_approve_a_changed_shelf_or_quantity(self):
        for change in ({"shelf": "B-03"}, {"quantity": 1}, {"receipt_line": "row-2"}):
            with self.subTest(change=change):
                self.assertEqual(self.review(replace(self.intent, **change), self.posted),
                                 PutAwayReview("reference_conflict"))

    def test_company_scope_and_unverified_routes_or_histories(self):
        other = PutAwayHistory(replace(self.intent, company="company-b"), "native-other")
        self.assertEqual(self.review(self.intent, other), PutAwayReview("new_review_only"))
        self.assertEqual(self.review(self.intent, self.posted, verified=False), PutAwayReview("history_unverified"))
        self.assertEqual(self.review(self.intent, self.posted, route=False), PutAwayReview("route_unverified"))
        aliases = PutAwayHistory(replace(self.intent, reference="different"), self.posted.voucher)
        self.assertEqual(self.review(self.intent, self.posted, aliases), PutAwayReview("history_unverified"))
        self.assertEqual(self.review(self.intent, self.posted, accepted=1), PutAwayReview("history_unverified"))

    def test_rejects_ambiguous_scope_or_invalid_quantity_before_recovery(self):
        for change in ({"quantity": True}, {"quantity": 1.5}, {"quantity": 0}, {"shelf": "incoming"}, {"hold": " "},
                       {"receipt_line": ""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review(replace(self.intent, **change), self.posted)
