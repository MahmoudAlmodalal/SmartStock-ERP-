import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.acceptance_entrypoint_wiring import (  # noqa: E402
    REGISTRY_KEY,
    AcceptanceEntrypoint,
    AcceptanceEntrypointError,
)

ENABLED = {
    "smartstock_acceptance_entrypoint": {"enabled": True},
    "smartstock_acceptance_lifecycle": {"enabled": True},
}


class FakeLifecycle:
    def __init__(self, events, start_results=None, stop_results=None):
        self.events = events
        self.start_results = list(start_results or [{"ok": True}])
        self.stop_results = list(stop_results or [{"ok": True}])

    def start(self, app):
        self.events.append("lifecycle.start")
        result = self.start_results.pop(0) \
            if len(self.start_results) > 1 else self.start_results[0]
        if isinstance(result, Exception):
            raise result
        return result

    def stop(self):
        self.events.append("lifecycle.stop")
        result = self.stop_results.pop(0) \
            if len(self.stop_results) > 1 else self.stop_results[0]
        if isinstance(result, Exception):
            raise result
        return result

    def status(self):
        return {"state": "running"}


class FakeAcceptance:
    def __init__(self, events):
        self.events = events
        self.state = "not_started"

    def start(self):
        self.events.append("acceptance.start")
        self.state = "running"
        return {"state": "running"}

    def stop(self):
        self.events.append("acceptance.stop")
        self.state = "stopped"
        return {"state": "stopped"}

    def record(self, submission):
        return {"recorded": True, "submission": submission}

    def restore(self):
        return {"decision": "accepted"}

    def refresh(self):
        return {"refreshed": True}

    def status(self):
        return {
            "state": self.state,
            "registered": self.state == "running",
            "restored_at_start": True,
            "candidate_revision": "f7f5e5c",
            "recorded": False,
            "decision": None,
        }


