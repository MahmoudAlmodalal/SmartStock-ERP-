import unittest

from smartstock.acceptance_config_wiring import REQUIRED_SECTIONS
from smartstock.acceptance_enablement_wiring import (
    AcceptanceEnablement,
    AcceptanceEnablementError,
)


def config(**overrides):
    base = {name: {"enabled": True} for name in REQUIRED_SECTIONS}
    base.update(overrides)
    return base


class FakeEntrypoint:
    def __init__(self):
        self.state = "not_installed"
        self.installs = 0

    def install(self, app):
        self.installs += 1
        self.state = "installed"
        return {"state": self.state}

    def uninstall(self):
        self.state = "uninstalled"
        return {"state": self.state}

    def status(self):
        return {"state": self.state,
                "candidate_revision": "secret-revision"}


class FakeProbe:
    def __init__(self, ready=True):
        self.ready = ready
        self.calls = 0

    def probe(self):
        self.calls += 1
        return {
            "ready": self.ready,
            "recorded": True,
            "reasons": [] if self.ready else ["not_installed"],
            "state": "installed" if self.ready else "registered",
            "hooks_registered": 2,
            "probes": self.calls,
            "ready_probes": self.calls if self.ready else 0,
            "not_ready_probes": 0 if self.ready else self.calls,
            "candidate_revision": "secret-revision",
            "launch_authorised": False,
            "human_acceptance_required": True,
        }


class FakeRouter:
    def __init__(self):
        self.routes = []

    def add_route(self, route, handler, methods=None, endpoint=None):
        self.routes.append((route, handler, methods, endpoint))


