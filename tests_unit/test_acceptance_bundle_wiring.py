import copy
import hashlib
import json
import unittest

from smartstock.acceptance_bundle_wiring import (
    AcceptanceBundleError,
    build_acceptance_bundle,
    verify_acceptance_bundle,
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


def digest(value):
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def decision(ev=None, **extra):
    record = {
        "kind": "acceptance_signoff",
        "outcome": "approved",
        "evidence_digest": digest(ev or evidence()),
        "approvals": 2,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }
    record.update(extra)
    return record


def enabled():
    return lambda: {
        "smartstock_acceptance_bundle": {"enabled": True}
    }


class AcceptanceBundleTests(unittest.TestCase):
    def build(self, config=None, record=None):
        self.bundles = []
        return build_acceptance_bundle(
            record or self.bundles.append,
            config or enabled(),
        )

    def code(self, fn):
        with self.assertRaises(AcceptanceBundleError) as ctx:
            fn()
        return ctx.exception.code

    def test_seal_records_one_verifiable_bundle(self):
        sealer = self.build()
        status = sealer.seal(evidence(), decision())
        self.assertEqual(status["state"], "sealed")
        self.assertEqual(status["outcome"], "approved")
        self.assertEqual(status["bundles_recorded"], 1)
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])
        self.assertEqual(len(self.bundles), 1)
        bundle = self.bundles[0]
        self.assertEqual(
            bundle["kind"], "acceptance_evidence_bundle"
        )
        result = verify_acceptance_bundle(bundle)
        self.assertTrue(result["valid"])
        self.assertEqual(result["outcome"], "approved")
        self.assertEqual(result["approvals"], 2)
        self.assertFalse(result["launch_authorised"])

    def test_status_never_returns_content_or_digests(self):
        sealer = self.build()
        status = sealer.seal(evidence(), decision())
        text = json.dumps(status)
        self.assertNotIn("evidence_digest", text)
        self.assertNotIn("bundle_digest", text)
        self.assertNotIn("duration_ms", text)

    def test_disabled_config_refuses_before_recording(self):
        for config in (
            lambda: {},
            lambda: {"smartstock_acceptance_bundle": {}},
            lambda: {
                "smartstock_acceptance_bundle": {
                    "enabled": True, "extra": 1,
                }
            },
            lambda: {
                "smartstock_acceptance_bundle": {
                    "enabled": False,
                }
            },
        ):
            sealer = self.build(config=config)
            self.assertEqual(
                self.code(
                    lambda: sealer.seal(evidence(), decision())
                ),
                "acceptance_bundle_not_enabled",
            )
            self.assertEqual(self.bundles, [])
            self.assertEqual(
                sealer.status()["state"], "awaiting_pair"
            )

    def test_raising_config_loader_is_not_configured(self):
        def boom():
            raise RuntimeError("secret detail")

        sealer = self.build(config=boom)
        self.assertEqual(
            self.code(
                lambda: sealer.seal(evidence(), decision())
            ),
            "acceptance_bundle_not_configured",
        )

    def test_failed_or_tampered_evidence_refused(self):
        sealer = self.build()
        for ev in (
            evidence(outcome="failed"),
            evidence(failed_phase="health"),
            evidence(duration_ms=True),
            evidence(duration_ms=3_600_001),
            evidence(launch_authorised=True),
            evidence(extra=1),
            "not-a-dict",
        ):
            self.assertEqual(
                self.code(
                    lambda ev=ev: sealer.seal(
                        ev, decision(ev if isinstance(
                            ev, dict) else evidence())
                    )
                ),
                "acceptance_bundle_pair_invalid",
            )
        self.assertEqual(self.bundles, [])

    def test_decision_for_other_evidence_refused(self):
        sealer = self.build()
        other = evidence(duration_ms=999)
        self.assertEqual(
            self.code(
                lambda: sealer.seal(evidence(), decision(other))
            ),
            "acceptance_bundle_pair_invalid",
        )
        self.assertEqual(self.bundles, [])

    def test_approved_needs_two_approvals(self):
        sealer = self.build()
        self.assertEqual(
            self.code(
                lambda: sealer.seal(
                    evidence(), decision(approvals=1)
                )
            ),
            "acceptance_bundle_pair_invalid",
        )

    def test_rejected_decision_seals_with_any_count(self):
        sealer = self.build()
        status = sealer.seal(
            evidence(),
            decision(outcome="rejected", approvals=0),
        )
        self.assertEqual(status["outcome"], "rejected")
        result = verify_acceptance_bundle(self.bundles[0])
        self.assertEqual(result["outcome"], "rejected")
        self.assertFalse(result["launch_authorised"])

    def test_identical_reseal_is_replay_not_second_record(self):
        sealer = self.build()
        sealer.seal(evidence(), decision())
        status = sealer.seal(evidence(), decision())
        self.assertEqual(status["bundles_recorded"], 1)
        self.assertEqual(len(self.bundles), 1)

    def test_different_pair_after_seal_conflicts(self):
        sealer = self.build()
        sealer.seal(evidence(), decision())
        other = evidence(duration_ms=999)
        self.assertEqual(
            self.code(
                lambda: sealer.seal(other, decision(other))
            ),
            "acceptance_bundle_already_sealed",
        )
        self.assertEqual(len(self.bundles), 1)

    def test_record_failure_retries_same_bundle(self):
        attempts = []

        def flaky(bundle):
            attempts.append(bundle)
            if len(attempts) == 1:
                raise RuntimeError("disk gone")

        sealer = self.build(record=flaky)
        self.assertEqual(
            self.code(
                lambda: sealer.seal(evidence(), decision())
            ),
            "acceptance_bundle_record_failed",
        )
        status = sealer.status()
        self.assertTrue(status["record_pending"])
        self.assertEqual(status["bundles_recorded"], 0)
        status = sealer.seal(evidence(), decision())
        self.assertEqual(status["bundles_recorded"], 1)
        self.assertFalse(status["record_pending"])
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], attempts[1])

    def test_verify_rejects_any_tampering(self):
        sealer = self.build()
        sealer.seal(evidence(), decision())
        bundle = self.bundles[0]
        for mutate in (
            lambda b: b["evidence"].update(duration_ms=1),
            lambda b: b["decision"].update(approvals=3),
            lambda b: b.update(bundle_digest="0" * 64),
            lambda b: b.update(version=2),
            lambda b: b.update(version=True),
            lambda b: b.update(launch_authorised=True),
            lambda b: b.update(extra=1),
            lambda b: b.pop("decision"),
        ):
            tampered = copy.deepcopy(bundle)
            mutate(tampered)
            self.assertEqual(
                self.code(
                    lambda t=tampered: verify_acceptance_bundle(t)
                ),
                "acceptance_bundle_invalid",
            )

    def test_sealed_bundle_is_detached_from_inputs(self):
        sealer = self.build()
        ev, dec = evidence(), decision()
        sealer.seal(ev, dec)
        ev["duration_ms"] = 1
        dec["approvals"] = 99
        result = verify_acceptance_bundle(self.bundles[0])
        self.assertTrue(result["valid"])
        self.assertEqual(result["approvals"], 2)

    def test_build_requires_callables(self):
        self.assertEqual(
            self.code(
                lambda: build_acceptance_bundle(None, enabled())
            ),
            "acceptance_bundle_not_configured",
        )
        self.assertEqual(
            self.code(
                lambda: build_acceptance_bundle(
                    lambda bundle: None, None
                )
            ),
            "acceptance_bundle_not_configured",
        )


if __name__ == "__main__":
    unittest.main()
