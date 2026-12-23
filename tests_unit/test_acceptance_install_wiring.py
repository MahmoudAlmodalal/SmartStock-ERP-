import unittest

from smartstock.acceptance_health_route_wiring import (
    AcceptanceHealthRoute,
)
from smartstock.acceptance_hooks_wiring import AcceptanceHooks
from smartstock.acceptance_install_wiring import (
    AcceptanceHostInstall,
    AcceptanceInstallError,
)


def config(**overrides):
    base = {
        "smartstock_acceptance_install": {"enabled": True},
        "smartstock_acceptance_hooks": {"enabled": True},
        "smartstock_acceptance_health_route": {"enabled": True},
        "smartstock_acceptance_health": {"enabled": True},
        "smartstock_health": {"enabled": True},
    }
    base.update(overrides)
    return base


class FakeEntrypoint:
    def __init__(self):
        self.state = "not_installed"
        self.installs = 0
        self.uninstalls = 0

    def install(self, app):
        self.installs += 1
        self.state = "installed"
        return {"state": self.state}

    def uninstall(self):
        self.uninstalls += 1
        self.state = "uninstalled"
        return {"state": self.state}

    def status(self):
        return {
            "state": self.state,
            "registered": self.state == "installed",
            "restored_at_start": True,
            "candidate_revision": "secret-revision",
            "recorded": True,
            "decision": "approved",
        }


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
    def __init__(self, fail=False):
        self.routes = []
        self.fail = fail

    def add_route(self, route, handler, methods=None, endpoint=None):
        if self.fail:
            raise RuntimeError("boom")
        self.routes.append((route, handler, methods, endpoint))


class FakeHooks:
    """Hooks double with scriptable register/unregister failure."""

    def __init__(self, register_error=None, unregister_errors=0):
        self.register_error = register_error
        self.unregister_errors = unregister_errors
        self.registers = 0
        self.unregisters = 0
        self.state = "not_registered"

    def register(self):
        self.registers += 1
        if self.register_error is not None:
            raise self.register_error
        self.state = "registered"
        return self.status()

    def unregister(self):
        self.unregisters += 1
        if self.unregister_errors:
            self.unregister_errors -= 1
            raise RuntimeError("stuck")
        self.state = "unregistered"
        return self.status()

    def status(self):
        return {
            "state": self.state,
            "hooks_registered": 2 if self.state == "registered" else 0,
            "startups": 1,
            "shutdowns": 0,
            "candidate_revision": "secret-revision",
            "decision": "approved",
        }


class FakeRoute:
    def __init__(self, result=None, error=None):
        self.result = {"ok": True} if result is None else result
        self.error = error
        self.registers = 0
        self.handles = 0

    def register(self, router):
        self.registers += 1
        if self.error is not None:
            raise self.error
        return dict(self.result)

    def handle(self, method="GET", actor=None):
        self.handles += 1
        return {"ok": True, "status": 200,
                "launch_authorised": False,
                "human_acceptance_required": True}

    def require_ready_for_rehearsal(self):
        return {"ready": True, "launch_authorised": False,
                "human_acceptance_required": True}

    def status(self):
        return {"registrations": self.registers,
                "handles": self.handles}


