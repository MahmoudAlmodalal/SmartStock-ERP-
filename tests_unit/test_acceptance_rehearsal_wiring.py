import unittest

from smartstock.acceptance_rehearsal_wiring import (
    AcceptanceRehearsalError,
    build_acceptance_rehearsal,
)


class FakeRuntime:
    def __init__(self, fail=None, health_state="ready"):
        self.fail = fail
        self.health_state = health_state
        self.calls = []

    def _maybe_fail(self, phase):
        self.calls.append(phase)
        if self.fail == phase:
            raise RuntimeError("secret detail")

    def require_ready_for_rehearsal(self):
        self._maybe_fail("readiness")
        return {"ready": True}

    def start(self, router):
        self._maybe_fail("start")
        return {"state": "started"}

    def handle(self, method="GET", actor=None):
        self._maybe_fail("health")
        return {"state": self.health_state}

    def stop(self):
        self._maybe_fail("stop")
        return {"state": "stopped"}

    def status(self):
        return {"state": "started"}


def enabled(**extra):
    section = {"enabled": True}
    section.update(extra)
    return lambda: {"smartstock_acceptance_rehearsal": section}


class AcceptanceRehearsalTests(unittest.TestCase):
    def build(self, runtime=None, config=None, clock=None,
              record=None):
        self.evidence = []
        return build_acceptance_rehearsal(
            runtime or FakeRuntime(),
            record or self.evidence.append,
            config or enabled(),
            clock=clock,
        )

    def test_pass_records_evidence_never_authorises_launch(self):
        runtime = FakeRuntime()
        rehearsal = self.build(runtime)
        result = rehearsal.run(object())
        self.assertEqual(result["outcome"], "passed")
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])
        self.assertEqual(
            runtime.calls,
            ["readiness", "start", "health", "stop"],
        )
        self.assertEqual(len(self.evidence), 1)
        self.assertEqual(self.evidence[0], result)
        self.assertEqual(rehearsal.status()["state"], "passed")

    def test_disabled_config_refuses_before_touching_runtime(self):
        for config in (
            lambda: {},
            lambda: {"smartstock_acceptance_rehearsal":
                     {"enabled": False}},
            lambda: {"smartstock_acceptance_rehearsal":
                     {"enabled": True, "extra": 1}},
            enabled(max_duration_seconds=0),
            enabled(max_duration_seconds=3601),
            enabled(max_duration_seconds=True),
        ):
            runtime = FakeRuntime()
            rehearsal = self.build(runtime, config=config)
            with self.assertRaises(AcceptanceRehearsalError):
                rehearsal.run(object())
            self.assertEqual(runtime.calls, [])
            self.assertEqual(self.evidence, [])

    def test_config_loader_failure_is_coded(self):
        def boom():
            raise RuntimeError("secret")
        rehearsal = self.build(config=boom)
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_rehearsal_not_configured",
        )

    def test_readiness_failure_never_starts_but_records(self):
        runtime = FakeRuntime(fail="readiness")
        rehearsal = self.build(runtime)
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(ctx.exception.phase, "readiness")
        self.assertEqual(runtime.calls, ["readiness"])
        self.assertEqual(self.evidence[0]["outcome"], "failed")
        self.assertNotIn("secret", str(self.evidence))

    def test_start_failure_does_not_stop_unstarted_runtime(self):
        runtime = FakeRuntime(fail="start")
        rehearsal = self.build(runtime)
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(ctx.exception.phase, "start")
        self.assertEqual(runtime.calls, ["readiness", "start"])

    def test_unhealthy_still_stops_and_fails(self):
        runtime = FakeRuntime(health_state="degraded")
        rehearsal = self.build(runtime)
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(ctx.exception.phase, "health")
        self.assertEqual(runtime.calls[-1], "stop")
        self.assertEqual(
            self.evidence[0]["failed_phase"], "health"
        )

    def test_failed_stop_fails_otherwise_passed_rehearsal(self):
        runtime = FakeRuntime(fail="stop")
        rehearsal = self.build(runtime)
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(ctx.exception.phase, "stop")
        self.assertEqual(self.evidence[0]["outcome"], "failed")

    def test_over_budget_fails_after_clean_stop(self):
        ticks = iter([0.0, 11.0])
        rehearsal = self.build(
            config=enabled(max_duration_seconds=10),
            clock=lambda: next(ticks),
        )
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(ctx.exception.phase, "duration")
        self.assertEqual(self.evidence[0]["duration_ms"], 11000)

    def test_evidence_failure_never_reports_passed(self):
        def bad_record(_evidence):
            raise RuntimeError("secret")
        rehearsal = self.build(record=bad_record)
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_rehearsal_evidence_failed",
        )
        self.assertEqual(
            rehearsal.status()["evidence_failures"], 1
        )

    def test_exactly_once_terminal(self):
        rehearsal = self.build()
        rehearsal.run(object())
        with self.assertRaises(AcceptanceRehearsalError) as ctx:
            rehearsal.run(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_rehearsal_already_run",
        )
        self.assertEqual(len(self.evidence), 1)

    def test_router_required_and_bad_shapes_refused(self):
        rehearsal = self.build()
        with self.assertRaises(AcceptanceRehearsalError):
            rehearsal.run(None)
        with self.assertRaises(AcceptanceRehearsalError):
            build_acceptance_rehearsal(
                object(), lambda e: None, enabled()
            )
        with self.assertRaises(AcceptanceRehearsalError):
            build_acceptance_rehearsal(
                FakeRuntime(), None, enabled()
            )

    def test_status_counts_only(self):
        rehearsal = self.build()
        rehearsal.run(object())
        status = rehearsal.status()
        self.assertEqual(status["runs"], 1)
        self.assertEqual(status["evidence_recorded"], 1)
        self.assertFalse(status["launch_authorised"])


if __name__ == "__main__":
    unittest.main()
