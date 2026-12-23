import unittest

from smartstock.acceptance_bootstrap_wiring import (
    AcceptanceBootstrap,
    AcceptanceBootstrapError,
)

SECTIONS = (
    "smartstock_acceptance_bootstrap",
    "smartstock_acceptance_install",
    "smartstock_acceptance_hooks",
    "smartstock_acceptance_health_route",
    "smartstock_acceptance_health",
    "smartstock_health",
)


def config(**overrides):
    base = {name: {"enabled": True} for name in SECTIONS}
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
            "candidate_revision": "secret-revision",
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


class AcceptanceBootstrapTest(unittest.TestCase):
    def make(self, cfg=None, ready=True, loader=None):
        cfg = config() if cfg is None else cfg
        entrypoint = FakeEntrypoint()
        registered = {}

        def register_hook(event, handler):
            registered[event] = handler
            return lambda: registered.pop(event, None)

        bootstrap = AcceptanceBootstrap(
            entrypoint, FakeProbe(ready), register_hook,
            lambda: object(),
            loader if loader is not None else (lambda: cfg),
        )
        return bootstrap, entrypoint, registered

    def test_bootstrap_builds_and_installs_all_layers(self):
        bootstrap, _, registered = self.make()
        router = FakeRouter()
        status = bootstrap.bootstrap(router)
        self.assertEqual(status["state"], "bootstrapped")
        self.assertEqual(status["install_state"], "installed")
        self.assertEqual(set(registered), {"startup", "shutdown"})
        self.assertEqual(len(router.routes), 1)
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])
        self.assertNotIn("secret-revision", repr(status))
        self.assertNotIn("approved", repr(status))

    def test_startup_health_and_gate_agree(self):
        bootstrap, entrypoint, registered = self.make()
        bootstrap.bootstrap(FakeRouter())
        registered["startup"]()
        self.assertEqual(entrypoint.installs, 1)
        self.assertEqual(
            bootstrap.handle("GET", actor="ops@example.com")["status"],
            200,
        )
        gate = bootstrap.require_ready_for_rehearsal()
        self.assertFalse(gate["launch_authorised"])

    def test_every_section_required_exactly_before_touching(self):
        for section in SECTIONS:
            for bad in (None, {}, {"enabled": 1},
                        {"enabled": True, "extra": True}):
                bootstrap, _, registered = self.make(
                    config(**{section: bad}))
                router = FakeRouter()
                with self.assertRaises(
                        AcceptanceBootstrapError) as ctx:
                    bootstrap.bootstrap(router)
                self.assertEqual(
                    ctx.exception.code,
                    "acceptance_bootstrap_not_enabled")
                self.assertEqual(registered, {})
                self.assertEqual(router.routes, [])
                self.assertEqual(
                    bootstrap.status()["failed_bootstraps"], 1)

    def test_loader_failure_and_bad_config_are_coded(self):
        def boom():
            raise RuntimeError("nope")

        bootstrap, _, registered = self.make(loader=boom)
        with self.assertRaises(AcceptanceBootstrapError) as ctx:
            bootstrap.bootstrap(FakeRouter())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_bootstrap_config_unavailable")
        self.assertEqual(registered, {})
        bootstrap, _, _ = self.make(loader=lambda: ["nope"])
        with self.assertRaises(AcceptanceBootstrapError) as ctx:
            bootstrap.bootstrap(FakeRouter())
        self.assertEqual(
            ctx.exception.code, "acceptance_bootstrap_config_invalid")

    def test_router_shape_checked_before_preflight(self):
        calls = []

        def loader():
            calls.append(1)
            return config()

        bootstrap, _, _ = self.make(loader=loader)
        with self.assertRaises(AcceptanceBootstrapError) as ctx:
            bootstrap.bootstrap(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_bootstrap_router_unavailable")
        self.assertEqual(calls, [])

    def test_replay_same_router_and_conflict_other(self):
        bootstrap, _, registered = self.make()
        router = FakeRouter()
        bootstrap.bootstrap(router)
        status = bootstrap.bootstrap(router)
        self.assertEqual(status["bootstraps"], 1)
        self.assertEqual(status["bootstrap_replays"], 1)
        self.assertEqual(len(router.routes), 1)
        with self.assertRaises(AcceptanceBootstrapError) as ctx:
            bootstrap.bootstrap(FakeRouter())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_bootstrap_router_conflict")
        self.assertEqual(set(registered), {"startup", "shutdown"})

    def test_failed_bootstrap_rolls_back_and_retries(self):
        bootstrap, _, registered = self.make()
        with self.assertRaises(Exception):
            bootstrap.bootstrap(FakeRouter(fail=True))
        self.assertEqual(registered, {})
        self.assertEqual(bootstrap.status()["state"],
                         "not_bootstrapped")
        router = FakeRouter()
        status = bootstrap.bootstrap(router)
        self.assertEqual(status["state"], "bootstrapped")
        self.assertEqual(status["failed_bootstraps"], 1)
        self.assertEqual(set(registered), {"startup", "shutdown"})

    def test_handle_and_gate_fail_closed_before_bootstrap(self):
        bootstrap, _, _ = self.make()
        result = bootstrap.handle()
        self.assertEqual(result["status"], 503)
        self.assertEqual(
            result["error"],
            "acceptance_bootstrap_not_bootstrapped")
        self.assertFalse(result["launch_authorised"])
        with self.assertRaises(AcceptanceBootstrapError) as ctx:
            bootstrap.require_ready_for_rehearsal()
        self.assertEqual(
            ctx.exception.code,
            "acceptance_bootstrap_not_bootstrapped")

    def test_uninstall_terminal_and_handle_fails_closed(self):
        bootstrap, _, registered = self.make()
        bootstrap.bootstrap(FakeRouter())
        status = bootstrap.uninstall()
        self.assertEqual(status["state"], "uninstalled")
        self.assertEqual(registered, {})
        self.assertEqual(bootstrap.handle()["status"], 503)
        with self.assertRaises(AcceptanceBootstrapError) as ctx:
            bootstrap.bootstrap(FakeRouter())
        self.assertEqual(
            ctx.exception.code, "acceptance_bootstrap_uninstalled")
        self.assertEqual(bootstrap.uninstall()["uninstalls"], 1)

    def test_uninstall_before_bootstrap_is_noop(self):
        bootstrap, _, _ = self.make()
        status = bootstrap.uninstall()
        self.assertEqual(status["state"], "not_bootstrapped")
        self.assertEqual(status["uninstalls"], 0)

    def test_not_configured_primitives_refused(self):
        good = (FakeEntrypoint(), FakeProbe(),
                lambda e, h: lambda: None, lambda: object(),
                lambda: config())
        for index, bad in ((0, object()), (1, object()),
                           (2, None), (3, None), (4, None)):
            args = list(good)
            args[index] = bad
            with self.assertRaises(AcceptanceBootstrapError) as ctx:
                AcceptanceBootstrap(*args)
            self.assertEqual(
                ctx.exception.code,
                "acceptance_bootstrap_not_configured")

    def test_loader_object_with_load_accepted(self):
        class Loader:
            def load(self):
                return config()

        bootstrap, _, registered = self.make(loader=Loader())
        status = bootstrap.bootstrap(FakeRouter())
        self.assertEqual(status["state"], "bootstrapped")
        self.assertEqual(set(registered), {"startup", "shutdown"})


if __name__ == "__main__":
    unittest.main()
