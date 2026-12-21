import hashlib
import json
import unittest

from smartstock.acceptance_store_wiring import AcceptanceStore, AcceptanceStoreError

REVISION = "6b25fb7"
FINGERPRINT = hashlib.sha256(b"decision").hexdigest()


def record(**overrides):
    base = {
        "candidate_revision": REVISION,
        "decision": "accepted",
        "reason_code": "checks_passed",
        "sections_passed": 5,
        "sections_required": 5,
        "fingerprint": FINGERPRINT,
        "replayed": False,
        "launch_authorised": False,
        "human_acceptance_recorded": True,
    }
    base.update(overrides)
    return base


class Backend:
    def __init__(self):
        self.data = None
        self.writes = 0

    def read(self):
        return self.data

    def write(self, data):
        self.writes += 1
        if self.data is not None:
            return False
        self.data = data
        return True


def store(backend, config=None):
    cfg = config if config is not None else {
        "smartstock_acceptance_store": {
            "enabled": True,
            "candidate_revision": REVISION,
        }
    }
    return AcceptanceStore(cfg, backend.read, backend.write)


class AcceptanceStoreTests(unittest.TestCase):
    def test_save_then_load_round_trip(self):
        backend = Backend()
        saved = store(backend).save(record())
        self.assertFalse(saved["replayed"])
        self.assertFalse(saved["launch_authorised"])
        loaded = store(backend).load()
        self.assertEqual(loaded["decision"], "accepted")
        self.assertEqual(loaded["fingerprint"], FINGERPRINT)

    def test_empty_store_loads_none_and_status_requires_acceptance(self):
        backend = Backend()
        self.assertIsNone(store(backend).load())
        status = store(backend).status()
        self.assertFalse(status["stored"])
        self.assertTrue(status["human_acceptance_required"])
        self.assertFalse(status["launch_authorised"])

    def test_identical_replay_does_not_rewrite(self):
        backend = Backend()
        store(backend).save(record(replayed=True))
        replay = store(backend).save(record())
        self.assertTrue(replay["replayed"])
        self.assertEqual(backend.writes, 1)

    def test_different_decision_conflicts_without_overwrite(self):
        backend = Backend()
        store(backend).save(record())
        other = record(
            decision="rejected",
            reason_code="checks_failed",
            sections_passed=3,
            fingerprint=hashlib.sha256(b"other").hexdigest(),
        )
        with self.assertRaises(AcceptanceStoreError) as ctx:
            store(backend).save(other)
        self.assertEqual(ctx.exception.code, "acceptance_store_conflict")
        self.assertEqual(store(backend).load()["decision"], "accepted")

    def test_unconfigured_and_bad_config_fail_closed(self):
        backend = Backend()
        with self.assertRaises(AcceptanceStoreError):
            AcceptanceStore(None, backend.read, backend.write)
        for cfg in (
            {},
            {"smartstock_acceptance_store": {"enabled": False, "candidate_revision": REVISION}},
            {"smartstock_acceptance_store": {"enabled": True, "candidate_revision": "nope!"}},
            {"smartstock_acceptance_store": {"enabled": True, "candidate_revision": REVISION, "path": "/tmp/x"}},
        ):
            with self.assertRaises(AcceptanceStoreError):
                store(backend, cfg)
        with self.assertRaises(AcceptanceStoreError):
            AcceptanceStore(
                {"smartstock_acceptance_store": {"enabled": True, "candidate_revision": REVISION}},
                None,
                backend.write,
            )

    def test_revision_mismatch_refused(self):
        backend = Backend()
        with self.assertRaises(AcceptanceStoreError) as ctx:
            store(backend).save(record(candidate_revision="0bee9ac"))
        self.assertEqual(ctx.exception.code, "acceptance_store_revision_mismatch")
        self.assertIsNone(backend.data)

    def test_invalid_records_refused(self):
        backend = Backend()
        for bad in (
            record(launch_authorised=True),
            record(sections_passed=4),
            record(reason_code="free text!"),
            record(fingerprint="xyz"),
            record(extra="nope"),
            record(sections_passed=True),
            None,
        ):
            with self.assertRaises(AcceptanceStoreError):
                store(backend).save(bad)
        self.assertIsNone(backend.data)

    def test_tampered_bytes_are_corrupt_never_repaired(self):
        backend = Backend()
        store(backend).save(record())
        envelope = json.loads(backend.data.decode("utf-8"))
        envelope["record"]["decision"] = "rejected"
        backend.data = json.dumps(envelope).encode("utf-8")
        with self.assertRaises(AcceptanceStoreError) as ctx:
            store(backend).load()
        self.assertEqual(ctx.exception.code, "acceptance_store_corrupt")

    def test_garbage_and_oversized_bytes_are_corrupt(self):
        backend = Backend()
        for raw in (b"not json", b"", b"x" * 20000, "text-not-bytes"):
            backend.data = raw
            with self.assertRaises(AcceptanceStoreError):
                store(backend).load()

    def test_backend_failures_are_generic(self):
        def boom_read():
            raise RuntimeError("secret path /srv/private")

        def boom_write(data):
            raise RuntimeError("secret path /srv/private")

        cfg = {"smartstock_acceptance_store": {"enabled": True, "candidate_revision": REVISION}}
        with self.assertRaises(AcceptanceStoreError) as ctx:
            AcceptanceStore(cfg, boom_read, boom_write).load()
        self.assertEqual(ctx.exception.code, "acceptance_store_read_failed")
        self.assertNotIn("secret", str(ctx.exception))
        backend = Backend()
        with self.assertRaises(AcceptanceStoreError) as ctx:
            AcceptanceStore(cfg, backend.read, boom_write).save(record())
        self.assertEqual(ctx.exception.code, "acceptance_store_write_failed")

    def test_race_loser_gets_replay_or_conflict(self):
        backend = Backend()
        winner = store(backend)
        winner.save(record())

        class RacingBackend(Backend):
            def read(self):
                # First read (pre-check) sees empty; later reads see winner.
                if not hasattr(self, "_seen"):
                    self._seen = True
                    return None
                return backend.data

            def write(self, data):
                return False

        racing = RacingBackend()
        replay = store(racing).save(record())
        self.assertTrue(replay["replayed"])

        racing2 = RacingBackend()
        other = record(fingerprint=hashlib.sha256(b"other").hexdigest())
        with self.assertRaises(AcceptanceStoreError) as ctx:
            store(racing2).save(other)
        self.assertEqual(ctx.exception.code, "acceptance_store_conflict")

    def test_status_after_save(self):
        backend = Backend()
        store(backend).save(record())
        status = store(backend).status()
        self.assertTrue(status["stored"])
        self.assertEqual(status["decision"], "accepted")
        self.assertFalse(status["human_acceptance_required"])
        self.assertFalse(status["launch_authorised"])


if __name__ == "__main__":
    unittest.main()
