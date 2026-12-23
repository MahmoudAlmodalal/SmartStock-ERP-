import json
import unittest

from smartstock.acceptance_config_wiring import REQUIRED_SECTIONS
from smartstock.acceptance_operator_wiring import (
    AcceptanceOperatorError,
    AcceptanceOperatorReport,
    operator_exit_code,
    render_operator_report,
)


class FakeEnablement:
    def __init__(self, check=None, status=None, gate=None,
                 check_exc=None, gate_exc=None):
        self._check = check
        self._status = status
        self._gate = gate
        self._check_exc = check_exc
        self._gate_exc = gate_exc
        self.gate_calls = 0
        self.mutating_calls = 0

    def check(self):
        if self._check_exc is not None:
            raise self._check_exc
        return self._check

    def status(self):
        return self._status

    def require_ready_for_rehearsal(self):
        self.gate_calls += 1
        if self._gate_exc is not None:
            raise self._gate_exc
        return self._gate

    def enable(self, router):
        self.mutating_calls += 1

    def uninstall(self):
        self.mutating_calls += 1


def clean_check():
    return {"ok": True, "missing": [], "malformed": []}


def status(state="not_enabled", **extra):
    base = {"state": state, "bootstrap_state": "not_bootstrapped",
            "checks": 1, "enables": 0}
    base.update(extra)
    return base


