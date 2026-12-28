"""Synthetic recovery driver tests. No database, SSH or real repository."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tarfile
import unittest


class RecoverySnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        site = self.root / "fixture-pitr-a.smartstock.localhost"
        for name in ("public", "private"):
            files = site / name / "files"
            files.mkdir(parents=True)
            (files / "sample").write_text(name)
        (site / "site_config.json").write_text(json.dumps({
            "db_name": "_fixture", "encryption_key": "fixture-key",
        }))
        self.logs = self.root / "archive"
        self.logs.mkdir()
        for i in range(1, 4):
            (self.logs / f"mysql-bin.{i:06}").write_bytes(b"x" * 30)
        creds = self.root / "db.cnf"
        creds.write_text("[client]\n")
        creds.chmod(0o600)
        self.env = {
            "PATH": str(self.root),
            "RESTIC_REPOSITORY": "sftp:backup.example:/synthetic",
            "RESTIC_PASSWORD_FILE": str(creds),
            "COPY": str(self.root / "remote"),
        }
        self.args = ["--site", str(site), "--defaults-file", str(creds),
                     "--state", str(self.root / "state"), "--image", "sha256:" + "a" * 64,
                     "--revision", "b" * 40]
        self.stub("mariadb-dump", """
print("-- CHANGE MASTER TO MASTER_LOG_FILE='mysql-bin.000001', MASTER_LOG_POS=15;")
print("CREATE TABLE example(id INT);")
""")
        self.stub("mariadb", """
import sys
if sys.argv[-1] == "SHOW DATABASES":
    print("_fixture\\nmysql\\ninformation_schema")
elif sys.argv[-1] == "SHOW BINARY LOGS":
    for number in range(1, 4):
        print(f"mysql-bin.{number:06}\\t30")
else:
    print("mysql-bin.000003\\t25\\t\\t")
""")
        self.stub("mariadb-binlog", """
import sys
assert "--start-position=15" in sys.argv and "--stop-position=25" in sys.argv
assert [name.split("/")[-1] for name in sys.argv[-3:]] == [
    "mysql-bin.000001", "mysql-bin.000002", "mysql-bin.000003"]
print("INSERT INTO example VALUES (123);")
""")
        self.stub("restic", """
import sys, os, shutil, json
from pathlib import Path
dest = Path(os.environ["COPY"])
if sys.argv[1] == "backup":
    shutil.copytree(".", dest)
    print(json.dumps({"message_type": "summary", "snapshot_id": "e" * 64}))
elif sys.argv[1] == "dump":
    print((dest / "manifest.json").read_text(), end="")
elif sys.argv[1] == "restore":
    shutil.copytree(dest, sys.argv[sys.argv.index("--target") + 1], dirs_exist_ok=True)
else:
    sys.exit(1)
""")

    def stub(self, name, body):
        path = self.root / name
        path.write_text(f"#!{sys.executable}\n" + body)
        path.chmod(0o700)

    def cli(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, "-m", "runtime.recovery_snapshot", *args, *self.args],
            env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        self.assertNotIn("fixture-key", result.stdout + result.stderr)
        return result

    def test_full_dump_preserves_previous_base_if_new_dump_lacks_coordinates(self):
        self.cli("full")
        self.stub("mariadb-dump", 'print("partial dump")')
        self.cli("full", success=False)
        base = self.root / "state" / "base.sql"
        self.assertIn("CREATE TABLE", base.read_text())
        self.assertEqual(base.stat().st_mode & 0o777, 0o600)

    def test_checkpoint_archives_replayable_sql_and_both_file_trees(self):
        self.cli("full")
        result = self.cli("checkpoint", "--logs", str(self.logs))
        self.assertEqual(json.loads(result.stdout)["snapshot"], "e" * 64)
        remote = self.root / "remote"
        self.assertIn("CREATE TABLE", (remote / "base.sql").read_text())
        self.assertIn("INSERT INTO", (remote / "replay.sql").read_text())
        for area in ("public", "private"):
            with tarfile.open(remote / f"{area}.tar") as archive:
                self.assertEqual(archive.extractfile(f"{area}/files/sample").read(), area.encode())
        self.assertIn("fixture-key", (remote / "site_config.json").read_text())
        self.assertNotIn("fixture-key", (remote / "manifest.json").read_text())

    def test_fresh_monitor_and_isolated_extraction_reject_corrupt_snapshots(self):
        self.cli("full")
        self.cli("checkpoint", "--logs", str(self.logs))
        self.cli("check")
        output = self.root / "isolated"
        self.cli("extract", "--target", str(output))
        self.assertIn("123", (output / "replay.sql").read_text())
        self.cli("extract", "--target", str(output), success=False)
        (self.root / "remote" / "replay.sql").write_text("unverified")
        self.cli("extract", "--target", str(self.root / "bad"), success=False)
        self.assertFalse((self.root / "bad").exists())
        (self.root / "remote" / "manifest.json").write_text("{}")
        self.cli("check", success=False)

    def test_failed_capture_never_advances_a_checkpoint(self):
        self.cli("full")
        (self.logs / "mysql-bin.000002").write_bytes(b"truncated")
        self.cli("checkpoint", "--logs", str(self.logs), success=False)
        self.assertFalse((self.root / "remote").exists())
        self.assertFalse((self.root / "state" / "receipt.json").exists())
        self.cli("check", success=False)

    def test_stream_begins_at_current_base_and_never_overwrites_an_existing_archive(self):
        self.cli("full")
        self.stub("mariadb-binlog", """
from pathlib import Path
import sys
assert sys.argv[-1] == "mysql-bin.000001"
assert {"--raw", "--stop-never", "--read-from-remote-server"} <= set(sys.argv)
Path(sys.argv[-1]).write_text("first segment")
""")
        directory = self.root / "new-stream"
        self.cli("stream", "--logs", str(directory))
        self.assertEqual((directory / "mysql-bin.000001").read_text(), "first segment")
        self.cli("stream", "--logs", str(directory), success=False)

    def test_no_shared_database_archives_or_links_from_attachment_trees(self):
        self.cli("full")
        site = self.root / "fixture-pitr-a.smartstock.localhost"
        (site / "public/files/link").symlink_to(site / "site_config.json")
        self.cli("checkpoint", "--logs", str(self.logs), success=False)
        self.stub("mariadb", 'print("_fixture\\nother_site")')
        self.cli("full", success=False)
        self.assertFalse((self.root / "remote").exists())

    def test_another_candidate_cannot_reuse_the_base_or_fresh_receipt(self):
        self.cli("full")
        saved = self.cli("checkpoint", "--logs", str(self.logs))
        self.assertEqual(json.loads(saved.stdout)["revision"], "b" * 40)
        self.args[-1] = "c" * 40
        self.cli("check", success=False)
        self.cli("stream", "--logs", str(self.root / "wrong-revision"), success=False)