class AcceptanceEnablementTest(unittest.TestCase):
    def make(self, cfg=None, loader=None):
        cfg = config() if cfg is None else cfg
        entrypoint = FakeEntrypoint()
        registered = {}

        def register_hook(event, handler):
            registered[event] = handler
            return lambda: registered.pop(event, None)

        enablement = AcceptanceEnablement(
            entrypoint, FakeProbe(), register_hook,
            lambda: object(),
            loader if loader is not None else (lambda: cfg),
        )
        return enablement, entrypoint, registered

    def test_enable_checks_then_installs_all_layers(self):
        enablement, _, registered = self.make()
        router = FakeRouter()
        status = enablement.enable(router)
        self.assertEqual(status["state"], "enabled")
        self.assertEqual(status["bootstrap_state"], "bootstrapped")
        self.assertEqual(status["checks"], 1)
        self.assertEqual(status["ok_checks"], 1)
        self.assertEqual(set(registered), {"startup", "shutdown"})
        self.assertEqual(len(router.routes), 1)
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])
        self.assertNotIn("secret-revision", repr(status))

    def test_check_is_dry_run(self):
        enablement, _, registered = self.make()
        report = enablement.check()
        self.assertTrue(report["ok"])
        self.assertEqual(registered, {})
        self.assertEqual(enablement.status()["state"], "not_enabled")

    def test_missing_section_refused_by_name_before_touching(self):
        cfg = config()
        del cfg["smartstock_health"]
        enablement, _, registered = self.make(cfg)
        router = FakeRouter()
        with self.assertRaises(AcceptanceEnablementError) as ctx:
            enablement.enable(router)
        self.assertEqual(ctx.exception.code,
                         "acceptance_enablement_not_enabled")
        self.assertEqual(ctx.exception.missing, ("smartstock_health",))
        self.assertEqual(ctx.exception.malformed, ())
        self.assertEqual(registered, {})
        self.assertEqual(router.routes, [])
        self.assertEqual(enablement.status()["failed_enables"], 1)

    def test_malformed_section_refused_by_name_values_never_copied(self):
        cfg = config(smartstock_acceptance_hooks={
            "enabled": True, "secret": "secret-revision"})
        enablement, _, registered = self.make(cfg)
        with self.assertRaises(AcceptanceEnablementError) as ctx:
            enablement.enable(FakeRouter())
        self.assertEqual(
            ctx.exception.malformed, ("smartstock_acceptance_hooks",))
        self.assertNotIn("secret-revision", repr(ctx.exception.__dict__))
        self.assertEqual(registered, {})

    def test_failed_enable_latches_nothing_and_retries(self):
        state = {"cfg": {}}
        enablement, _, registered = self.make(
            loader=lambda: state["cfg"])
        with self.assertRaises(AcceptanceEnablementError):
            enablement.enable(FakeRouter())
        state["cfg"] = config()
        status = enablement.enable(FakeRouter())
        self.assertEqual(status["state"], "enabled")
        self.assertEqual(status["failed_enables"], 1)
        self.assertEqual(set(registered), {"startup", "shutdown"})

    def test_loader_failure_is_coded_generic(self):
        def loader():
            raise RuntimeError("secret-revision")

        enablement, _, _ = self.make(loader=loader)
        with self.assertRaises(Exception) as ctx:
            enablement.enable(FakeRouter())
        self.assertNotIn("secret-revision", str(ctx.exception))
        self.assertEqual(enablement.status()["failed_enables"], 1)

    def test_replay_same_router_checks_and_registers_nothing(self):
        enablement, _, registered = self.make()
        router = FakeRouter()
        enablement.enable(router)
        status = enablement.enable(router)
        self.assertEqual(status["enable_replays"], 1)
        self.assertEqual(status["checks"], 1)
        self.assertEqual(len(router.routes), 1)
        self.assertEqual(set(registered), {"startup", "shutdown"})

    def test_different_router_refused(self):
        enablement, _, _ = self.make()
        enablement.enable(FakeRouter())
        with self.assertRaises(AcceptanceEnablementError) as ctx:
            enablement.enable(FakeRouter())
        self.assertEqual(ctx.exception.code,
                         "acceptance_enablement_router_conflict")

    def test_handle_and_gate_fail_closed_before_enable(self):
        enablement, _, _ = self.make()
        result = enablement.handle("GET", actor="ops@example.com")
        self.assertEqual(result["status"], 503)
        self.assertFalse(result["launch_authorised"])
        with self.assertRaises(AcceptanceEnablementError):
            enablement.require_ready_for_rehearsal()

    def test_startup_health_and_gate_agree_after_enable(self):
        enablement, entrypoint, registered = self.make()
        enablement.enable(FakeRouter())
        registered["startup"]()
        self.assertEqual(entrypoint.installs, 1)
        self.assertEqual(
            enablement.handle("GET", actor="ops@example.com")["status"],
            200,
        )
        gate = enablement.require_ready_for_rehearsal()
        self.assertFalse(gate["launch_authorised"])

    def test_uninstall_is_terminal(self):
        enablement, _, _ = self.make()
        router = FakeRouter()
        enablement.enable(router)
        status = enablement.uninstall()
        self.assertEqual(status["state"], "uninstalled")
        self.assertEqual(status["uninstalls"], 1)
        with self.assertRaises(AcceptanceEnablementError) as ctx:
            enablement.enable(router)
        self.assertEqual(ctx.exception.code,
                         "acceptance_enablement_uninstalled")
        self.assertEqual(enablement.handle()["status"], 503)

    def test_uninstall_before_enable_is_noop(self):
        enablement, _, _ = self.make()
        status = enablement.uninstall()
        self.assertEqual(status["state"], "not_enabled")
        self.assertEqual(status["uninstalls"], 0)

    def test_invalid_primitives_refused_at_construction(self):
        with self.assertRaises(Exception):
            AcceptanceEnablement(
                object(), FakeProbe(), lambda *a: None,
                lambda: object(), lambda: config(),
            )
        with self.assertRaises(Exception):
            AcceptanceEnablement(
                FakeEntrypoint(), FakeProbe(), lambda *a: None,
                lambda: object(), None,
            )


if __name__ == "__main__":
    unittest.main()
