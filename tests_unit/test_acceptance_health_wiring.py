import unittest

from smartstock.acceptance_health_wiring import (
    AcceptanceHealth,
    AcceptanceHealthError,
)
from smartstock.acceptance_probe_wiring import AcceptanceProbe


def _result(**over):
    base = {
        "ready": True,
        "state": "installed",
        "reasons": [],
        "hooks_registered": 2,
        "recorded": False,
        "probes": 1,
        "ready_probes": 1,
        "not_ready_probes": 0,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }
    base.update(over)
    return base


_DEFAULT = object()


class _Probe:
    def __init__(self, result=_DEFAULT, exc=None):
        self._result = _result() if result is _DEFAULT else result
        self._exc = exc
        self.calls = 0

    def probe(self):
        self.calls += 1
        if self._exc:
            raise self._exc
        return (
            dict(self._result)
            if isinstance(self._result, dict)
            else self._result
        )


def _config(section=None):
    return lambda: {
        "smartstock_acceptance_health": (
            {"enabled": True} if section is None else section
        )
    }


class AcceptanceHealthTests(unittest.TestCase):
    def test_ready_probe_is_healthy_component(self):
        health = AcceptanceHealth(_Probe(), _config())
        component = health.health_status()
        self.assertTrue(component["ok"])
        self.assertTrue(component["installed"])
        self.assertTrue(component["registered"])
        self.assertEqual(component["status"], "ok")
        self.assertEqual(component["reasons"], 0)
        self.assertFalse(component["launch_authorised"])
        self.assertTrue(component["human_acceptance_required"])

    def test_not_ready_probe_is_degraded_with_reason_count(self):
        probe = _Probe(_result(
            ready=False, state="registered",
            reasons=["not_installed", "not_restored_at_start"],
            ready_probes=0, not_ready_probes=1,
        ))
        component = AcceptanceHealth(probe, _config()).health_status()
        self.assertFalse(component["ok"])
        self.assertFalse(component["installed"])
        self.assertTrue(component["registered"])
        self.assertEqual(component["status"], "degraded")
        self.assertEqual(component["reasons"], 2)
        self.assertNotIn("not_installed", repr(component))

    def test_not_enabled_degraded_before_reading_probe(self):
        for section in ({}, {"enabled": 1}, {"enabled": False},
                        {"enabled": True, "x": 1}):
            probe = _Probe()
            component = AcceptanceHealth(
                probe, _config(section)
            ).health_status()
            self.assertFalse(component["ok"])
            self.assertEqual(probe.calls, 0)

    def test_config_loader_failure_is_degraded_not_raised(self):
        def boom():
            raise RuntimeError("secret path /etc/x")

        component = AcceptanceHealth(_Probe(), boom).health_status()
        self.assertFalse(component["ok"])
        self.assertNotIn("secret", repr(component))

    def test_probe_exception_is_degraded(self):
        probe = _Probe(exc=RuntimeError("rev-secret"))
        component = AcceptanceHealth(probe, _config()).health_status()
        self.assertFalse(component["ok"])
        self.assertNotIn("rev-secret", repr(component))

    def test_malformed_results_never_healthy(self):
        bad = [
            None,
            "ready",
            _result(ready=1),
            _result(recorded="yes"),
            _result(reasons="none"),
            _result(reasons=["Not Coded!"], ready=False),
            _result(reasons=["dup", "dup"], ready=False),
            _result(state="mystery"),
            _result(hooks_registered=True),
            _result(hooks_registered=-1),
            _result(probes=-1),
            _result(ready_probes=True),
            _result(launch_authorised=True),
            _result(human_acceptance_required=False),
        ]
        for result in bad:
            component = AcceptanceHealth(
                _Probe(result), _config()
            ).health_status()
            self.assertFalse(component["ok"], repr(result))

    def test_ready_and_reasons_must_agree(self):
        for result in (
            _result(reasons=["not_installed"]),
            _result(ready=False, reasons=[]),
        ):
            component = AcceptanceHealth(
                _Probe(result), _config()
            ).health_status()
            self.assertFalse(component["ok"])

    def test_unavailable_status_shape_stays_degraded(self):
        # AcceptanceProbe's status_unavailable shape: state/recorded
        # None, hooks_registered None, one coded reason.
        result = _result(
            ready=False, state=None, reasons=["status_unavailable"],
            hooks_registered=None, recorded=None,
            ready_probes=0, not_ready_probes=1,
        )
        component = AcceptanceHealth(
            _Probe(result), _config()
        ).health_status()
        self.assertFalse(component["ok"])
        self.assertEqual(component["state"], "unknown")
        self.assertEqual(component["reasons"], 1)
        self.assertFalse(component["recorded"])

    def test_rehearsal_gate_passes_when_ready(self):
        health = AcceptanceHealth(_Probe(), _config())
        gate = health.require_ready_for_rehearsal()
        self.assertTrue(gate["ready"])
        self.assertEqual(gate["state"], "installed")
        self.assertFalse(gate["launch_authorised"])
        self.assertEqual(health.status()["healthy_checks"], 1)

    def test_rehearsal_gate_refuses_when_not_ready(self):
        probe = _Probe(_result(
            ready=False, state="shut_down",
            reasons=["hooks_shut_down"],
            ready_probes=0, not_ready_probes=1,
        ))
        health = AcceptanceHealth(probe, _config())
        with self.assertRaises(AcceptanceHealthError) as ctx:
            health.require_ready_for_rehearsal()
        self.assertEqual(
            ctx.exception.code,
            "acceptance_not_ready_for_rehearsal",
        )
        self.assertEqual(health.status()["gate_refusals"], 1)

    def test_unconfigured_probe_or_loader_refused(self):
        with self.assertRaises(AcceptanceHealthError):
            AcceptanceHealth(object(), _config())
        with self.assertRaises(AcceptanceHealthError):
            AcceptanceHealth(_Probe(), object())

    def test_real_probe_integration_no_leak(self):
        class _Hooks:
            def status(self):
                return {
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
                    "registered": True,
                    "restored_at_start": True,
                    "candidate_revision": "rev-secret",
                    "recorded": True,
                    "decision": "accepted",
                    "launch_authorised": False,
                    "human_acceptance_required": True,
                }

        probe = AcceptanceProbe(
            _Hooks(),
            lambda: {"smartstock_acceptance_probe": {"enabled": True}},
        )
        component = AcceptanceHealth(probe, _config()).health_status()
        self.assertTrue(component["ok"])
        self.assertTrue(component["recorded"])
        self.assertNotIn("rev-secret", repr(component))
        self.assertNotIn("candidate_revision", component)
        self.assertNotIn("decision", component)


if __name__ == "__main__":
    unittest.main()
