"""SS-06 (#42): blind counts, recounts, holds and atomic correction."""

import unittest
from datetime import datetime, timedelta

from smartstock.count_policy import CountError, CountRegister

T0 = datetime(2026, 12, 18, 9, 0, 0)


def make_register(threshold=None):
    return CountRegister(authorized_reviewers=("reviewer-1", "finance-1"),
                         financial_threshold_cents=threshold)


def mandatory_register():
    """On-hand 10, reserved 8 (two reservations), physical will be 6."""
    register = make_register()
    register.register_scope(
        "co-1", "WH-1", "GPU-4070", on_hand=10,
        shelf_quantities={"A-01": 10},
        reservations=(("res-1", 5), ("res-2", 3)))
    return register


def counted(register, count_id="cnt-1", physical=6, counter="counter-1",
            recount_by="counter-2", serials=(), recount_serials=None,
            now=T0):
    register.start_count(count_id, "co-1", "WH-1", "GPU-4070",
                         counter=counter, now=now)
    register.submit_count(f"submit-{count_id}", count_id, actor=counter,
                          physical_qty=physical, serials=serials, now=now)
    if register.state(count_id).status == "recount_required":
        register.submit_recount(
            f"recount-{count_id}", count_id, actor=recount_by,
            physical_qty=physical,
            serials=serials if recount_serials is None else recount_serials,
            now=now)
    return register.state(count_id)


