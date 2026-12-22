import copy
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.acceptance_lifecycle_wiring import (  # noqa: E402
    AcceptanceLifecycle,
    AcceptanceLifecycleError,
)
from smartstock.acceptance_startup_wiring import (  # noqa: E402
    REGISTRY_KEY,
    AcceptanceStartup,
)
from smartstock.acceptance_wiring import CHECKLIST_SECTIONS  # noqa: E402

REVISION = "c817fb4"
ENABLED = {"smartstock_acceptance_lifecycle": {"enabled": True}}


class FakeLifecycle:
    def __init__(self, events, start_result=None, stop_result=None):
        self.events = events
        self.start_result = {"ok": True} if start_result is None else start_result
        self.stop_result = {"ok": True} if stop_result is None else stop_result
        self.start_calls = []
        self.stop_calls = 0

    def start(self, *args, **kwargs):
        self.events.append("lifecycle.start")
        self.start_calls.append((args, kwargs))
        if isinstance(self.start_result, Exception):
            raise self.start_result
        return self.start_result

    def stop(self):
        self.events.append("lifecycle.stop")
        self.stop_calls += 1
        result = self.stop_result
        if isinstance(result, list):
            result = result.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def status(self):
        return {"state": "running"}


class FakeAcceptance:
    def __init__(self, events, start_error=None):
        self.events = events
        self.start_error = start_error
        self.state = "not_started"

    def start(self):
        self.events.append("acceptance.start")
        if self.start_error is not None:
            raise self.start_error
        self.state = "running"
        return self.status()

    def stop(self):
        self.events.append("acceptance.stop")
        self.state = "stopped"
        return self.status()

    def record(self, submission):
        return {"decision": submission["decision"],
                "launch_authorised": False}

    def restore(self):
        return None

    def refresh(self):
        return {"ok": True}

    def status(self):
        return {"state": self.state,
                "registered": self.state == "running",
                "candidate_revision": REVISION}


def coordinator(events=None, lifecycle=None, acceptance=None, cfg=None):
    events = [] if events is None else events
    return AcceptanceLifecycle(
        lifecycle if lifecycle is not None else FakeLifecycle(events),
        acceptance if acceptance is not None else FakeAcceptance(events),
        lambda: copy.deepcopy(ENABLED if cfg is None else cfg),
    ), events


