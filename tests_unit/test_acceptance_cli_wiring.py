import io
import json
import unittest

from smartstock.acceptance_cli_wiring import (
    AcceptanceCliError,
    AcceptanceOperatorCli,
    main,
)
from smartstock.acceptance_config_wiring import REQUIRED_SECTIONS
from smartstock.acceptance_operator_wiring import (
    AcceptanceOperatorReport,
)


def report(verdict="not_enabled", **extra):
    base = {
        "verdict": verdict,
        "exit_code": 999,
        "generated_at": "2026-12-23T18:03:00+02:00",
        "check": {"available": True, "ok": True,
                  "missing": [], "malformed": []},
        "status": {"state": "not_enabled",
                   "bootstrap_state": "not_bootstrapped",
                   "checks": 1, "enables": 0},
        "rehearsal_ready": False,
        "next_actions": ["call_enable_from_deployed_host"],
        "reports": 1,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }
    base.update(extra)
    return base


class Source:
    def __init__(self, value=None, exc=None):
        self._value = value
        self._exc = exc
        self.calls = 0
        self.mutating_calls = 0

    def report(self):
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        return self._value

    def enable(self, router):
        self.mutating_calls += 1

    def uninstall(self):
        self.mutating_calls += 1


class BrokenWriter:
    def write(self, text):
        raise OSError("disk secret path")


def run_cli(source, argv=None):
    out, err = io.StringIO(), io.StringIO()
    cli = AcceptanceOperatorCli(source, stdout=out, stderr=err)
    return cli.run(argv), out.getvalue(), err.getvalue(), cli


class AcceptanceCliTest(unittest.TestCase):
    def test_rejects_unusable_source_and_writers(self):
        with self.assertRaises(AcceptanceCliError) as ctx:
            AcceptanceOperatorCli(object())
        self.assertEqual(
            ctx.exception.code, "acceptance_cli_not_configured")
        with self.assertRaises(AcceptanceCliError):
            AcceptanceOperatorCli(Source(report()), stdout=object())

    def test_text_default_recomputes_exit_code(self):
        source = Source(report())
        code, out, err, cli = run_cli(source)
        self.assertEqual(code, 3)
        self.assertIn("verdict: not_enabled", out)
        self.assertIn("exit_code: 3", out)
        self.assertIn("launch_authorised: false", out)
        self.assertEqual(err, "")
        self.assertEqual(source.calls, 1)
        self.assertEqual(source.mutating_calls, 0)
        self.assertEqual(cli.status()["runs"], 1)

    def test_json_whitelists_extra_fields_and_secrets(self):
        dirty = report(
            secret="hunter2", path="/srv/secret",
            check={"available": True, "ok": False,
                   "missing": [REQUIRED_SECTIONS[0], "secret_section"],
                   "malformed": [], "value": "hunter2"},
            status={"state": "not_enabled", "checks": 2,
                    "token": "hunter2"},
            next_actions=["add_section:" + REQUIRED_SECTIONS[0],
                          "rm -rf /", "leak=hunter2"],
        )
        dirty["verdict"] = "config_incomplete"
        code, out, err, _ = run_cli(Source(dirty), ["--json"])
        self.assertEqual(code, 2)
        parsed = json.loads(out)
        self.assertEqual(parsed["exit_code"], 2)
        self.assertEqual(
            parsed["check"]["missing"], [REQUIRED_SECTIONS[0]])
        self.assertEqual(
            parsed["next_actions"],
            ["add_section:" + REQUIRED_SECTIONS[0]])
        self.assertNotIn("hunter2", out)
        self.assertNotIn("secret", out)
        self.assertEqual(err, "")

    def test_ready_report_exit_zero_still_no_launch(self):
        ready = report(
            "ready_for_human_acceptance",
            status={"state": "enabled",
                    "bootstrap_state": "bootstrapped", "enables": 1},
            rehearsal_ready=True,
            next_actions=["human_acceptance_required"],
        )
        code, out, _, _ = run_cli(Source(ready), ["--text"])
        self.assertEqual(code, 0)
        self.assertIn("human_acceptance_required: true", out)

    def test_help_never_touches_source(self):
        source = Source(report())
        for argv in (["--help"], ["-h"]):
            code, out, err, _ = run_cli(source, argv)
            self.assertEqual(code, 0)
            self.assertIn("usage:", out)
            self.assertEqual(err, "")
        self.assertEqual(source.calls, 0)

    def test_usage_errors_never_touch_source_or_echo_args(self):
        source = Source(report())
        bad = (["--json", "--text"], ["--json", "--json"],
               ["--token=hunter2"], ["--unknown"], ["json"],
               [123], "--json", 123)
        for argv in bad:
            code, out, err, _ = run_cli(source, argv)
            self.assertEqual(code, 64, argv)
            self.assertEqual(out, "")
            self.assertIn("usage:", err)
            self.assertNotIn("hunter2", err)
        self.assertEqual(source.calls, 0)

    def test_raising_source_is_generic_unavailable(self):
        source = Source(exc=RuntimeError("db password hunter2"))
        code, out, err, _ = run_cli(source, ["--json"])
        self.assertEqual(code, 5)
        self.assertEqual(out, "")
        self.assertIn("check_unavailable", err)
        self.assertNotIn("hunter2", err)

    def test_malformed_reports_fail_closed(self):
        for value in (None, [], {}, report("bogus"),
                      report(check=None),
                      report(launch_authorised=True)):
            code, out, err, _ = run_cli(Source(value), ["--json"])
            self.assertEqual(code, 5, value)
            self.assertEqual(out, "")
            self.assertIn("check_unavailable", err)

    def test_check_unavailable_verdict_keeps_exit_five(self):
        value = report(
            "check_unavailable",
            check={"available": False, "ok": False,
                   "missing": [], "malformed": []},
            next_actions=["restore_config_loader"],
        )
        code, out, err, _ = run_cli(Source(value), ["--json"])
        self.assertEqual(code, 5)
        self.assertEqual(json.loads(out)["verdict"],
                         "check_unavailable")
        self.assertEqual(err, "")

    def test_callable_source_accepted(self):
        code, out, _, _ = run_cli(lambda: report(), ["--json"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["verdict"], "not_enabled")

    def test_broken_stdout_is_unavailable_not_exception(self):
        cli = AcceptanceOperatorCli(
            Source(report()), stdout=BrokenWriter(),
            stderr=io.StringIO())
        self.assertEqual(cli.run([]), 5)

    def test_main_without_source_fails_closed(self):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(main([], stdout=out, stderr=err), 5)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("check_unavailable", err.getvalue())

    def test_main_with_source_and_bad_source(self):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(
            main(["--json"], report_source=Source(report()),
                 stdout=out, stderr=err), 3)
        self.assertEqual(json.loads(out.getvalue())["exit_code"], 3)
        self.assertEqual(
            main([], report_source=object(),
                 stdout=io.StringIO(), stderr=io.StringIO()), 5)

    def test_real_operator_report_round_trip(self):
        class Enablement:
            def check(self):
                return {"ok": True, "missing": [], "malformed": []}

            def status(self):
                return {"state": "not_enabled",
                        "bootstrap_state": "not_bootstrapped",
                        "checks": 1, "enables": 0}

            def require_ready_for_rehearsal(self):
                raise AssertionError("gate must not run")

        operator = AcceptanceOperatorReport(Enablement())
        code, out, err, _ = run_cli(operator, ["--json"])
        self.assertEqual(code, 3)
        parsed = json.loads(out)
        self.assertEqual(parsed["verdict"], "not_enabled")
        self.assertFalse(parsed["launch_authorised"])
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