class AcceptanceHostInstallTest(unittest.TestCase):
    def make_real(self, cfg=None, ready=True):
        cfg = config() if cfg is None else cfg
        loader = lambda: cfg  # noqa: E731
        entrypoint = FakeEntrypoint()
        registered = {}

        def register_hook(event, handler):
            registered[event] = handler
            return lambda: registered.pop(event, None)

        hooks = AcceptanceHooks(
            entrypoint, loader, register_hook, lambda: object())
        route = AcceptanceHealthRoute(FakeProbe(ready), loader)
        install = AcceptanceHostInstall(hooks, route, loader)
        return install, hooks, entrypoint, registered

    def test_install_registers_hooks_and_route_together(self):
        install, hooks, _, registered = self.make_real()
        router = FakeRouter()
        status = install.install(router)
        self.assertEqual(status["state"], "installed")
        self.assertEqual(status["hooks_registered"], 2)
        self.assertEqual(status["route_registrations"], 1)
        self.assertEqual(set(registered), {"startup", "shutdown"})
        self.assertEqual(len(router.routes), 1)
        self.assertFalse(status["launch_authorised"])
        self.assertNotIn("secret-revision", repr(status))
        self.assertNotIn("approved", repr(status))

    def test_startup_then_health_and_gate_agree(self):
        install, _, entrypoint, registered = self.make_real()
        install.install(FakeRouter())
        registered["startup"]()
        self.assertEqual(entrypoint.installs, 1)
        result = install.handle("GET", actor="ops@example.com")
        self.assertEqual(result["status"], 200)
        gate = install.require_ready_for_rehearsal()
        self.assertFalse(gate["launch_authorised"])

    def test_opt_in_required_exactly_before_anything_touched(self):
        for bad in (None, {}, {"enabled": 1}, {"enabled": False},
                    {"enabled": True, "extra": True}):
            hooks = FakeHooks()
            route = FakeRoute()
            cfg = config(smartstock_acceptance_install=bad)
            install = AcceptanceHostInstall(
                hooks, route, lambda: cfg)
            with self.assertRaises(AcceptanceInstallError) as ctx:
                install.install(FakeRouter())
            self.assertEqual(
                ctx.exception.code, "acceptance_install_not_enabled")
            self.assertEqual(hooks.registers, 0)
            self.assertEqual(route.registers, 0)

    def test_loader_failure_is_coded_and_touches_nothing(self):
        hooks = FakeHooks()
        route = FakeRoute()

        def boom():
            raise RuntimeError("nope")

        install = AcceptanceHostInstall(hooks, route, boom)
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(FakeRouter())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_install_config_unavailable")
        self.assertEqual(hooks.registers, 0)
        self.assertEqual(route.registers, 0)

    def test_router_shape_checked_before_hooks(self):
        hooks = FakeHooks()
        install = AcceptanceHostInstall(
            hooks, FakeRoute(), lambda: config())
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_install_router_unavailable")
        self.assertEqual(hooks.registers, 0)

    def test_hooks_failure_leaves_route_untouched_and_retryable(self):
        error = AcceptanceInstallError("acceptance_hooks_not_enabled")
        hooks = FakeHooks(register_error=error)
        route = FakeRoute()
        install = AcceptanceHostInstall(
            hooks, route, lambda: config())
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(FakeRouter())
        self.assertEqual(
            ctx.exception.code, "acceptance_hooks_not_enabled")
        self.assertEqual(route.registers, 0)
        hooks.register_error = None
        self.assertEqual(
            install.install(FakeRouter())["state"], "installed")

    def test_route_refusal_rolls_hooks_back_and_retryable(self):
        hooks = FakeHooks()
        route = FakeRoute(result={"ok": False, "status": 503})
        install = AcceptanceHostInstall(
            hooks, route, lambda: config())
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(FakeRouter())
        self.assertEqual(
            ctx.exception.code, "acceptance_install_route_failed")
        self.assertEqual(hooks.unregisters, 1)
        self.assertEqual(install.status()["rollbacks"], 1)
        self.assertEqual(install.status()["state"], "not_installed")
        route.result = {"ok": True}
        hooks.state = "not_registered"
        self.assertEqual(
            install.install(FakeRouter())["state"], "installed")

    def test_route_exception_rolls_hooks_back(self):
        hooks = FakeHooks()
        route = FakeRoute(error=RuntimeError("boom"))
        install = AcceptanceHostInstall(
            hooks, route, lambda: config())
        with self.assertRaises(AcceptanceInstallError):
            install.install(FakeRouter())
        self.assertEqual(hooks.unregisters, 1)
        self.assertEqual(install.status()["state"], "not_installed")

    def test_failed_rollback_is_partial_until_uninstall_cleans(self):
        hooks = FakeHooks(unregister_errors=1)
        route = FakeRoute(result={"ok": False})
        install = AcceptanceHostInstall(
            hooks, route, lambda: config())
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(FakeRouter())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_install_rollback_failed")
        self.assertEqual(install.status()["state"], "partial")
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(FakeRouter())
        self.assertEqual(
            ctx.exception.code, "acceptance_install_partial")
        self.assertEqual(install.uninstall()["state"], "uninstalled")
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(FakeRouter())
        self.assertEqual(
            ctx.exception.code, "acceptance_install_uninstalled")

    def test_replay_same_router_and_conflict_other_router(self):
        hooks = FakeHooks()
        route = FakeRoute()
        install = AcceptanceHostInstall(
            hooks, route, lambda: config())
        router = FakeRouter()
        install.install(router)
        status = install.install(router)
        self.assertEqual(status["install_replays"], 1)
        self.assertEqual(hooks.registers, 1)
        self.assertEqual(route.registers, 1)
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.install(FakeRouter())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_install_router_conflict")

    def test_handle_and_gate_fail_closed_before_install(self):
        route = FakeRoute()
        install = AcceptanceHostInstall(
            FakeHooks(), route, lambda: config())
        result = install.handle("GET", actor="ops@example.com")
        self.assertEqual(result["status"], 503)
        self.assertFalse(result["ok"])
        self.assertEqual(route.handles, 0)
        with self.assertRaises(AcceptanceInstallError) as ctx:
            install.require_ready_for_rehearsal()
        self.assertEqual(
            ctx.exception.code,
            "acceptance_install_not_installed")

    def test_uninstall_before_startup_then_terminal(self):
        install, hooks, _, registered = self.make_real()
        install.install(FakeRouter())
        status = install.uninstall()
        self.assertEqual(status["state"], "uninstalled")
        self.assertEqual(registered, {})
        self.assertEqual(
            install.handle("GET", actor="ops@example.com")["status"],
            503)
        # Idempotent replay, reinstall refused.
        self.assertEqual(
            install.uninstall()["state"], "uninstalled")
        with self.assertRaises(AcceptanceInstallError):
            install.install(FakeRouter())

    def test_uninstall_refused_while_coordinator_installed(self):
        install, _, _, registered = self.make_real()
        install.install(FakeRouter())
        registered["startup"]()
        with self.assertRaises(Exception) as ctx:
            install.uninstall()
        self.assertEqual(
            getattr(ctx.exception, "code", None),
            "acceptance_hooks_installed")
        self.assertEqual(install.status()["state"], "installed")
        self.assertEqual(install.status()["failed_uninstalls"], 1)
        # After shutdown the hooks can go.
        registered["shutdown"]()
        self.assertEqual(
            install.uninstall()["state"], "uninstalled")

    def test_uninstall_before_install_is_noop(self):
        install = AcceptanceHostInstall(
            FakeHooks(), FakeRoute(), lambda: config())
        self.assertEqual(
            install.uninstall()["state"], "not_installed")
        self.assertEqual(
            install.install(FakeRouter())["state"], "installed")

    def test_constructor_validation(self):
        with self.assertRaises(AcceptanceInstallError):
            AcceptanceHostInstall(
                object(), FakeRoute(), lambda: config())
        with self.assertRaises(AcceptanceInstallError):
            AcceptanceHostInstall(
                FakeHooks(), object(), lambda: config())
        with self.assertRaises(AcceptanceInstallError):
            AcceptanceHostInstall(FakeHooks(), FakeRoute(), None)

    def test_status_sanitises_malformed_inner_status(self):
        hooks = FakeHooks()
        hooks.status = lambda: {  # noqa: E731
            "state": "secret-revision",
            "hooks_registered": -3,
            "startups": True,
            "shutdowns": "many",
            "candidate_revision": "secret-revision",
            "decision": "approved",
        }
        route = FakeRoute()
        route.status = lambda: "nope"  # noqa: E731
        install = AcceptanceHostInstall(
            hooks, route, lambda: config())
        status = install.status()
        self.assertEqual(status["hook_state"], "unknown")
        self.assertEqual(status["hooks_registered"], 0)
        self.assertEqual(status["startups"], 0)
        self.assertEqual(status["route_registrations"], 0)
        self.assertNotIn("secret-revision", repr(status))
        self.assertNotIn("approved", repr(status))


if __name__ == "__main__":
    unittest.main()
