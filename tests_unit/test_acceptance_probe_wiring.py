import unittest

from smartstock.acceptance_hooks_wiring import AcceptanceHooks
from smartstock.acceptance_probe_wiring import (
    AcceptanceProbe,
    AcceptanceProbeError,
)


def _status(**over):
    base = {
        "state": "installed",
        "registrations": 1,
        "registration_replays": 0,
        "failed_registrations": 0,
        "startups": 1,
        "failed_startups": 0,
        "shutdowns": 0,
        "failed_shutdowns": 0,
        "unregistrations": 0,
        "hooks_registered": 2,
        "entrypoint_state": "installed",
        "registered": True,
        "restored_at_start": True,
        "candidate_revision": "rev-secret",
        "recorded": False,
        "decision": None,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }
    base.update(over)
    return base


_DEFAULT = object()


class _Hooks:
    def __init__(self, status=_DEFAULT, exc=None):
        self._status = _status() if status is _DEFAULT else status
        self._exc = exc
        self.calls = 0

    def status(self):
        self.calls += 1
        if self._exc:
            raise self._exc
        return dict(self._status) if isinstance(
            self._status, dict) else self._status


def _config(section=None):
    return lambda: {
        "smartstock_acceptance_probe": (
            {"enabled": True} if section is None else section
        )
    }


class AcceptanceProbeTests(unittest.TestCase):
    def test_ready_when_installed_and_restored(self):
        probe = AcceptanceProbe(_Hooks(), _config())
        result = probe.probe()
        self.assertTrue(result["ready"])
        self.assertEqual(result["reasons"], [])
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])

    def test_no_revision_or_decision_leak(self):
        result = AcceptanceProbe(_Hooks(), _config()).probe()
        self.assertNotIn("candidate_revision", result)
        self.assertNotIn("decision", result)
        self.assertNotIn("rev-secret", repr(result))

    def test_not_enabled_refused_before_reading_hooks(self):
        for section in ({}, {"enabled": 1}, {"enabled": True, "x": 1},
                        {"enabled": False}):
            hooks = _Hooks()
            with self.assertRaises(AcceptanceProbeError) as ctx:
                AcceptanceProbe(hooks, _config(section)).probe()
            self.assertEqual(
                ctx.exception.code, "acceptance_probe_not_enabled")
            self.assertEqual(hooks.calls, 0)

    def test_non_bool_requirement_refused(self):
        with self.assertRaises(AcceptanceProbeError) as ctx:
            AcceptanceProbe(
                _Hooks(),
                _config({"enabled": True, "require_installed": 1}),
            ).probe()
        self.assertEqual(
            ctx.exception.code, "acceptance_probe_config_invalid")

    def test_config_loader_failure_coded_generic(self):
        def boom():
            raise RuntimeError("secret path")
        with self.assertRaises(AcceptanceProbeError) as ctx:
            AcceptanceProbe(_Hooks(), boom).probe()
        self.assertEqual(
            ctx.exception.code,
            "acceptance_probe_config_unavailable")
        self.assertNotIn("secret", str(ctx.exception))

    def test_not_installed_and_not_restored_reasons(self):
        hooks = _Hooks(_status(
            state="registered", registered=False,
            restored_at_start=False))
        result = AcceptanceProbe(hooks, _config()).probe()
        self.assertFalse(result["ready"])
        self.assertEqual(result["reasons"], [
            "entrypoint_not_registered", "not_installed",
            "not_restored_at_start"])

    def test_relaxed_requirements_allow_registered(self):
        hooks = _Hooks(_status(
            state="registered", registered=False,
            restored_at_start=False))
        probe = AcceptanceProbe(hooks, _config({
            "enabled": True, "require_installed": False,
            "require_restored": False}))
        self.assertTrue(probe.probe()["ready"])

    def test_failures_and_terminal_states_not_ready(self):
        for over, reason in (
            ({"failed_startups": 1}, "startup_failed"),
            ({"failed_registrations": 1}, "registration_failed"),
            ({"failed_shutdowns": 1}, "shutdown_failed"),
            ({"hooks_registered": 1}, "hooks_not_registered"),
            ({"state": "shut_down"}, "hooks_shut_down"),
            ({"state": "unregistered"}, "hooks_unregistered"),
        ):
            result = AcceptanceProbe(
                _Hooks(_status(**over)), _config()).probe()
            self.assertFalse(result["ready"], over)
            self.assertIn(reason, result["reasons"])

    def test_malformed_status_never_trusted(self):
        for bad in (
            None, "x", _status(state="bogus"),
            _status(startups=-1), _status(startups=True),
            _status(registered=1),
            _status(launch_authorised=True),
            _status(human_acceptance_required=False),
        ):
            result = AcceptanceProbe(_Hooks(bad), _config()).probe()
            self.assertFalse(result["ready"], bad)
            self.assertIn("status_invalid", result["reasons"])

    def test_status_exception_not_ready(self):
        result = AcceptanceProbe(
            _Hooks(exc=RuntimeError("boom")), _config()).probe()
        self.assertEqual(result["reasons"], ["status_unavailable"])
        self.assertIsNone(result["state"])

    def test_probe_counts_and_read_only(self):
        hooks = _Hooks()
        probe = AcceptanceProbe(hooks, _config())
        probe.probe()
        probe.probe()
        self.assertEqual(hooks.calls, 2)
        self.assertEqual(probe.status(), {
            "probes": 2, "ready_probes": 2, "not_ready_probes": 0,
            "launch_authorised": False,
            "human_acceptance_required": True})

    def test_real_hooks_not_ready_before_registration(self):
        class _Entrypoint:
            def install(self, app):
                return {}

            def uninstall(self):
                return {}

            def status(self):
                return {"state": "not_installed", "registered": False,
                        "restored_at_start": False, "recorded": False}

        hooks = AcceptanceHooks(
            _Entrypoint(),
            lambda: {"smartstock_acceptance_hooks": {"enabled": True}},
            lambda event, handler: (lambda: None),
            lambda: object(),
        )
        result = AcceptanceProbe(hooks, _config()).probe()
        self.assertFalse(result["ready"])
        self.assertIn("hooks_not_registered", result["reasons"])
        self.assertIn("not_installed", result["reasons"])


if __name__ == "__main__":
    unittest.main()