class AcceptanceOperatorReportTest(unittest.TestCase):
    def test_rejects_incomplete_enablement(self):
        with self.assertRaises(AcceptanceOperatorError) as ctx:
            AcceptanceOperatorReport(object())
        self.assertEqual(
            ctx.exception.code, "acceptance_operator_not_configured")

    def test_not_enabled_verdict_and_exit_code(self):
        fake = FakeEnablement(clean_check(), status())
        report = AcceptanceOperatorReport(fake).report()
        self.assertEqual(report["verdict"], "not_enabled")
        self.assertEqual(report["exit_code"], 3)
        self.assertEqual(operator_exit_code(report), 3)
        self.assertEqual(
            report["next_actions"], ["call_enable_from_deployed_host"])
        self.assertEqual(fake.gate_calls, 0)
        self.assertEqual(fake.mutating_calls, 0)
        self.assertFalse(report["launch_authorised"])
        self.assertTrue(report["human_acceptance_required"])

    def test_config_incomplete_names_only_whitelisted(self):
        missing = [REQUIRED_SECTIONS[1], "secret_section"]
        malformed = [REQUIRED_SECTIONS[0]]
        fake = FakeEnablement(
            {"ok": False, "missing": missing, "malformed": malformed,
             "values": {"password": "hunter2"}},
            status("enabled"))
        report = AcceptanceOperatorReport(fake).report()
        self.assertEqual(report["verdict"], "config_incomplete")
        self.assertEqual(report["exit_code"], 2)
        self.assertEqual(report["check"]["missing"], [REQUIRED_SECTIONS[1]])
        self.assertEqual(
            report["next_actions"],
            [f"add_section:{REQUIRED_SECTIONS[1]}",
             f"fix_section:{REQUIRED_SECTIONS[0]}"])
        self.assertNotIn("hunter2", json.dumps(report))
        self.assertNotIn("secret_section", json.dumps(report))
        self.assertEqual(fake.gate_calls, 0)

    def test_ok_flag_without_clean_sections_is_not_ok(self):
        fake = FakeEnablement(
            {"ok": True, "missing": [REQUIRED_SECTIONS[0]],
             "malformed": []},
            status("enabled"), gate={"ready": True})
        report = AcceptanceOperatorReport(fake).report()
        self.assertFalse(report["check"]["ok"])
        self.assertEqual(report["verdict"], "config_incomplete")

    def test_check_unavailable_from_exception(self):
        class Boom(Exception):
            missing = (REQUIRED_SECTIONS[2], "nope")
            malformed = ()

        fake = FakeEnablement(check_exc=Boom(), status=status())
        report = AcceptanceOperatorReport(fake).report()
        self.assertEqual(report["verdict"], "check_unavailable")
        self.assertEqual(report["exit_code"], 5)
        self.assertEqual(
            report["check"]["missing"], [REQUIRED_SECTIONS[2]])
        self.assertIn("restore_config_loader", report["next_actions"])

    def test_ready_requires_enabled_and_gate(self):
        fake = FakeEnablement(
            clean_check(),
            status("enabled", bootstrap_state="bootstrapped",
                   enables=1, candidate_revision="secret-revision",
                   config_path="/etc/secret"),
            gate={"ready": True, "state": "installed"})
        report = AcceptanceOperatorReport(
            fake, clock=lambda: "2026-12-23T17:23:00+02:00").report()
        self.assertEqual(
            report["verdict"], "ready_for_human_acceptance")
        self.assertEqual(report["exit_code"], 0)
        self.assertTrue(report["rehearsal_ready"])
        self.assertEqual(
            report["generated_at"], "2026-12-23T17:23:00+02:00")
        self.assertEqual(
            report["next_actions"], ["human_acceptance_required"])
        self.assertNotIn("secret", json.dumps(report))

    def test_gate_refusal_is_rehearsal_not_ready(self):
        fake = FakeEnablement(
            clean_check(), status("enabled"),
            gate_exc=RuntimeError("boom"))
        report = AcceptanceOperatorReport(fake).report()
        self.assertEqual(report["verdict"], "rehearsal_not_ready")
        self.assertEqual(report["exit_code"], 4)
        self.assertEqual(report["next_actions"], ["run_rehearsal"])

    def test_uninstalled_verdict(self):
        fake = FakeEnablement(clean_check(), status("uninstalled"))
        report = AcceptanceOperatorReport(fake).report()
        self.assertEqual(report["verdict"], "uninstalled")
        self.assertEqual(report["exit_code"], 3)
        self.assertEqual(
            report["next_actions"], ["restart_host_to_reenable"])

    def test_status_whitelist_and_bad_types(self):
        fake = FakeEnablement(
            clean_check(),
            status("weird", checks=True, enables=-1, ok_checks="3",
                   bootstrap_state="/etc/passwd"))
        report = AcceptanceOperatorReport(fake).report()
        self.assertEqual(report["status"]["state"], "not_enabled")
        self.assertIsNone(report["status"]["bootstrap_state"])
        self.assertIsNone(report["status"]["checks"])
        self.assertIsNone(report["status"]["enables"])
        self.assertIsNone(report["status"]["ok_checks"])

    def test_bad_clock_is_dropped_not_fatal(self):
        fake = FakeEnablement(clean_check(), status())
        for clock in (lambda: "a\nb", lambda: 42,
                      lambda: (_ for _ in ()).throw(RuntimeError())):
            report = AcceptanceOperatorReport(fake, clock=clock).report()
            self.assertIsNone(report["generated_at"])

    def test_reports_counter_increments(self):
        operator = AcceptanceOperatorReport(
            FakeEnablement(clean_check(), status()))
        self.assertEqual(operator.report()["reports"], 1)
        self.assertEqual(operator.report()["reports"], 2)

    def test_render_text_name_only(self):
        fake = FakeEnablement(
            {"ok": False, "missing": [REQUIRED_SECTIONS[0]],
             "malformed": []},
            status())
        text = render_operator_report(
            AcceptanceOperatorReport(fake).report())
        self.assertIn("verdict: config_incomplete", text)
        self.assertIn(f"missing: {REQUIRED_SECTIONS[0]}", text)
        self.assertIn("launch_authorised: false", text)
        self.assertTrue(text.endswith("\n"))

    def test_render_and_exit_code_fail_closed(self):
        with self.assertRaises(AcceptanceOperatorError):
            render_operator_report({"verdict": "launch_now"})
        self.assertEqual(operator_exit_code(None), 5)
        self.assertEqual(
            operator_exit_code(
                {"verdict": "ready_for_human_acceptance",
                 "launch_authorised": True}),
            5)


if __name__ == "__main__":
    unittest.main()