class BlindCountTest(unittest.TestCase):
    def test_expected_hidden_from_counter_view(self):
        register = mandatory_register()
        view = register.start_count("cnt-1", "co-1", "WH-1", "GPU-4070",
                                    counter="counter-1", now=T0)
        for hidden in ("expected_qty", "on_hand", "reserved", "variance_qty",
                       "available"):
            self.assertNotIn(hidden, view)
        self.assertEqual(view["shelves"], ("A-01",))

    def test_mandatory_scenario_10_8_6_releases_2_to_6_6_0(self):
        register = mandatory_register()
        state = counted(register, physical=6)
        self.assertEqual(state.status, "ready_for_review")
        self.assertEqual(state.affected_reservations, (("res-2", 2),))
        outcome = register.approve("op-approve", "cnt-1",
                                   reviewer="reviewer-1",
                                   release_unsupported_qty=2)
        self.assertEqual(outcome.status, "corrected")
        self.assertEqual((outcome.on_hand, outcome.reserved,
                          outcome.available), (6, 6, 0))
        self.assertEqual(outcome.released_qty, 2)
        self.assertFalse(outcome.discrepancy_hold)
        scope = register.scope_state("co-1", "WH-1", "GPU-4070")
        self.assertEqual(scope.reservations, [("res-1", 5), ("res-2", 1)])

    def test_post_correction_replay_idempotent(self):
        register = mandatory_register()
        counted(register, physical=6)
        first = register.approve("op-approve", "cnt-1", reviewer="reviewer-1",
                                 release_unsupported_qty=2)
        replay = register.approve("op-approve", "cnt-1", reviewer="reviewer-1",
                                  release_unsupported_qty=2)
        self.assertTrue(replay.replayed)
        self.assertEqual((replay.on_hand, replay.reserved, replay.available),
                         (6, 6, 0))
        self.assertEqual(first.released_qty, replay.released_qty)
        with self.assertRaises(CountError):  # same id, different payload
            register.approve("op-approve", "cnt-1", reviewer="reviewer-1",
                             release_unsupported_qty=1)

    def test_matched_count_needs_no_recount(self):
        register = mandatory_register()
        state = counted(register, physical=10)
        self.assertEqual(state.status, "ready_for_review")
        self.assertEqual(len(register.evidence("cnt-1")), 1)
        outcome = register.approve("op-approve", "cnt-1",
                                   reviewer="reviewer-1")
        self.assertEqual((outcome.on_hand, outcome.reserved,
                          outcome.available), (10, 8, 2))

    def test_mandatory_blind_recount_by_different_counter(self):
        register = mandatory_register()
        register.start_count("cnt-1", "co-1", "WH-1", "GPU-4070",
                             counter="counter-1", now=T0)
        outcome = register.submit_count("op-1", "cnt-1", actor="counter-1",
                                        physical_qty=6, now=T0)
        self.assertEqual(outcome.status, "recount_required")
        with self.assertRaises(CountError):  # approval before recount
            register.approve("op-a", "cnt-1", reviewer="reviewer-1",
                             release_unsupported_qty=2)
        view = register.recount_view("cnt-1")
        self.assertNotIn("physical_qty", view)  # first count hidden too
        with self.assertRaises(CountError):  # same counter cannot recount
            register.submit_recount("op-2", "cnt-1", actor="counter-1",
                                    physical_qty=6, now=T0)
        outcome = register.submit_recount("op-2", "cnt-1", actor="counter-2",
                                          physical_qty=6, now=T0)
        self.assertEqual(outcome.status, "ready_for_review")

    def test_missing_vs_unexpected_serials_separate(self):
        register = make_register()
        register.register_scope(
            "co-1", "WH-1", "GPU-4070", on_hand=3,
            shelf_quantities={"A-01": 3},
            shelf_serials={"A-01": ("A", "B", "C")})
        state = counted(register, physical=3, serials=("A", "B", "D"))
        # Quantity matches, serials do not: discrepancy + recount happened.
        self.assertEqual(state.status, "ready_for_review")
        self.assertEqual(state.missing_serials, ("C",))
        self.assertEqual(state.unexpected_serials, ("D",))
        outcome = register.approve("op-approve", "cnt-1",
                                   reviewer="reviewer-1")
        self.assertEqual(outcome.missing_serials, ("C",))
        self.assertEqual(outcome.unexpected_serials, ("D",))
        scope = register.scope_state("co-1", "WH-1", "GPU-4070")
        self.assertEqual(scope.expected_serials, ("A", "B", "D"))

    def test_self_approval_denied_and_unauthorized_reviewer(self):
        register = mandatory_register()
        counted(register, physical=6)
        for reviewer in ("counter-1", "counter-2"):
            with self.assertRaises(CountError) as caught:
                register.approve(f"op-{reviewer}", "cnt-1", reviewer=reviewer,
                                 release_unsupported_qty=2)
            self.assertEqual(caught.exception.args[0], "self_approval_denied")
        with self.assertRaises(CountError):
            register.approve("op-x", "cnt-1", reviewer="stranger",
                             release_unsupported_qty=2)
        scope = register.scope_state("co-1", "WH-1", "GPU-4070")
        self.assertEqual((scope.on_hand, scope.reserved), (10, 8))  # atomic

    def test_release_must_equal_unsupported_exactly(self):
        register = mandatory_register()
        counted(register, physical=6)
        with self.assertRaises(CountError):  # release not stated
            register.approve("op-1", "cnt-1", reviewer="reviewer-1")
        with self.assertRaises(CountError):  # too little: reserved > on-hand
            register.approve("op-2", "cnt-1", reviewer="reviewer-1",
                             release_unsupported_qty=1)
        with self.assertRaises(CountError):  # too much
            register.approve("op-3", "cnt-1", reviewer="reviewer-1",
                             release_unsupported_qty=3)
        scope = register.scope_state("co-1", "WH-1", "GPU-4070")
        self.assertEqual((scope.on_hand, scope.reserved), (10, 8))
        self.assertTrue(scope.discrepancy_hold)


