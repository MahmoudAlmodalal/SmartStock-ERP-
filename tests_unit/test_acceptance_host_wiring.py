import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.acceptance_host_wiring import (  # noqa: E402
    AcceptanceHost,
    AcceptanceHostError,
)
from smartstock.acceptance_wiring import CHECKLIST_SECTIONS  # noqa: E402
from smartstock.config_file_wiring import ConfigFileLoader  # noqa: E402

REVISION = "71fc712"


def config(directory, revision=REVISION):
    return {
        "smartstock_acceptance": {
            "enabled": True,
            "candidate_revision": revision,
            "acceptors": ["mahmoud"],
        },
        "smartstock_acceptance_store": {
            "enabled": True,
            "candidate_revision": revision,
        },
        "smartstock_acceptance_file_store": {
            "enabled": True,
            "directory": directory,
        },
    }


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


class AcceptanceHostTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.realpath(self._tmp.name)
        self.cfg = config(self.dir)

    def tearDown(self):
        self._tmp.cleanup()

    def host(self, loader=None):
        return AcceptanceHost(loader if loader is not None else lambda: copy.deepcopy(self.cfg))

    def test_missing_loader_fails_closed(self):
        for bad in (None, 42, "config", object()):
            with self.assertRaises(AcceptanceHostError) as ctx:
                AcceptanceHost(bad)
            self.assertEqual(ctx.exception.code, "acceptance_host_not_configured")

    def test_loader_failure_is_generic(self):
        def boom():
            raise RuntimeError("secret path /etc/passwd")

        with self.assertRaises(AcceptanceHostError) as ctx:
            AcceptanceHost(boom)
        self.assertEqual(ctx.exception.code, "acceptance_host_config_unavailable")
        self.assertNotIn("passwd", str(ctx.exception))

    def test_loader_non_mapping_refused(self):
        with self.assertRaises(AcceptanceHostError) as ctx:
            AcceptanceHost(lambda: ["smartstock_acceptance"])
        self.assertEqual(ctx.exception.code, "acceptance_host_config_invalid")

    def test_record_and_restore_through_host(self):
        host = self.host()
        result = host.record(submission())
        self.assertEqual(result["decision"], "accepted")
        self.assertFalse(result["launch_authorised"])
        restored = self.host().restore()
        self.assertEqual(restored["fingerprint"], result["fingerprint"])

    def test_config_file_loader_binding(self):
        path = os.path.join(self.dir, "host-config.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.cfg, handle)
        host = AcceptanceHost(ConfigFileLoader(path))
        self.assertTrue(host.status()["bound"])
        self.assertEqual(host.record(submission())["decision"], "accepted")
        self.assertEqual(host.refresh()["refreshes"], 1)

    def test_refresh_unchanged_is_noop(self):
        host = self.host()
        host.record(submission())
        status = host.refresh()
        self.assertEqual(status["refreshes"], 1)
        self.assertEqual(status["conflicts"], 0)
        self.assertTrue(status["recorded"])

    def test_refresh_changed_config_conflicts_and_keeps_binding(self):
        current = {"cfg": copy.deepcopy(self.cfg)}
        host = AcceptanceHost(lambda: copy.deepcopy(current["cfg"]))
        host.record(submission())
        current["cfg"] = config(self.dir, revision="9556530")
        with self.assertRaises(AcceptanceHostError) as ctx:
            host.refresh()
        self.assertEqual(ctx.exception.code, "acceptance_host_config_changed")
        status = host.status()
        self.assertEqual(status["candidate_revision"], REVISION)
        self.assertEqual(status["conflicts"], 1)
        self.assertTrue(status["recorded"])

    def test_unrelated_config_change_is_not_a_conflict(self):
        current = {"cfg": copy.deepcopy(self.cfg)}
        host = AcceptanceHost(lambda: copy.deepcopy(current["cfg"]))
        current["cfg"]["smartstock_preview"] = {"enabled": True}
        self.assertEqual(host.refresh()["conflicts"], 0)

    def test_loader_loaded_once_at_construction(self):
        calls = []

        def loader():
            calls.append(1)
            return copy.deepcopy(self.cfg)

        host = AcceptanceHost(loader)
        host.record(submission())
        host.status()
        host.restore()
        self.assertEqual(len(calls), 1)

    def test_status_counts_only_no_names_or_paths(self):
        host = self.host()
        self.assertTrue(host.status()["human_acceptance_required"])
        host.record(submission())
        host.record(submission())
        status = host.status()
        self.assertEqual(status["records"], 1)
        self.assertEqual(status["replays"], 1)
        self.assertFalse(status["launch_authorised"])
        rendered = repr(status)
        self.assertNotIn("mahmoud", rendered)
        self.assertNotIn(self.dir, rendered)

    def test_self_acceptance_refused_and_nothing_written(self):
        with self.assertRaises(Exception):
            self.host().record(submission(operator="mahmoud"))
        self.assertEqual(os.listdir(self.dir), [])


if __name__ == "__main__":
    unittest.main()
