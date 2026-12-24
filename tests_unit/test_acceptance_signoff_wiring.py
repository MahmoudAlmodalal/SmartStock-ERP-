import unittest

from smartstock.acceptance_signoff_wiring import (
    AcceptanceSignoffError,
    build_acceptance_signoff,
)


def evidence(**extra):
    record = {
        "kind": "acceptance_rehearsal",
        "outcome": "passed",
        "failed_phase": None,
        "failure_code": None,
        "duration_ms": 1200,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }
    record.update(extra)
    return record


def enabled(approvers=("ops", "finance")):
    section = {"enabled": True, "approvers": list(approvers)}
    return lambda: {"smartstock_acceptance_signoff": section}


class AcceptanceSignoffTests(unittest.TestCase):
    def build(self, config=None, record=None):
        self.decisions = []
        return build_acceptance_signoff(
            record or self.decisions.append,
            config or enabled(),
        )

    def code(self, fn):
        with self.assertRaises(AcceptanceSignoffError) as ctx:
            fn()
        return ctx.exception.code

    def test_full_approval_records_once_never_authorises(self):
        packet = self.build()
        self.assertEqual(
            packet.review(evidence())["state"],
            "awaiting_approvals",
        )
        self.assertEqual(packet.approve("ops")["approvals"], 1)
        result = packet.approve("finance")
        self.assertEqual(result["state"], "approved")
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])
        self.assertEqual(len(self.decisions), 1)
        self.assertEqual(self.decisions[0]["outcome"], "approved")
        self.assertEqual(self.decisions[0]["approvals"], 2)
        self.assertFalse(self.decisions[0]["launch_authorised"])
        self.assertEqual(
            len(self.decisions[0]["evidence_digest"]), 64
        )

    def test_failed_or_tampered_evidence_refused(self):
        for bad in (
            evidence(outcome="failed", failed_phase="health",
                     failure_code="x"),
            evidence(launch_authorised=True),
            evidence(human_acceptance_required=False),
            evidence(duration_ms=True),
            evidence(duration_ms=3_600_001),
            evidence(extra="nope"),
            {"kind": "acceptance_rehearsal"},
            None,
        ):
            packet = self.build()
            self.assertEqual(
                self.code(lambda: packet.review(bad)),
                "acceptance_signoff_evidence_invalid",
            )
            self.assertEqual(
                packet.status()["state"], "awaiting_evidence"
            )

    def test_config_fail_closed(self):
        for config in (
            lambda: {},
            lambda: {"smartstock_acceptance_signoff":
                     {"enabled": True, "approvers": ["only"]}},
            lambda: {"smartstock_acceptance_signoff":
                     {"enabled": True,
                      "approvers": ["a", "a"]}},
            lambda: {"smartstock_acceptance_signoff":
                     {"enabled": False,
                      "approvers": ["a", "b"]}},
            lambda: {"smartstock_acceptance_signoff":
                     {"enabled": True, "approvers": ["a", "b"],
                      "extra": 1}},
        ):
            packet = self.build(config=config)
            self.assertEqual(
                self.code(lambda: packet.review(evidence())),
                "acceptance_signoff_not_enabled",
            )

    def test_unknown_and_duplicate_approver_refused(self):
        packet = self.build()
        packet.review(evidence())
        self.assertEqual(
            self.code(lambda: packet.approve("stranger")),
            "acceptance_signoff_approver_unknown",
        )
        packet.approve("ops")
        self.assertEqual(
            self.code(lambda: packet.approve("ops")),
            "acceptance_signoff_already_approved",
        )
        self.assertEqual(self.decisions, [])

    def test_approve_before_review_refused(self):
        packet = self.build()
        self.assertEqual(
            self.code(lambda: packet.approve("ops")),
            "acceptance_signoff_evidence_required",
        )

    def test_review_exactly_once(self):
        packet = self.build()
        packet.review(evidence())
        self.assertEqual(
            self.code(lambda: packet.review(evidence())),
            "acceptance_signoff_already_reviewed",
        )

    def test_reject_is_terminal_and_recorded(self):
        packet = self.build()
        packet.review(evidence())
        packet.approve("ops")
        result = packet.reject("finance")
        self.assertEqual(result["state"], "rejected")
        self.assertEqual(self.decisions[0]["outcome"], "rejected")
        self.assertEqual(
            self.code(lambda: packet.approve("finance")),
            "acceptance_signoff_already_decided",
        )

    def test_record_failure_retryable_not_reported_decided(self):
        attempts = []

        def flaky(record):
            attempts.append(record)
            if len(attempts) == 1:
                raise RuntimeError("secret detail")

        packet = self.build(record=flaky)
        packet.review(evidence())
        packet.approve("ops")
        self.assertEqual(
            self.code(lambda: packet.approve("finance")),
            "acceptance_signoff_record_failed",
        )
        self.assertEqual(packet.status()["decisions_recorded"], 0)
        result = packet.approve("finance")
        self.assertEqual(result["state"], "approved")
        self.assertEqual(result["decisions_recorded"], 1)
        self.assertEqual(len(attempts), 2)

    def test_digest_binds_to_evidence(self):
        digests = []
        for duration in (100, 200):
            packet = self.build(record=digests.append)
            packet.review(evidence(duration_ms=duration))
            packet.approve("ops")
            packet.approve("finance")
        self.assertNotEqual(
            digests[0]["evidence_digest"],
            digests[1]["evidence_digest"],
        )

    def test_status_never_leaks_ids_or_evidence(self):
        packet = self.build()
        packet.review(evidence())
        packet.approve("ops")
        status = packet.status()
        self.assertNotIn("ops", str(status))
        self.assertNotIn("evidence_digest", status)

    def test_construction_validates_callables(self):
        self.assertEqual(
            self.code(lambda: build_acceptance_signoff(
                None, enabled())),
            "acceptance_signoff_not_configured",
        )

    def test_config_reread_fresh(self):
        state = {"approvers": ["ops", "finance"]}
        config = lambda: {"smartstock_acceptance_signoff": {
            "enabled": True, "approvers": state["approvers"]}}
        packet = self.build(config=config)
        packet.review(evidence())
        state["approvers"] = ["ops", "owner"]
        self.assertEqual(
            self.code(lambda: packet.approve("finance")),
            "acceptance_signoff_approver_unknown",
        )


if __name__ == "__main__":
    unittest.main()
