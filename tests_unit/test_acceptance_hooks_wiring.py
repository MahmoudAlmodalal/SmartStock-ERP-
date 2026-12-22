import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.acceptance_entrypoint_wiring import (  # noqa: E402
    REGISTRY_KEY,
    AcceptanceEntrypoint,
)
from smartstock.acceptance_hooks_wiring import (  # noqa: E402
    SHUTDOWN_EVENT,
    STARTUP_EVENT,
    AcceptanceHooks,
    AcceptanceHooksError,
)

ENABLED = {
    "smartstock_acceptance_hooks": {"enabled": True},
    "smartstock_acceptance_entrypoint": {"enabled": True},
    "smartstock_acceptance_lifecycle": {"enabled": True},
}


class FakeLifecycle:
    def __init__(self, events, stop_results=None):
        self.events = events
        self.stop_results = list(stop_results or [{"ok": True}])

    def start(self, app):
        self.events.append("lifecycle.start")
        return {"ok": True}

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
        return {"recorded": True}

    def restore(self):
        return {"decision": "accepted"}

    def refresh(self):
        return {"refreshed": True}

    def status(self):
        return {
            "state": self.state,
            "registered": self.state == "running",
            "restored_at_start": True,
            "candidate_revision": "7ad976e",
            "recorded": False,
            "decision": None,
        }


class FakeHost:
    """Records hook registrations; can fail a chosen event."""

    def __init__(self, fail_event=None, return_none=False):
        self.handlers = {}
        self.registered = []
        self.unregistered = []
        self.fail_event = fail_event
        self.return_none = return_none

    def register_hook(self, event, handler):
        if event == self.fail_event:
            raise RuntimeError("host registrar secret detail")
        self.handlers[event] = handler
        self.registered.append(event)
        if self.return_none:
            return None

        def unregister():
            self.unregistered.append(event)
            self.handlers.pop(event, None)

        return unregister