class AcceptanceLifecycleTests(unittest.TestCase):
    def test_bad_components_or_loader_fail_closed(self):
        events = []
        for lifecycle, acceptance, loader in (
            (None, FakeAcceptance(events), lambda: {}),
            (FakeLifecycle(events), object(), lambda: {}),
            (FakeLifecycle(events), FakeAcceptance(events), None),
            (FakeLifecycle(events), FakeAcceptance(events), 42),
        ):
            with self.assertRaises(AcceptanceLifecycleError) as ctx:
                AcceptanceLifecycle(lifecycle, acceptance, loader)
            self.assertEqual(
                ctx.exception.code, "acceptance_lifecycle_not_configured")

    def test_section_must_be_exactly_enabled_before_side_effects(self):
        for cfg in ({}, {"smartstock_acceptance_lifecycle": {}},
                    {"smartstock_acceptance_lifecycle": {"enabled": 1}},
                    {"smartstock_acceptance_lifecycle":
                     {"enabled": True, "extra": True}}):
            coord, events = coordinator(cfg=cfg)
            with self.assertRaises(AcceptanceLifecycleError) as ctx:
                coord.start(object(), {}, {})
            self.assertEqual(
                ctx.exception.code, "acceptance_lifecycle_not_enabled")
            self.assertEqual(events, [])

    def test_start_order_lifecycle_then_acceptance_and_replay(self):
        coord, events = coordinator()
        app = object()
        status = coord.start(app, {"cfg": 1}, {"h": 1}, router="r")
        self.assertEqual(events, ["lifecycle.start", "acceptance.start"])
        self.assertEqual(status["state"], "running")
        self.assertTrue(status["registered"])
        self.assertFalse(status["launch_authorised"])
        replay = coord.start(app, {}, {})
        self.assertEqual(replay["start_replays"], 1)
        self.assertEqual(events, ["lifecycle.start", "acceptance.start"])
        with self.assertRaises(AcceptanceLifecycleError) as ctx:
            coord.start(object(), {}, {})
        self.assertEqual(
            ctx.exception.code, "acceptance_lifecycle_already_started")

    def test_lifecycle_refusal_starts_no_acceptance_and_retries(self):
        events = []
        lifecycle = FakeLifecycle(
            events, start_result={"ok": False, "error": "lifecycle_x"})
        coord, _ = coordinator(events, lifecycle=lifecycle)
        with self.assertRaises(AcceptanceLifecycleError) as ctx:
            coord.start(object(), {}, {})
        self.assertEqual(ctx.exception.code, "lifecycle_x")
        self.assertEqual(events, ["lifecycle.start"])
        lifecycle.start_result = {"ok": True}
        self.assertEqual(coord.start(object(), {}, {})["state"], "running")

    def test_acceptance_failure_rolls_back_lifecycle_terminally(self):
        events = []
        coord, _ = coordinator(
            events,
            acceptance=FakeAcceptance(
                events, start_error=RuntimeError("secret /etc/passwd")))
        with self.assertRaises(AcceptanceLifecycleError) as ctx:
            coord.start(object(), {}, {})
        self.assertEqual(
            ctx.exception.code, "acceptance_lifecycle_acceptance_failed")
        self.assertNotIn("passwd", str(ctx.exception))
        self.assertEqual(events, ["lifecycle.start", "acceptance.start",
                                  "lifecycle.stop"])
        status = coord.status()
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["rollbacks"], 1)
        with self.assertRaises(AcceptanceLifecycleError):
            coord.start(object(), {}, {})

    def test_stop_order_and_idempotent_terminal(self):
        coord, events = coordinator()
        coord.start(object(), {}, {})
        status = coord.stop()
        self.assertEqual(events[-2:], ["lifecycle.stop", "acceptance.stop"])
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(coord.stop()["stops"], 1)
        with self.assertRaises(AcceptanceLifecycleError):
            coord.start(object(), {}, {})

    def test_failed_lifecycle_stop_keeps_acceptance_and_retries(self):
        events = []
        lifecycle = FakeLifecycle(
            events, stop_result=[{"ok": False, "error": "drain_busy"},
                                 {"ok": True}])
        coord, _ = coordinator(events, lifecycle=lifecycle)
        coord.start(object(), {}, {})
        with self.assertRaises(AcceptanceLifecycleError) as ctx:
            coord.stop()
        self.assertEqual(ctx.exception.code, "drain_busy")
        self.assertNotIn("acceptance.stop", events)
        self.assertEqual(coord.status()["state"], "stopping")
        self.assertEqual(coord.stop()["state"], "stopped")
        self.assertEqual(events[-2:], ["lifecycle.stop", "acceptance.stop"])

    def test_record_restore_refresh_only_while_running(self):
        coord, _ = coordinator()
        for call in (lambda: coord.record({"decision": "accepted"}),
                     coord.restore, coord.refresh):
            with self.assertRaises(AcceptanceLifecycleError) as ctx:
                call()
            self.assertEqual(
                ctx.exception.code, "acceptance_lifecycle_not_running")
        coord.start(object(), {}, {})
        self.assertEqual(
            coord.record({"decision": "accepted"})["decision"], "accepted")
        self.assertIsNone(coord.restore())
        coord.stop()
        with self.assertRaises(AcceptanceLifecycleError):
            coord.restore()

    def test_stop_before_start_touches_nothing(self):
        coord, events = coordinator()
        self.assertEqual(coord.stop()["state"], "stopped")
        self.assertEqual(events, [])

    def test_real_acceptance_startup_integration(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = os.path.realpath(tmp)
            cfg = {
                "smartstock_acceptance": {
                    "enabled": True, "candidate_revision": REVISION,
                    "acceptors": ["mahmoud"]},
                "smartstock_acceptance_store": {
                    "enabled": True, "candidate_revision": REVISION},
                "smartstock_acceptance_file_store": {
                    "enabled": True, "directory": directory},
                "smartstock_acceptance_startup": {"enabled": True},
                "smartstock_acceptance_lifecycle": {"enabled": True},
            }
            loader = lambda: copy.deepcopy(cfg)  # noqa: E731
            registry = {}
            events = []
            coord = AcceptanceLifecycle(
                FakeLifecycle(events),
                AcceptanceStartup(registry, loader), loader)
            status = coord.start(object(), cfg, {})
            self.assertEqual(status["state"], "running")
            self.assertIn(REGISTRY_KEY, registry)
            result = coord.record({
                "candidate_revision": REVISION, "acceptor": "mahmoud",
                "operator": "operator1", "decision": "accepted",
                "reason_code": "checks_passed",
                "sections_passed": list(CHECKLIST_SECTIONS)})
            self.assertEqual(result["decision"], "accepted")
            self.assertFalse(result["launch_authorised"])
            coord.stop()
            self.assertNotIn(REGISTRY_KEY, registry)


if __name__ == "__main__":
    unittest.main()
