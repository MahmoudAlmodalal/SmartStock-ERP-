import copy
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.acceptance_composition_wiring import (  # noqa: E402
    AcceptanceComposition,
    AcceptanceCompositionError,
)
from smartstock.acceptance_store_wiring import AcceptanceStoreError  # noqa: E402
from smartstock.acceptance_wiring import CHECKLIST_SECTIONS, AcceptanceError  # noqa: E402

REVISION = "977af20"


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


class AcceptanceCompositionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def composition(self, cfg=None):
        return AcceptanceComposition(cfg if cfg is not None else config(self.dir))

    def test_not_configured_fails_closed(self):
        for bad in (None, {}, {"smartstock_acceptance": {"enabled": True}}):
            with self.assertRaises(AcceptanceCompositionError) as ctx:
                AcceptanceComposition(bad)
            self.assertEqual(
                ctx.exception.code, "acceptance_composition_not_configured"
            )

    def test_disabled_section_fails_closed(self):
        cfg = config(self.dir)
        cfg["smartstock_acceptance_store"]["enabled"] = False
        with self.assertRaises(AcceptanceCompositionError):
            AcceptanceComposition(cfg)

    def test_revision_mismatch_refused_before_writing(self):
        cfg = config(self.dir)
        cfg["smartstock_acceptance_store"]["candidate_revision"] = "9556530"
        with self.assertRaises(AcceptanceCompositionError) as ctx:
            AcceptanceComposition(cfg)
        self.assertEqual(
            ctx.exception.code, "acceptance_composition_revision_mismatch"
        )
        self.assertEqual(os.listdir(self.dir), [])

    def test_record_persists_and_restores_after_restart(self):
        result = self.composition().record(submission())
        self.assertEqual(result["decision"], "accepted")
        self.assertFalse(result["replayed"])
        self.assertFalse(result["launch_authorised"])
        restored = self.composition().restore()
        self.assertEqual(restored["fingerprint"], result["fingerprint"])
        self.assertFalse(restored["launch_authorised"])

    def test_restore_absent_returns_none(self):
        self.assertIsNone(self.composition().restore())

    def test_identical_replay_after_restart(self):
        first = self.composition().record(submission())
        replay = self.composition().record(submission())
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["fingerprint"], first["fingerprint"])

    def test_different_decision_after_restart_conflicts(self):
        self.composition().record(submission())
        with self.assertRaises(AcceptanceStoreError) as ctx:
            self.composition().record(
                submission(decision="rejected", reason_code="not_ready")
            )
        self.assertEqual(ctx.exception.code, "acceptance_store_conflict")

    def test_self_acceptance_refused_and_nothing_written(self):
        with self.assertRaises(AcceptanceError):
            self.composition().record(submission(operator="mahmoud"))
        self.assertEqual(os.listdir(self.dir), [])

    def test_incomplete_checklist_refused(self):
        with self.assertRaises(AcceptanceError):
            self.composition().record(
                submission(sections_passed=list(CHECKLIST_SECTIONS)[:-1])
            )
        self.assertEqual(os.listdir(self.dir), [])

    def test_status_counts_only_no_names_or_paths(self):
        comp = self.composition()
        before = comp.status()
        self.assertTrue(before["human_acceptance_required"])
        comp.record(submission())
        comp.record(submission())
        status = comp.status()
        self.assertTrue(status["recorded"])
        self.assertEqual(status["decision"], "accepted")
        self.assertEqual(status["records"], 1)
        self.assertEqual(status["replays"], 1)
        self.assertFalse(status["launch_authorised"])
        self.assertFalse(status["human_acceptance_required"])
        rendered = repr(status)
        self.assertNotIn("mahmoud", rendered)
        self.assertNotIn(self.dir, rendered)

    def test_config_not_mutated(self):
        cfg = config(self.dir)
        snapshot = copy.deepcopy(cfg)
        self.composition(cfg).record(submission())
        self.assertEqual(cfg, snapshot)

    def test_tampered_file_refused_on_restore(self):
        self.composition().record(submission())
        path = os.path.join(self.dir, "acceptance-record.json")
        with open(path, "r+b") as handle:
            handle.seek(20)
            handle.write(b"0")
        with self.assertRaises(AcceptanceStoreError):
            self.composition().restore()


if __name__ == "__main__":
    unittest.main()