class CountScopeTest(unittest.TestCase):
    def test_cycle_count_subset_and_full_count_all_shelves(self):
        register = make_register()
        register.register_scope("co-1", "WH-1", "GPU-4070", on_hand=10,
                                shelf_quantities={"A-01": 4, "A-02": 6})
        with self.assertRaises(CountError):  # full must cover all shelves
            register.start_count("cnt-x", "co-1", "WH-1", "GPU-4070",
                                 counter="counter-1", count_type="full",
                                 shelves=("A-01",), now=T0)
        view = register.start_count("cnt-1", "co-1", "WH-1", "GPU-4070",
                                    counter="counter-1", count_type="cycle",
                                    shelves=("A-01",), now=T0)
        self.assertEqual(view["shelves"], ("A-01",))
        register.submit_count("op-1", "cnt-1", actor="counter-1",
                              physical_qty=3, now=T0)
        register.submit_recount("op-2", "cnt-1", actor="counter-2",
                                physical_qty=3, now=T0)
        outcome = register.approve("op-a", "cnt-1", reviewer="reviewer-1")
        self.assertEqual(outcome.on_hand, 9)  # only the cycle shelf changed
        scope = register.scope_state("co-1", "WH-1", "GPU-4070")
        self.assertEqual(scope.shelf_quantities, {"A-01": 3, "A-02": 6})

    def test_conflicting_recount_needs_corrected_evidence_preserved(self):
        register = mandatory_register()
        register.start_count("cnt-1", "co-1", "WH-1", "GPU-4070",
                             counter="counter-1", now=T0)
        register.submit_count("op-1", "cnt-1", actor="counter-1",
                              physical_qty=6, now=T0)
        outcome = register.submit_recount("op-2", "cnt-1", actor="counter-2",
                                          physical_qty=7, now=T0)
        self.assertEqual(outcome.status, "investigation_required")
        with self.assertRaises(CountError):  # no approval from conflict
            register.approve("op-a", "cnt-1", reviewer="reviewer-1",
                             release_unsupported_qty=2)
        register.submit_corrected("op-3", "cnt-1", actor="counter-3",
                                  physical_qty=6,
                                  investigation_reference="INV-41",
                                  now=T0)
        evidence = register.evidence("cnt-1")
        self.assertEqual([e.phase for e in evidence],
                         ["original", "recount", "corrected"])
        self.assertEqual([e.quantity for e in evidence], [6, 7, 6])
        outcome = register.approve("op-a", "cnt-1", reviewer="reviewer-1",
                                   release_unsupported_qty=2)
        self.assertEqual((outcome.on_hand, outcome.reserved), (6, 6))
        # Original evidence is still intact after correction.
        self.assertEqual(register.evidence("cnt-1")[0].quantity, 6)

    def test_scoped_lock_warns_10_expires_15_hold_preserved(self):
        register = mandatory_register()
        register.register_scope("co-1", "WH-1", "CPU-1", on_hand=2)
        register.start_count("cnt-1", "co-1", "WH-1", "GPU-4070",
                             counter="counter-1", now=T0)
        with self.assertRaises(CountError):  # same scope locked
            register.start_count("cnt-2", "co-1", "WH-1", "GPU-4070",
                                 counter="counter-2", now=T0)
        # A different scope is not locked by this count.
        register.start_count("cnt-3", "co-1", "WH-1", "CPU-1",
                             counter="counter-2", now=T0)
        register.submit_count("op-1", "cnt-1", actor="counter-1",
                              physical_qty=6, now=T0)
        self.assertEqual(register.lock_status(
            "co-1", "WH-1", "GPU-4070", now=T0 + timedelta(minutes=9)),
            "active")
        self.assertEqual(register.lock_status(
            "co-1", "WH-1", "GPU-4070", now=T0 + timedelta(minutes=10)),
            "idle_warning")
        self.assertEqual(register.lock_status(
            "co-1", "WH-1", "GPU-4070", now=T0 + timedelta(minutes=15)),
            "expired")
        scope = register.scope_state("co-1", "WH-1", "GPU-4070")
        self.assertTrue(scope.discrepancy_hold)  # expiry never clears hold
        with self.assertRaises(CountError):  # expired lock cannot submit
            register.submit_recount("op-2", "cnt-1", actor="counter-2",
                                    physical_qty=6,
                                    now=T0 + timedelta(minutes=16))
        register.reacquire_lock("cnt-1", actor="counter-2",
                                now=T0 + timedelta(minutes=16))
        outcome = register.submit_recount(
            "op-2", "cnt-1", actor="counter-2", physical_qty=6,
            now=T0 + timedelta(minutes=16))
        self.assertEqual(outcome.status, "ready_for_review")
        self.assertTrue(outcome.discrepancy_hold)

    def test_discrepancy_hold_blocks_new_reservations_and_counts(self):
        register = mandatory_register()
        register.start_count("cnt-1", "co-1", "WH-1", "GPU-4070",
                             counter="counter-1", now=T0)
        register.submit_count("op-1", "cnt-1", actor="counter-1",
                              physical_qty=6, now=T0)
        self.assertFalse(register.can_reserve("co-1", "WH-1", "GPU-4070"))
        with self.assertRaises(CountError):
            register.add_reservation("co-1", "WH-1", "GPU-4070", "res-3", 1)

    def test_financial_threshold_requires_finance_approver(self):
        register = make_register(threshold=100_00)
        register.register_scope(
            "co-1", "WH-1", "GPU-4070", on_hand=10, unit_value_cents=60_00,
            reservations=(("res-1", 8),))
        counted(register, physical=6)  # variance 4 x 60.00 = 240.00 > 100.00
        view = register.reviewer_view("cnt-1")
        self.assertEqual(view["variance_value_cents"], 240_00)
        with self.assertRaises(CountError) as caught:
            register.approve("op-1", "cnt-1", reviewer="reviewer-1",
                             release_unsupported_qty=2)
        self.assertEqual(caught.exception.args[0],
                         "financial_threshold_requires_finance")
        scope = register.scope_state("co-1", "WH-1", "GPU-4070")
        self.assertEqual((scope.on_hand, scope.reserved), (10, 8))  # atomic
        outcome = register.approve("op-2", "cnt-1", reviewer="finance-1",
                                   reviewer_role="finance",
                                   release_unsupported_qty=2)
        self.assertEqual((outcome.on_hand, outcome.reserved,
                          outcome.available), (6, 6, 0))

    def test_under_threshold_ordinary_reviewer_approves(self):
        register = make_register(threshold=1000_00)
        register.register_scope(
            "co-1", "WH-1", "GPU-4070", on_hand=10, unit_value_cents=60_00,
            reservations=(("res-1", 8),))
        counted(register, physical=6)
        outcome = register.approve("op-1", "cnt-1", reviewer="reviewer-1",
                                   release_unsupported_qty=2)
        self.assertEqual(outcome.status, "corrected")

    def test_affected_reservations_listed_newest_first(self):
        register = make_register()
        register.register_scope(
            "co-1", "WH-1", "GPU-4070", on_hand=10,
            reservations=(("res-1", 4), ("res-2", 4), ("res-3", 2)))
        state = counted(register, physical=5)
        # Unsupported = 10 reserved - 5 physical = 5, newest first.
        self.assertEqual(state.affected_reservations,
                         (("res-3", 2), ("res-2", 3)))

    def test_surplus_count_increases_on_hand_no_release(self):
        register = mandatory_register()
        counted(register, physical=12)
        outcome = register.approve("op-1", "cnt-1", reviewer="reviewer-1")
        self.assertEqual((outcome.on_hand, outcome.reserved,
                          outcome.available), (12, 8, 4))

    def test_rejection_preserves_hold_and_stock(self):
        register = mandatory_register()
        counted(register, physical=6)
        outcome = register.reject("op-1", "cnt-1", reviewer="reviewer-1",
                                  reason="evidence incomplete")
        self.assertEqual(outcome.status, "rejected")
        self.assertTrue(outcome.discrepancy_hold)
        self.assertEqual((outcome.on_hand, outcome.reserved), (10, 8))

    def test_idempotent_submit_and_recount_replay(self):
        register = mandatory_register()
        register.start_count("cnt-1", "co-1", "WH-1", "GPU-4070",
                             counter="counter-1", now=T0)
        first = register.submit_count("op-1", "cnt-1", actor="counter-1",
                                      physical_qty=6, now=T0)
        replay = register.submit_count("op-1", "cnt-1", actor="counter-1",
                                       physical_qty=6, now=T0)
        self.assertTrue(replay.replayed)
        self.assertEqual(first.status, replay.status)
        self.assertEqual(len(register.evidence("cnt-1")), 1)
        with self.assertRaises(CountError):
            register.submit_count("op-1", "cnt-1", actor="counter-1",
                                  physical_qty=7, now=T0)


if __name__ == "__main__":
    unittest.main()