class AcceptanceHooksTests(unittest.TestCase):
    def make(self, config=None, host=None, lifecycle=None):
        self.events = []
        self.config = ENABLED if config is None else config
        self.host = host or FakeHost()
        self.registry = {}
        self.app = object()
        self.provider_calls = []
        lifecycle = lifecycle or FakeLifecycle(self.events)
        acceptance = FakeAcceptance(self.events)
        entrypoint = AcceptanceEntrypoint(
            self.registry, lambda: self.config,
            lambda: lifecycle, lambda: acceptance,
        )

        def app_provider():
            self.provider_calls.append("app")
            return self.app

        return AcceptanceHooks(
            entrypoint, lambda: self.config,
            self.host.register_hook, app_provider,
        )

    def test_register_then_startup_installs_shutdown_drains(self):
        hooks = self.make()
        status = hooks.register()
        self.assertEqual(
            self.host.registered, [STARTUP_EVENT, SHUTDOWN_EVENT]
        )
        self.assertEqual(status["hooks_registered"], 2)
        # App is resolved at startup time, not registration time.
        self.assertEqual(self.provider_calls, [])
        result = self.host.handlers[STARTUP_EVENT]()
        self.assertEqual(result["state"], "installed")
        self.assertEqual(
            self.events, ["lifecycle.start", "acceptance.start"]
        )
        self.assertIn(REGISTRY_KEY, self.registry)
        self.host.handlers[SHUTDOWN_EVENT]()
        self.assertEqual(
            self.events,
            ["lifecycle.start", "acceptance.start",
             "lifecycle.stop", "acceptance.stop"],
        )
        status = hooks.status()
        self.assertEqual(status["state"], "shut_down")
        self.assertEqual(status["candidate_revision"], "7ad976e")
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])

    def test_not_enabled_registers_nothing(self):
        for config in (
            {},
            {"smartstock_acceptance_hooks": {"enabled": 1}},
            {"smartstock_acceptance_hooks":
             {"enabled": True, "extra": True}},
        ):
            hooks = self.make(config=config)
            with self.assertRaises(AcceptanceHooksError) as ctx:
                hooks.register()
            self.assertEqual(
                ctx.exception.code, "acceptance_hooks_not_enabled"
            )
            self.assertEqual(self.host.registered, [])

    def test_register_replay_registers_nothing_again(self):
        hooks = self.make()
        hooks.register()
        status = hooks.register()
        self.assertEqual(status["registration_replays"], 1)
        self.assertEqual(
            self.host.registered, [STARTUP_EVENT, SHUTDOWN_EVENT]
        )

    def test_second_hook_failure_rolls_back_first(self):
        host = FakeHost(fail_event=SHUTDOWN_EVENT)
        hooks = self.make(host=host)
        with self.assertRaises(AcceptanceHooksError) as ctx:
            hooks.register()
        self.assertEqual(
            ctx.exception.code, "acceptance_hooks_register_failed"
        )
        self.assertNotIn("secret", str(ctx.exception))
        self.assertEqual(host.unregistered, [STARTUP_EVENT])
        self.assertEqual(host.handlers, {})
        # Failure is not latched: a fixed registrar may retry.
        host.fail_event = None
        self.assertEqual(hooks.register()["state"], "registered")
        self.assertEqual(hooks.status()["failed_registrations"], 1)

    def test_registrar_without_unregister_rolls_back(self):
        host = FakeHost(return_none=True)
        hooks = self.make(host=host)
        with self.assertRaises(AcceptanceHooksError):
            hooks.register()
        self.assertEqual(hooks.status()["hooks_registered"], 0)

    def test_startup_replay_same_app_different_app_refused(self):
        hooks = self.make()
        hooks.register()
        self.host.handlers[STARTUP_EVENT]()
        self.host.handlers[STARTUP_EVENT]()  # same app: replay
        self.assertEqual(hooks.status()["startups"], 2)
        self.app = object()
        with self.assertRaises(Exception):
            self.host.handlers[STARTUP_EVENT]()
        self.assertEqual(hooks.status()["failed_startups"], 1)
        self.assertEqual(hooks.status()["state"], "installed")

    def test_failed_shutdown_retries_then_startup_terminal(self):
        events = []
        lifecycle = FakeLifecycle(
            events,
            stop_results=[{"ok": False, "error": "drain_busy"},
                          {"ok": True}],
        )
        hooks = self.make(lifecycle=lifecycle)
        self.events = events
        hooks.register()
        self.host.handlers[STARTUP_EVENT]()
        with self.assertRaises(Exception):
            self.host.handlers[SHUTDOWN_EVENT]()
        self.assertIn(REGISTRY_KEY, self.registry)
        self.host.handlers[SHUTDOWN_EVENT]()
        self.assertNotIn(REGISTRY_KEY, self.registry)
        self.assertEqual(hooks.status()["failed_shutdowns"], 1)
        with self.assertRaises(AcceptanceHooksError) as ctx:
            self.host.handlers[STARTUP_EVENT]()
        self.assertEqual(
            ctx.exception.code, "acceptance_hooks_shut_down"
        )

    def test_unregister_refused_while_installed(self):
        hooks = self.make()
        hooks.register()
        self.host.handlers[STARTUP_EVENT]()
        with self.assertRaises(AcceptanceHooksError) as ctx:
            hooks.unregister()
        self.assertEqual(
            ctx.exception.code, "acceptance_hooks_installed"
        )
        self.assertEqual(
            sorted(self.host.handlers), [SHUTDOWN_EVENT, STARTUP_EVENT]
        )

    def test_unregister_reverse_order_and_terminal(self):
        hooks = self.make()
        hooks.register()
        status = hooks.unregister()
        self.assertEqual(
            self.host.unregistered, [SHUTDOWN_EVENT, STARTUP_EVENT]
        )
        self.assertEqual(status["state"], "unregistered")
        self.assertEqual(hooks.unregister()["unregistrations"], 1)
        with self.assertRaises(AcceptanceHooksError):
            hooks.register()

    def test_bad_construction_refused(self):
        entrypoint = AcceptanceEntrypoint(
            {}, lambda: ENABLED, lambda: FakeLifecycle([]),
            lambda: FakeAcceptance([]),
        )
        with self.assertRaises(AcceptanceHooksError):
            AcceptanceHooks(object(), lambda: ENABLED,
                            lambda e, h: lambda: None, object)
        with self.assertRaises(AcceptanceHooksError):
            AcceptanceHooks(entrypoint, None,
                            lambda e, h: lambda: None, object)
        with self.assertRaises(AcceptanceHooksError):
            AcceptanceHooks(entrypoint, lambda: ENABLED, None, object)
        with self.assertRaises(AcceptanceHooksError):
            AcceptanceHooks(entrypoint, lambda: ENABLED,
                            lambda e, h: lambda: None, None)


if __name__ == "__main__":
    unittest.main()
