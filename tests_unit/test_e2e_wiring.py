"""E2E evidence harness wiring: fail-closed enablement/environment/
revision gates, sequential injected dispatch, redacted fingerprints,
and counts-only run summaries. Human acceptance always required."""

import unittest

import conftest  # noqa: F401

from smartstock import e2e_wiring as wiring

ENABLED = {"smartstock_e2e_enabled": True}
REVISION = "aa733401f493d8067fc6ad3fe0b8ecaea681ad2d"
SCENARIO = {"id": "E2E-001", "steps": [
    {"endpoint": "catalog_preview", "payload": {"sku": "A-1"}},
    {"endpoint": "sales_preview", "payload": {"qty": 2}},
]}


def ok_dispatch(endpoint, payload, key):
    return {"ok": True, "endpoint": endpoint, "key": key}


class ValidateTests(unittest.TestCase):
    def test_valid_scenario_normalised_and_copied(self):
        scenario = wiring.validate_scenario(SCENARIO)
        scenario["steps"][0]["payload"]["sku"] = "changed"
        self.assertEqual(SCENARIO["steps"][0]["payload"]["sku"], "A-1")

    def test_bad_id_refused(self):
        with self.assertRaises(wiring.E2EWiringError):
            wiring.validate_scenario({"id": "checkout", "steps": [
                {"endpoint": "x"}]})

    def test_empty_steps_refused(self):
        with self.assertRaises(wiring.E2EWiringError):
            wiring.validate_scenario({"id": "E2E-001", "steps": []})

    def test_step_limit_refused(self):
        steps = [{"endpoint": "x"}] * (wiring.MAX_STEPS + 1)
        with self.assertRaises(wiring.E2EWiringError):
            wiring.validate_scenario({"id": "E2E-001", "steps": steps})

    def test_non_dict_payload_refused(self):
        with self.assertRaises(wiring.E2EWiringError):
            wiring.validate_scenario({"id": "E2E-001", "steps": [
                {"endpoint": "x", "payload": [1]}]})

    def test_duplicate_registry_ids_refused(self):
        with self.assertRaises(wiring.E2EWiringError):
            wiring.build_registry([SCENARIO, SCENARIO])


class RunTests(unittest.TestCase):
    def run_it(self, dispatch=ok_dispatch, config=ENABLED,
               environment="rehearsal", revision=REVISION,
               scenario=SCENARIO):
        return wiring.run_scenario(scenario, dispatch, config,
                                   environment, revision)

    def test_disabled_by_default(self):
        with self.assertRaises(wiring.E2EWiringError):
            self.run_it(config={})
        with self.assertRaises(wiring.E2EWiringError):
            self.run_it(config={"smartstock_e2e_enabled": "yes"})

    def test_production_refused(self):
        with self.assertRaises(wiring.E2EWiringError):
            self.run_it(environment="production")

    def test_revision_required(self):
        with self.assertRaises(wiring.E2EWiringError):
            self.run_it(revision="")

    def test_passing_run_evidence_record(self):
        record = self.run_it()
        self.assertTrue(record["passed"])
        self.assertEqual([s["status"] for s in record["steps"]],
                         ["passed", "passed"])
        self.assertTrue(record["human_acceptance_required"])
        self.assertEqual(len(record["fingerprint"]), 64)

    def test_idempotency_keys_bound_to_revision_and_step(self):
        keys = []
        self.run_it(dispatch=lambda e, p, k: keys.append(k) or {"ok": True})
        self.assertEqual(keys, ["E2E-001:%s:0" % REVISION,
                                "E2E-001:%s:1" % REVISION])

    def test_failure_stops_and_skips_rest(self):
        record = self.run_it(
            dispatch=lambda e, p, k: {"ok": False, "error": "no_stock"})
        self.assertFalse(record["passed"])
        self.assertEqual(record["steps"][0]["error"], "no_stock")
        self.assertEqual(record["steps"][1]["status"], "skipped")

    def test_handler_exception_not_leaked(self):
        def boom(endpoint, payload, key):
            raise RuntimeError("db password hunter2")
        record = self.run_it(dispatch=boom)
        self.assertFalse(record["passed"])
        self.assertEqual(record["steps"][0]["error"], "step_failed")
        self.assertNotIn("hunter2", str(record))

    def test_secrets_redacted_in_record(self):
        scenario = {"id": "E2E-002", "steps": [
            {"endpoint": "x", "payload": {"api_token": "s3cr3t",
                                          "nested": {"password": "pw"}}}]}
        record = self.run_it(scenario=scenario)
        self.assertNotIn("s3cr3t", str(record))
        self.assertNotIn("pw", str(record["payloads"]))

    def test_dispatch_cannot_mutate_scenario_payload(self):
        def mutate(endpoint, payload, key):
            payload["sku"] = "mutated"
            return {"ok": True}
        self.run_it(dispatch=mutate)
        self.assertEqual(SCENARIO["steps"][0]["payload"]["sku"], "A-1")


class SummaryTests(unittest.TestCase):
    def record(self, sid, passed=True):
        return {"scenario_id": sid, "passed": passed}

    def test_all_passed(self):
        summary = wiring.summarise_runs(
            [self.record("E2E-001"), self.record("E2E-002")],
            ["E2E-001", "E2E-002"])
        self.assertTrue(summary["all_passed"])
        self.assertTrue(summary["human_acceptance_required"])

    def test_missing_and_failed_block_all_passed(self):
        summary = wiring.summarise_runs(
            [self.record("E2E-001", passed=False)],
            ["E2E-001", "E2E-002"])
        self.assertFalse(summary["all_passed"])
        self.assertEqual(summary["missing"], ["E2E-002"])
        self.assertEqual(summary["failed"], ["E2E-001"])

    def test_duplicates_block_all_passed(self):
        summary = wiring.summarise_runs(
            [self.record("E2E-001"), self.record("E2E-001")], ["E2E-001"])
        self.assertFalse(summary["all_passed"])
        self.assertEqual(summary["duplicates"], ["E2E-001"])

    def test_empty_expected_never_all_passed(self):
        self.assertFalse(wiring.summarise_runs([], [])["all_passed"])


if __name__ == "__main__":
    unittest.main()
