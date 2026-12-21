import unittest

from smartstock.runbook_wiring import OperatorRunbook, RunbookError

REV = "65760cf68504876f67bd4677afec30c135f31b0c"


def config(**over):
    cfg = {"enabled": True, "steps": ["preflight", "readiness", "host_check"],
           "candidate_revision": REV}
    cfg.update(over)
    return {"smartstock_runbook": cfg}


def ok(**extra):
    return lambda: {"ok": True, **extra}


def providers(**over):
    base = {"preflight": ok(), "readiness": ok(), "host_check": ok()}
    base.update(over)
    return base


class RunbookWiringTests(unittest.TestCase):
    def test_all_steps_pass_never_authorises_launch(self):
        result = OperatorRunbook(config(), providers()).run()
        self.assertEqual(result["outcome"], "passed")
        self.assertEqual(result["passed_count"], 3)
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])

    def test_default_off_and_missing_config_refused(self):
        for cfg in (None, {}, {"smartstock_runbook": {"enabled": False,
                    "steps": ["preflight"]}}):
            with self.assertRaises(RunbookError):
                OperatorRunbook(cfg, providers())

    def test_unknown_config_key_refused(self):
        with self.assertRaises(RunbookError):
            OperatorRunbook(config(extra=True), providers())

    def test_reordered_or_unknown_steps_refused(self):
        for steps in (["readiness", "preflight"], ["preflight", "deploy"],
                      ["readiness"], ["preflight", "preflight"], []):
            with self.assertRaises(RunbookError):
                OperatorRunbook(config(steps=steps), providers())

    def test_missing_provider_refused(self):
        with self.assertRaises(RunbookError):
            OperatorRunbook(config(), {"preflight": ok()})

    def test_first_failure_stops_later_steps(self):
        called = []
        result = OperatorRunbook(config(), providers(
            readiness=lambda: {"ok": False, "code": "not_ready"},
            host_check=lambda: called.append(1) or {"ok": True},
        )).run()
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["failed_at"], "readiness")
        self.assertEqual(result["steps"][2]["state"], "skipped")
        self.assertEqual(called, [])

    def test_provider_exception_is_generic(self):
        def boom():
            raise RuntimeError("/secret/path token=abc")
        result = OperatorRunbook(config(), providers(preflight=boom)).run()
        self.assertEqual(result["steps"][0]["code"], "provider_error")
        self.assertNotIn("secret", str(result))

    def test_malformed_provider_result_fails_closed(self):
        for bad in (None, {}, {"ok": "yes"}, {"ok": 1}):
            result = OperatorRunbook(
                config(), providers(preflight=lambda b=bad: b)).run()
            self.assertEqual(result["outcome"], "failed")

    def test_other_candidate_evidence_fails(self):
        result = OperatorRunbook(config(), providers(
            readiness=ok(candidate_revision="0" * 40))).run()
        self.assertEqual(result["failed_at"], "readiness")
        self.assertEqual(result["steps"][1]["code"], "candidate_mismatch")

    def test_bad_revision_and_status_counts_only(self):
        with self.assertRaises(RunbookError):
            OperatorRunbook(config(candidate_revision="main; rm"), providers())
        book = OperatorRunbook(config(), providers())
        book.run()
        status = book.status()
        self.assertEqual(status["runs"], 1)
        self.assertEqual(status["last_outcome"], "passed")
        self.assertNotIn(REV, str(status))


if __name__ == "__main__":
    unittest.main()
