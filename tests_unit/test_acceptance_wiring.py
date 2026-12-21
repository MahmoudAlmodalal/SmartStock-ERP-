"""Unit tests for smartstock.acceptance_wiring (#35)."""

import unittest

from smartstock.acceptance_wiring import AcceptanceError, AcceptanceLedger

REV = "0bee9ac83b0c350816adf8f16e1a103ee73ae234"
ALL = ["preflight", "readiness", "runbook", "evidence", "rehearsal"]


def cfg(**over):
    base = {
        "enabled": True,
        "candidate_revision": REV,
        "acceptors": ["mahmoud"],
        "sections": ALL,
    }
    base.update(over)
    return {"smartstock_acceptance": base}


def submission(**over):
    base = {
        "candidate_revision": REV,
        "acceptor": "mahmoud",
        "operator": "muse-runner",
        "decision": "accepted",
        "reason_code": "checks_reviewed",
        "sections_passed": list(ALL),
    }
    base.update(over)
    return base


class AcceptanceLedgerTests(unittest.TestCase):
    def assert_code(self, code, fn):
        with self.assertRaises(AcceptanceError) as ctx:
            fn()
        self.assertEqual(ctx.exception.code, code)

    def test_not_configured_fails_closed(self):
        for bad in (None, {}, {"smartstock_acceptance": {"enabled": False}},
                    cfg(enabled=1)):
            self.assert_code("acceptance_not_configured",
                             lambda b=bad: AcceptanceLedger(b))

    def test_config_validation(self):
        for over in ({"candidate_revision": "xyz"}, {"acceptors": []},
                     {"acceptors": ["a", "a"]}, {"sections": ["nope"]},
                     {"sections": []}, {"extra": True}):
            self.assert_code("acceptance_config_invalid",
                             lambda o=over: AcceptanceLedger(cfg(**o)))

    def test_accepted_records_without_launch_authorisation(self):
        ledger = AcceptanceLedger(cfg())
        result = ledger.record(submission())
        self.assertEqual(result["decision"], "accepted")
        self.assertEqual(result["sections_passed"], 5)
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_recorded"])
        self.assertNotIn("mahmoud", str(result))

    def test_identical_replay_is_idempotent(self):
        ledger = AcceptanceLedger(cfg())
        first = ledger.record(submission())
        again = ledger.record(submission(sections_passed=list(reversed(ALL))))
        self.assertTrue(again["replayed"])
        self.assertEqual(first["fingerprint"], again["fingerprint"])

    def test_different_second_decision_conflicts(self):
        ledger = AcceptanceLedger(cfg())
        ledger.record(submission())
        self.assert_code(
            "acceptance_already_recorded",
            lambda: ledger.record(submission(decision="rejected",
                                             reason_code="not_ready")))

    def test_revision_mismatch_refused(self):
        ledger = AcceptanceLedger(cfg())
        self.assert_code("acceptance_revision_mismatch",
                         lambda: ledger.record(submission(
                             candidate_revision="a" * 40)))

    def test_unlisted_acceptor_refused(self):
        ledger = AcceptanceLedger(cfg())
        self.assert_code("acceptance_acceptor_not_allowed",
                         lambda: ledger.record(submission(acceptor="other")))

    def test_self_acceptance_refused(self):
        ledger = AcceptanceLedger(cfg())
        self.assert_code("acceptance_self_acceptance_refused",
                         lambda: ledger.record(submission(operator="mahmoud")))

    def test_accepted_requires_full_checklist(self):
        ledger = AcceptanceLedger(cfg())
        self.assert_code("acceptance_checklist_incomplete",
                         lambda: ledger.record(submission(
                             sections_passed=ALL[:-1])))

    def test_rejected_may_have_incomplete_checklist(self):
        ledger = AcceptanceLedger(cfg())
        result = ledger.record(submission(decision="rejected",
                                          reason_code="rehearsal_missing",
                                          sections_passed=ALL[:-1]))
        self.assertEqual(result["decision"], "rejected")
        self.assertFalse(result["launch_authorised"])

    def test_free_text_and_unknown_keys_refused(self):
        ledger = AcceptanceLedger(cfg())
        self.assert_code("acceptance_submission_invalid",
                         lambda: ledger.record(submission(note="looks good")))
        self.assert_code("acceptance_submission_invalid",
                         lambda: ledger.record(submission(
                             reason_code="Looks Good!")))

    def test_status_counts_only(self):
        ledger = AcceptanceLedger(cfg())
        before = ledger.status()
        self.assertTrue(before["human_acceptance_required"])
        self.assertFalse(before["recorded"])
        ledger.record(submission())
        after = ledger.status()
        self.assertTrue(after["recorded"])
        self.assertEqual(after["decision"], "accepted")
        self.assertFalse(after["launch_authorised"])
        self.assertNotIn("mahmoud", str(after))


if __name__ == "__main__":
    unittest.main()
