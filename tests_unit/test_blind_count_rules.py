import unittest

import conftest  # noqa: F401  (installs the Frappe stub)

from smartstock.blind_count_rules import CountAttempt, Difference, Observation, compare, independent_of_evidence, review_state


class BlindCountRulesTest(unittest.TestCase):
    def test_equal_quantity_with_different_serial_is_a_discrepancy(self):
        expected = Observation(3, ("B", "A", "C"))
        observed = Observation(3, ("A", "B", "D"))
        self.assertEqual(compare(expected, observed), Difference(0, ("C",), ("D",)))
        self.assertEqual(review_state(expected, CountAttempt("counter", observed)), "recount_required")

    def test_zero_serial_count_is_not_an_untracked_count(self):
        self.assertEqual(compare(Observation(2, ("A", "B")), Observation(0, ())), Difference(-2, ("A", "B"), ()))
        with self.assertRaises(ValueError):
            compare(Observation(0), Observation(0, ()))

    def test_duplicate_or_incomplete_labels_do_not_establish_identity(self):
        for quantity, labels in [(2, ("A", "a")), (2, ("A",)), (0, ("A",)), (1, ["A"]), (1, ("A with spaces",))]:
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                Observation(quantity, labels)
        for quantity in [True, -1, 1.5, "5", 1_000_001]:
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                Observation(quantity)

    def test_order_of_native_serials_does_not_change_observation(self):
        first = Observation(2, ("B", "A"))
        second = Observation(2, ("A", "B"))
        self.assertEqual(first, second)
        self.assertFalse(compare(first, second).exists)

    def test_known_distinct_spelling_is_not_silently_matched(self):
        self.assertEqual(compare(Observation(1, ("Serial-A",)), Observation(1, ("serial-a",))),
                         Difference(0, ("Serial-A",), ("serial-a",)))

    def test_matching_first_count_does_not_require_discrepancy_approval(self):
        expected = Observation(10)
        first = CountAttempt("counter", expected)
        self.assertEqual(review_state(expected, first), "matched")
        with self.assertRaises(ValueError):
            review_state(expected, first, recount=first)

    def test_matching_replacement_in_open_case_still_requires_blind_verification(self):
        expected = Observation(4)
        first = CountAttempt("worker", expected)
        matching = CountAttempt("second", expected)
        different = CountAttempt("second", Observation(3))
        self.assertEqual(review_state(expected, first, linked_discrepancy=True), "recount_required")
        self.assertEqual(review_state(expected, first, recount=matching, linked_discrepancy=True), "independent_review")
        self.assertEqual(review_state(expected, first, recount=different, linked_discrepancy=True), "investigation_required")

    def test_two_person_team_can_recount_without_authorizing_the_counter(self):
        expected = Observation(10)
        first = CountAttempt("employee", Observation(8))
        recount = CountAttempt("employee", Observation(8))
        self.assertEqual(review_state(expected, first), "recount_required")
        self.assertEqual(review_state(expected, first, recount=recount), "independent_review")
        self.assertFalse(independent_of_evidence("EMPLOYEE", discrepancy_reporter="employee", attempts=(first, recount)))
        self.assertTrue(independent_of_evidence("owner", discrepancy_reporter="employee", attempts=(first, recount)))

    def test_final_count_requires_conflict_and_investigation_reference(self):
        expected = Observation(10)
        first = CountAttempt("counter", Observation(8))
        recount = CountAttempt("recount", Observation(10))
        final = CountAttempt("investigator", Observation(10))
        self.assertEqual(review_state(expected, first, recount=recount), "investigation_required")
        with self.assertRaises(ValueError):
            review_state(expected, first, final=final, investigation_reference="CASE-17")
        with self.assertRaises(ValueError):
            review_state(expected, first, recount=recount, final=final)
        self.assertEqual(review_state(expected, first, recount=recount, final=final, investigation_reference="CASE-17"),
                         "independent_review")

    def test_same_total_on_recount_does_not_hide_serial_disagreement(self):
        expected = Observation(3, ("A", "B", "C"))
        first = CountAttempt("counter", Observation(3, ("A", "B", "D")))
        recount = CountAttempt("recount", Observation(3, ("A", "B", "E")))
        self.assertEqual(review_state(expected, first, recount=recount), "investigation_required")
        with self.assertRaises(ValueError):
            review_state(expected, first, recount=recount, final=recount, investigation_reference="customer@example.invalid")

    def test_reporter_and_every_count_participant_are_excluded(self):
        attempts = tuple(CountAttempt(actor, Observation(8)) for actor in ("counter", "owner", "investigator"))
        for actor in ("reporter", "counter", "OWNER", "investigator", ""):
            with self.subTest(actor=actor):
                self.assertFalse(independent_of_evidence(actor, discrepancy_reporter="reporter", attempts=attempts))
        self.assertTrue(independent_of_evidence("supervisor", discrepancy_reporter="reporter", attempts=attempts))
        self.assertFalse(independent_of_evidence("supervisor", discrepancy_reporter="", attempts=attempts))
        self.assertFalse(independent_of_evidence("supervisor", discrepancy_reporter="reporter", attempts=()))
