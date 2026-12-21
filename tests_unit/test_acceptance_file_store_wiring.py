import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", "smartstock")
)

from acceptance_file_store_wiring import (  # noqa: E402
    AcceptanceFileStore,
    AcceptanceFileStoreError,
)


def config(directory, **extra):
    cfg = {"enabled": True, "directory": directory}
    cfg.update(extra)
    return {"smartstock_acceptance_file_store": cfg}


class AcceptanceFileStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def store(self, **extra):
        return AcceptanceFileStore(config(self.dir, **extra))

    def test_not_configured_fails_closed(self):
        for bad in (None, {}, {"smartstock_acceptance_file_store": {"enabled": False, "directory": self.dir}}):
            with self.assertRaises(AcceptanceFileStoreError) as ctx:
                AcceptanceFileStore(bad)
            self.assertEqual(ctx.exception.code, "acceptance_file_store_not_configured")

    def test_relative_directory_and_unknown_keys_refused(self):
        with self.assertRaises(AcceptanceFileStoreError):
            AcceptanceFileStore(config("relative/path"))
        with self.assertRaises(AcceptanceFileStoreError):
            AcceptanceFileStore(config(self.dir, filename="evil.json"))

    def test_max_bytes_bounds(self):
        for bad in (0, -1, 65537, True, "16384"):
            with self.assertRaises(AcceptanceFileStoreError):
                self.store(max_bytes=bad)

    def test_read_absent_returns_none(self):
        self.assertIsNone(self.store().read_bytes())

    def test_write_then_read_roundtrip_mode_0600(self):
        store = self.store()
        self.assertTrue(store.write_bytes_if_absent(b'{"a":1}'))
        self.assertEqual(store.read_bytes(), b'{"a":1}')
        mode = stat.S_IMODE(os.stat(os.path.join(self.dir, "acceptance-record.json")).st_mode)
        self.assertEqual(mode, 0o600)

    def test_second_write_refused_and_original_kept(self):
        store = self.store()
        self.assertTrue(store.write_bytes_if_absent(b"first"))
        self.assertFalse(store.write_bytes_if_absent(b"second"))
        self.assertEqual(store.read_bytes(), b"first")
        self.assertEqual(store.status()["writes_refused_existing"], 1)

    def test_oversized_write_and_read_refused(self):
        store = self.store(max_bytes=4)
        with self.assertRaises(AcceptanceFileStoreError) as ctx:
            store.write_bytes_if_absent(b"12345")
        self.assertEqual(ctx.exception.code, "acceptance_file_store_too_large")
        with open(os.path.join(self.dir, "acceptance-record.json"), "wb") as fh:
            fh.write(b"12345")
        with self.assertRaises(AcceptanceFileStoreError):
            store.read_bytes()

    def test_empty_or_non_bytes_write_refused(self):
        store = self.store()
        for bad in (b"", "text", None, 42):
            with self.assertRaises(AcceptanceFileStoreError):
                store.write_bytes_if_absent(bad)

    def test_symlinked_record_file_refused_on_read(self):
        target = os.path.join(self.dir, "elsewhere.json")
        with open(target, "wb") as fh:
            fh.write(b"{}")
        os.symlink(target, os.path.join(self.dir, "acceptance-record.json"))
        with self.assertRaises(AcceptanceFileStoreError):
            self.store().read_bytes()

    def test_missing_directory_is_generic_error(self):
        store = AcceptanceFileStore(config(os.path.join(self.dir, "nope")))
        with self.assertRaises(AcceptanceFileStoreError) as ctx:
            store.read_bytes()
        self.assertEqual(
            ctx.exception.code, "acceptance_file_store_directory_unavailable"
        )
        self.assertNotIn(self.dir, str(ctx.exception))

    def test_callables_pair_matches_acceptance_store_shape(self):
        store = self.store()
        read_bytes, write_if_absent = store.acceptance_store_callables()
        self.assertIsNone(read_bytes())
        self.assertTrue(write_if_absent(b"record"))
        self.assertFalse(write_if_absent(b"record"))
        self.assertEqual(read_bytes(), b"record")

    def test_status_counts_only_no_launch(self):
        store = self.store()
        store.write_bytes_if_absent(b"x")
        store.read_bytes()
        status = store.status()
        self.assertEqual(status["writes_created"], 1)
        self.assertEqual(status["reads"], 1)
        self.assertIs(status["launch_authorised"], False)
        self.assertNotIn(self.dir, repr(status))


if __name__ == "__main__":
    unittest.main()