class AcceptanceEntrypointTests(unittest.TestCase):
    def make(self, config=None, lifecycle=None, registry=None):
        self.events = []
        self.config = ENABLED if config is None else config
        self.lifecycle = lifecycle or FakeLifecycle(self.events)
        self.acceptance = FakeAcceptance(self.events)
        self.factory_calls = []
        self.registry = {} if registry is None else registry

        def lifecycle_factory():
            self.factory_calls.append("lifecycle")
            return self.lifecycle

        def acceptance_factory():
            self.factory_calls.append("acceptance")
            return self.acceptance

        return AcceptanceEntrypoint(
            self.registry, lambda: self.config,
            lifecycle_factory, acceptance_factory,
        )

    def test_install_builds_starts_registers_in_order(self):
        entry = self.make()
        app = object()
        status = entry.install(app)
        self.assertEqual(
            self.events, ["lifecycle.start", "acceptance.start"]
        )
        self.assertEqual(self.factory_calls, ["lifecycle", "acceptance"])
        self.assertEqual(status["state"], "installed")
        self.assertTrue(status["registered"])
        self.assertEqual(status["candidate_revision"], "f7f5e5c")
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])
        self.assertIsNotNone(self.registry[REGISTRY_KEY])

    def test_not_enabled_constructs_nothing(self):
        for config in (
            {},
            {"smartstock_acceptance_entrypoint": {"enabled": 1}},
            {"smartstock_acceptance_entrypoint":
             {"enabled": True, "extra": True}},
        ):
            entry = self.make(config=config)
            with self.assertRaises(AcceptanceEntrypointError) as ctx:
                entry.install(object())
            self.assertEqual(
                ctx.exception.code, "acceptance_entrypoint_not_enabled"
            )
            self.assertEqual(self.factory_calls, [])
            self.assertEqual(self.registry, {})

    def test_same_app_replay_different_app_refused(self):
        entry = self.make()
        app = object()
        entry.install(app)
        status = entry.install(app)
        self.assertEqual(status["install_replays"], 1)
        self.assertEqual(self.factory_calls, ["lifecycle", "acceptance"])
        with self.assertRaises(AcceptanceEntrypointError):
            entry.install(object())

    def test_occupied_registry_key_never_replaced(self):
        sentinel = object()
        entry = self.make(registry={REGISTRY_KEY: sentinel})
        with self.assertRaises(AcceptanceEntrypointError) as ctx:
            entry.install(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_entrypoint_registry_conflict",
        )
        self.assertIs(self.registry[REGISTRY_KEY], sentinel)
        self.assertEqual(self.factory_calls, [])

    def test_failed_install_not_latched_reuses_coordinator(self):
        events = []
        lifecycle = FakeLifecycle(
            events,
            start_results=[{"ok": False, "error": "host_busy"},
                           {"ok": True}],
        )
        entry = self.make(lifecycle=lifecycle)
        self.events = events
        with self.assertRaises(Exception):
            entry.install(object())
        self.assertEqual(self.registry, {})
        status = entry.install(object())
        self.assertEqual(status["state"], "installed")
        self.assertEqual(status["failed_installs"], 1)
        # Factories ran once despite the retry.
        self.assertEqual(self.factory_calls, ["lifecycle", "acceptance"])

    def test_factory_failure_is_generic_and_registers_nothing(self):
        entry = AcceptanceEntrypoint(
            {}, lambda: ENABLED,
            lambda: (_ for _ in ()).throw(RuntimeError("secret path")),
            lambda: FakeAcceptance([]),
        )
        with self.assertRaises(AcceptanceEntrypointError) as ctx:
            entry.install(object())
        self.assertEqual(
            ctx.exception.code, "acceptance_entrypoint_build_failed"
        )
        self.assertNotIn("secret", str(ctx.exception))

    def test_delegates_only_while_installed(self):
        entry = self.make()
        with self.assertRaises(AcceptanceEntrypointError):
            entry.restore()
        entry.install(object())
        self.assertEqual(entry.restore(), {"decision": "accepted"})
        self.assertTrue(entry.record({"x": 1})["recorded"])
        self.assertTrue(entry.refresh()["refreshed"])

    def test_uninstall_stops_then_unregisters_terminal(self):
        entry = self.make()
        app = object()
        entry.install(app)
        status = entry.uninstall()
        self.assertEqual(
            self.events,
            ["lifecycle.start", "acceptance.start",
             "lifecycle.stop", "acceptance.stop"],
        )
        self.assertEqual(status["state"], "uninstalled")
        self.assertNotIn(REGISTRY_KEY, self.registry)
        self.assertEqual(entry.uninstall()["uninstalls"], 1)
        with self.assertRaises(AcceptanceEntrypointError):
            entry.install(app)

    def test_failed_uninstall_keeps_entry_and_retries(self):
        events = []
        lifecycle = FakeLifecycle(
            events,
            stop_results=[{"ok": False, "error": "drain_busy"},
                          {"ok": True}],
        )
        entry = self.make(lifecycle=lifecycle)
        entry.install(object())
        with self.assertRaises(Exception):
            entry.uninstall()
        self.assertIn(REGISTRY_KEY, self.registry)
        status = entry.uninstall()
        self.assertEqual(status["state"], "uninstalled")
        self.assertEqual(status["failed_uninstalls"], 1)
        self.assertNotIn(REGISTRY_KEY, self.registry)

    def test_bad_construction_refused(self):
        with self.assertRaises(AcceptanceEntrypointError):
            AcceptanceEntrypoint([], lambda: ENABLED, lambda: 1,
                                 lambda: 2)
        with self.assertRaises(AcceptanceEntrypointError):
            AcceptanceEntrypoint({}, None, lambda: 1, lambda: 2)
        with self.assertRaises(AcceptanceEntrypointError):
            AcceptanceEntrypoint({}, lambda: ENABLED, None, lambda: 2)


if __name__ == "__main__":
    unittest.main()
