import copy
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.acceptance_startup_wiring import (  # noqa: E402
    REGISTRY_KEY,
    AcceptanceStartup,
    AcceptanceStartupError,
)
from smartstock.acceptance_wiring import CHECKLIST_SECTIONS  # noqa: E402

REVISION = "bc9b1ca"


def config(directory, startup={"enabled": True}):
    cfg = {
        "smartstock_acceptance": {
            "enabled": True,
            "candidate_revision": REVISION,
            "acceptors": ["mahmoud"],
        },
        "smartstock_acceptance_store": {
            "enabled": True,
            "candidate_revision": REVISION,
        },
        "smartstock_acceptance_file_store": {
            "enabled": True,
            "directory": directory,
        },
    }
    if startup is not None:
        cfg["smartstock_acceptance_startup"] = startup
    return cfg


def submission(**extra):
    body = {
        "candidate_revision": REVISION,
        "acceptor": "mahmoud",
        "operator": "operator1",
        "decision": "accepted",
        "reason_code": "checks_passed",
        "sections_passed": list(CHECKLIST_SECTIONS),
    }
    body.update(extra)
    return body


class AcceptanceStartupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.realpath(self._tmp.name)
        self.cfg = config(self.dir)
        self.registry = {}

    def tearDown(self):
        self._tmp.cleanup()

    def startup(self, cfg=None, registry=None):
        current = self.cfg if cfg is None else cfg
        return AcceptanceStartup(
            self.registry if registry is None else registry,
            lambda: copy.deepcopy(current),
        )

    def test_missing_registry_or_loader_fails_closed(self):
        for registry, loader in ((None, lambda: {}), ([], lambda: {}),
                                 ({}, None), ({}, 42)):
            with self.assertRaises(AcceptanceStartupError) as ctx:
                AcceptanceStartup(registry, loader)
            self.assertEqual(
                ctx.exception.code, "acceptance_startup_not_configured"
            )

    def test_startup_section_must_be_exactly_enabled(self):
        for section in (None, {}, {"enabled": False}, {"enabled": 1},
                        {"enabled": True, "extra": True}, "yes"):
            registry = {}
            with self.assertRaises(AcceptanceStartupError) as ctx:
                self.startup(config(self.dir, section), registry).start()
            self.assertEqual(
                ctx.exception.code, "acceptance_startup_not_enabled"
            )
            self.assertEqual(registry, {})

    def test_loader_failure_is_generic_and_retryable(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("secret path /etc/passwd")
            return copy.deepcopy(self.cfg)

        startup = AcceptanceStartup(self.registry, flaky)
        with self.assertRaises(AcceptanceStartupError) as ctx:
            startup.start()
        self.assertEqual(
            ctx.exception.code, "acceptance_startup_config_unavailable"
        )
        self.assertNotIn("passwd", str(ctx.exception))
        self.assertEqual(self.registry, {})
        self.assertEqual(startup.start()["state"], "running")
        self.assertEqual(startup.status()["failed_starts"], 1)

    def test_start_registers_host_and_record_restore(self):
        startup = self.startup()
        status = startup.start()
        self.assertEqual(status["state"], "running")
        self.assertTrue(status["registered"])
        self.assertFalse(status["restored_at_start"])
        self.assertIn(REGISTRY_KEY, self.registry)
        result = startup.record(submission())
        self.assertEqual(result["decision"], "accepted")
        self.assertFalse(result["launch_authorised"])
        self.assertEqual(
            startup.restore()["fingerprint"], result["fingerprint"]
        )

    def test_restart_restores_prior_decision_at_start(self):
        first = self.startup()
        first.start()
        first.record(submission())
        first.stop()
        second = self.startup()
        status = second.start()
        self.assertTrue(status["restored_at_start"])
        self.assertTrue(status["recorded"])
        self.assertEqual(status["decision"], "accepted")

    def test_second_start_is_replay_not_reconstruction(self):
        builds = []

        def factory(loader):
            builds.append(1)
            from smartstock.acceptance_host_wiring import AcceptanceHost

            return AcceptanceHost(loader)

        startup = AcceptanceStartup(
            self.registry, lambda: copy.deepcopy(self.cfg), factory
        )
        startup.start()
        host = self.registry[REGISTRY_KEY]
        status = startup.start()
        self.assertEqual(len(builds), 1)
        self.assertIs(self.registry[REGISTRY_KEY], host)
        self.assertEqual(status["starts"], 1)
        self.assertEqual(status["start_replays"], 1)

    def test_occupied_registry_key_conflicts_and_is_kept(self):
        sentinel = object()
        self.registry[REGISTRY_KEY] = sentinel
        with self.assertRaises(AcceptanceStartupError) as ctx:
            self.startup().start()
        self.assertEqual(
            ctx.exception.code, "acceptance_startup_already_registered"
        )
        self.assertIs(self.registry[REGISTRY_KEY], sentinel)

    def test_delegation_refused_before_start_and_after_stop(self):
        startup = self.startup()
        for call in (lambda: startup.record(submission()),
                     startup.restore, startup.refresh):
            with self.assertRaises(AcceptanceStartupError) as ctx:
                call()
            self.assertEqual(
                ctx.exception.code, "acceptance_startup_not_running"
            )
        startup.start()
        startup.stop()
        with self.assertRaises(AcceptanceStartupError):
            startup.record(submission())

    def test_stop_unregisters_only_own_host_and_no_restart(self):
        startup = self.startup()
        startup.start()
        status = startup.stop()
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(self.registry, {})
        self.assertEqual(startup.stop()["stops"], 1)  # idempotent
        with self.assertRaises(AcceptanceStartupError) as ctx:
            startup.start()
        self.assertEqual(ctx.exception.code, "acceptance_startup_stopped")

    def test_refresh_refuses_config_change_since_startup(self):
        current = {"cfg": copy.deepcopy(self.cfg)}
        startup = AcceptanceStartup(
            self.registry, lambda: copy.deepcopy(current["cfg"])
        )
        startup.start()
        self.assertEqual(startup.refresh()["conflicts"], 0)
        current["cfg"]["smartstock_acceptance"]["candidate_revision"] = "x"
        with self.assertRaises(Exception) as ctx:
            startup.refresh()
        self.assertEqual(ctx.exception.code, "acceptance_host_config_changed")

    def test_status_counts_only_no_names_or_paths(self):
        startup = self.startup()
        self.assertTrue(startup.start()["human_acceptance_required"])
        startup.record(submission())
        status = startup.status()
        self.assertFalse(status["launch_authorised"])
        rendered = repr(status)
        self.assertNotIn("mahmoud", rendered)
        self.assertNotIn(self.dir, rendered)


if __name__ == "__main__":
    unittest.main()
