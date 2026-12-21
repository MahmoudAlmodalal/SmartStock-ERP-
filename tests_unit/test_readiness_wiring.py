import os
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.readiness_wiring import (  # noqa: E402
    DeploymentReadiness, ReadinessError)


def config(**section):
    base = {"enabled": True,
            "required_checks": ["preflight", "health", "evidence"]}
    base.update(section)
    return {"smartstock_readiness": base}


def ok_providers():
    return {
        "preflight": lambda: {"ready": True, "missing": []},
        "health": lambda: {"status": "ok"},
        "evidence": lambda: {"persisted_count": 1},
    }


class ReadinessTests(unittest.TestCase):
    def test_all_green_ready_for_human_review_only(self):
        gate = DeploymentReadiness(lambda: config(), ok_providers())
        result = gate.check()
        self.assertTrue(result["ready_for_human_review"])
        self.assertEqual(result["passed"],
                         ["preflight", "health", "evidence"])
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])

    def test_not_configured_refused(self):
        gate = DeploymentReadiness(lambda: {}, ok_providers())
        with self.assertRaises(ReadinessError) as ctx:
            gate.check()
        self.assertEqual(ctx.exception.code,
                         "readiness_not_configured")

    def test_unknown_check_and_key_refused(self):
        for section in ({"required_checks": ["launch"]},
                        {"required_checks": ["preflight", "preflight"]},
                        {"required_checks": []},
                        {"surprise": True}):
            gate = DeploymentReadiness(
                lambda s=section: config(**s), ok_providers())
            with self.assertRaises(ReadinessError):
                gate.check()

    def test_missing_provider_not_ready(self):
        providers = ok_providers()
        del providers["evidence"]
        result = DeploymentReadiness(
            lambda: config(), providers).check()
        self.assertFalse(result["ready_for_human_review"])
        self.assertEqual(result["missing_providers"], ["evidence"])

    def test_provider_failure_generic_not_ready(self):
        def boom():
            raise RuntimeError("secret path /srv/x")
        providers = ok_providers()
        providers["health"] = boom
        result = DeploymentReadiness(
            lambda: config(), providers).check()
        self.assertFalse(result["ready_for_human_review"])
        self.assertEqual(result["failed"], ["health"])
        self.assertNotIn("secret", repr(result))

    def test_strict_result_shapes(self):
        providers = {
            "preflight": lambda: {"ready": 1},
            "health": lambda: {"status": "degraded"},
            "evidence": lambda: {"persisted_count": 0},
        }
        result = DeploymentReadiness(
            lambda: config(), providers).check()
        self.assertFalse(result["ready_for_human_review"])
        self.assertEqual(result["failed"],
                         ["preflight", "health", "evidence"])

    def test_health_healthy_flag_and_evidence_ready_flag(self):
        providers = {
            "preflight": lambda: {"ready": True},
            "health": lambda: {"healthy": True},
            "evidence": lambda: {"ready": True},
        }
        result = DeploymentReadiness(
            lambda: config(), providers).check()
        self.assertTrue(result["ready_for_human_review"])

    def test_candidate_revision_mismatch_fails(self):
        providers = ok_providers()
        providers["evidence"] = lambda: {
            "persisted_count": 2, "candidate_revision": "abc1234"}
        gate = DeploymentReadiness(
            lambda: config(candidate_revision="43b6f10"), providers)
        result = gate.check()
        self.assertFalse(result["ready_for_human_review"])
        self.assertEqual(result["failed"], ["evidence"])
        self.assertEqual(result["candidate_revision"], "43b6f10")

    def test_bad_revision_and_providers_refused(self):
        gate = DeploymentReadiness(
            lambda: config(candidate_revision="not hex!"),
            ok_providers())
        with self.assertRaises(ReadinessError):
            gate.check()
        with self.assertRaises(ReadinessError):
            DeploymentReadiness(lambda: config(),
                                {"launch": lambda: {}})
        with self.assertRaises(ReadinessError):
            DeploymentReadiness("nope", ok_providers())

    def test_loader_failure_and_status_counts(self):
        def boom():
            raise RuntimeError("nope")
        gate = DeploymentReadiness(boom, ok_providers())
        with self.assertRaises(ReadinessError) as ctx:
            gate.check()
        self.assertEqual(ctx.exception.code,
                         "readiness_config_unavailable")
        status = gate.status()
        self.assertEqual(status["counts"]["not_ready"], 1)
        self.assertEqual(status["provider_count"], 3)
        self.assertFalse(status["launch_authorised"])


if __name__ == "__main__":
    unittest.main()
