import io
import json
import unittest

from smartstock.acceptance_cli_host_wiring import (
    AcceptanceCliHost,
    AcceptanceCliHostError,
    build_acceptance_cli_host,
    run_cli,
)
from smartstock.acceptance_config_wiring import REQUIRED_SECTIONS


class FakeEnablement:
    def __init__(self, state="not_enabled", missing=(), ready=False):
        self._state = state
        self._missing = list(missing)
        self._ready = ready
        self.calls = []
        self.mutating_calls = 0

    def check(self):
        self.calls.append("check")
        return {
            "ok": not self._missing,
            "missing": list(self._missing),
            "malformed": [],
            "secret_value": "hunter2",
        }

    def status(self):
        self.calls.append("status")
        return {"state": self._state, "enables": 0,
                "token": "hunter2"}

    def require_ready_for_rehearsal(self):
        self.calls.append("gate")
        return {"ok": self._ready}

    def enable(self, router):
        self.mutating_calls += 1

    def uninstall(self):
        self.mutating_calls += 1

    def handle(self, method="GET", actor=None):
        self.mutating_calls += 1


def make_host(enablement=None, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    host = AcceptanceCliHost(
        enablement if enablement is not None else FakeEnablement(),
        stdout=out, stderr=err, **kwargs
    )
    return host, out, err


class AcceptanceCliHostTest(unittest.TestCase):
    def test_construction_calls_nothing_on_enablement(self):
        enablement = FakeEnablement()
        host, _, _ = make_host(enablement)
        self.assertEqual(enablement.calls, [])
        self.assertEqual(enablement.mutating_calls, 0)
        self.assertIs(host.enablement, enablement)
        self.assertEqual(host.status(), {
            "runs": 0, "last_exit_code": None,
            "launch_authorised": False,
            "human_acceptance_required": True,
        })

    def test_rejects_unusable_enablement_clock_and_writers(self):
        for bad in (None, object(), "enablement"):
            with self.assertRaises(AcceptanceCliHostError) as ctx:
                AcceptanceCliHost(bad)
            self.assertEqual(
                ctx.exception.code,
                "acceptance_cli_host_not_configured")
        with self.assertRaises(AcceptanceCliHostError):
            make_host(clock="not-callable")
        with self.assertRaises(AcceptanceCliHostError):
            AcceptanceCliHost(FakeEnablement(), stdout=object())

    def test_not_enabled_text_report_exit_3_no_mutation(self):
        enablement = FakeEnablement()
        host, out, err = make_host(enablement)
        self.assertEqual(host.run(), 3)
        text = out.getvalue()
        self.assertIn("verdict: not_enabled", text)
        self.assertIn("launch_authorised: false", text)
        self.assertNotIn("hunter2", text)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(enablement.mutating_calls, 0)
        self.assertEqual(host.status()["runs"], 1)
        self.assertEqual(host.status()["last_exit_code"], 3)

    def test_config_incomplete_json_names_only_exit_2(self):
        enablement = FakeEnablement(missing=[REQUIRED_SECTIONS[0]])
        host, out, _ = make_host(enablement)
        self.assertEqual(host.run(["--json"]), 2)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["verdict"], "config_incomplete")
        self.assertEqual(
            parsed["check"]["missing"], [REQUIRED_SECTIONS[0]])
        self.assertNotIn("hunter2", out.getvalue())
        self.assertIs(parsed["launch_authorised"], False)

    def test_ready_exit_zero_still_no_launch(self):
        enablement = FakeEnablement(state="enabled", ready=True)
        host, out, _ = make_host(enablement)
        self.assertEqual(host.run(["--text"]), 0)
        self.assertIn(
            "verdict: ready_for_human_acceptance", out.getvalue())
        self.assertIn("launch_authorised: false", out.getvalue())
        self.assertEqual(enablement.mutating_calls, 0)

    def test_usage_error_never_touches_enablement(self):
        enablement = FakeEnablement()
        host, out, err = make_host(enablement)
        self.assertEqual(host.run(["--enable", "now"]), 64)
        self.assertEqual(enablement.calls, [])
        self.assertIn("usage:", err.getvalue())
        self.assertNotIn("--enable", err.getvalue())
        self.assertEqual(host.status()["last_exit_code"], 64)

    def test_help_never_touches_enablement(self):
        enablement = FakeEnablement()
        host, out, _ = make_host(enablement)
        self.assertEqual(host.run(["--help"]), 0)
        self.assertEqual(enablement.calls, [])
        self.assertIn("never enables", out.getvalue())

    def test_clock_is_passed_through_and_sanitised(self):
        host, out, _ = make_host(
            clock=lambda: "2026-12-23T19:03:00+02:00")
        self.assertEqual(host.run(["--json"]), 3)
        self.assertEqual(
            json.loads(out.getvalue())["generated_at"],
            "2026-12-23T19:03:00+02:00")
        host, out, _ = make_host(clock=lambda: "bad\nclock")
        host.run(["--json"])
        self.assertIsNone(json.loads(out.getvalue())["generated_at"])

    def test_repeated_runs_count_and_report_fresh_state(self):
        enablement = FakeEnablement()
        host, out, _ = make_host(enablement)
        self.assertEqual(host.run(), 3)
        enablement._state = "enabled"
        enablement._ready = True
        self.assertEqual(host.run(), 0)
        self.assertEqual(host.status()["runs"], 2)
        self.assertEqual(host.status()["last_exit_code"], 0)

    def test_run_cli_without_enablement_fails_closed(self):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(
            run_cli(["--json"], stdout=out, stderr=err), 5)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("verdict: check_unavailable", err.getvalue())
        self.assertNotIn("--json", err.getvalue())

    def test_run_cli_with_unusable_enablement_fails_closed(self):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(
            run_cli(enablement=object(), stdout=out, stderr=err), 5)
        self.assertIn("check_unavailable", err.getvalue())
        self.assertIn("launch_authorised: false", err.getvalue())

    def test_run_cli_with_enablement_reports(self):
        enablement = FakeEnablement()
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(
            run_cli([], enablement=enablement,
                    stdout=out, stderr=err), 3)
        self.assertIn("verdict: not_enabled", out.getvalue())
        self.assertEqual(enablement.mutating_calls, 0)

    def test_build_host_binds_real_enablement_without_enabling(self):
        class Entrypoint:
            def install(self, app):
                raise AssertionError("must not install")

            def uninstall(self):
                raise AssertionError("must not uninstall")

            def status(self):
                return {}

        class Probe:
            def probe(self):
                raise AssertionError("must not probe")

        registered = []
        out, err = io.StringIO(), io.StringIO()
        host = build_acceptance_cli_host(
            Entrypoint(), Probe(),
            lambda *a: registered.append(a),
            lambda: None,
            lambda: {},
            stdout=out, stderr=err,
        )
        self.assertEqual(registered, [])
        self.assertEqual(host.enablement.status()["state"],
                         "not_enabled")
        # Empty config: every required section missing, by name.
        self.assertEqual(host.run(["--json"]), 2)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["verdict"], "config_incomplete")
        self.assertEqual(
            parsed["check"]["missing"], list(REQUIRED_SECTIONS))
        self.assertEqual(registered, [])
        self.assertIs(parsed["launch_authorised"], False)

    def test_build_host_rejects_unusable_primitives(self):
        with self.assertRaises(AcceptanceCliHostError) as ctx:
            build_acceptance_cli_host(
                object(), object(), None, None, None)
        self.assertEqual(
            ctx.exception.code, "acceptance_cli_host_not_configured")


if __name__ == "__main__":
    unittest.main()
