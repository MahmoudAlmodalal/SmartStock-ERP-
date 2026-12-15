import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from smartstock.pilot import MAX_EVIDENCE_BYTES, example


ROOT = Path(__file__).resolve().parents[1]


class PilotEvidenceCliTests(unittest.TestCase):
    def run_cli(self, path):
        return subprocess.run([sys.executable, "-m", "smartstock.pilot", str(path)], cwd=ROOT,
                              capture_output=True, text=True, timeout=10)

    def test_accepts_unambiguous_bom_input(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "evidence.json"
            path.write_text(json.dumps(example()), encoding="utf-8-sig")
            result = self.run_cli(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["commercial_outcome"], "rehearsal_only")

    def test_ambiguous_or_unreadable_input_does_not_leak_field_names_or_path(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "PRIVATE-EVIDENCE-PATH.json"
            cases = (
                (None, "Could not read the evidence file"),
                (b'{"source":"synthetic","source":"observed"}', "Repeated JSON field"),
                (b'{"checks":{"PRIVATE-KEY":false,"PRIVATE-KEY":true}}', "Repeated JSON field"),
                (b'{"unrecognized":NaN}', "Non-finite JSON value"),
                (b'{"unrecognized":-Infinity}', "Non-finite JSON value"),
                (b'{"unrecognized":1e500}', "Non-finite JSON value"),
                (b'[' * 2000 + b']' * 2000, "Expected a UTF-8 pilot evidence JSON object"),
                (b' ' * (MAX_EVIDENCE_BYTES + 1), "Evidence exceeds 10 MiB"),
            )
            for raw, error in cases:
                with self.subTest(error=error):
                    if raw is not None:
                        path.write_bytes(raw)
                    result = self.run_cli(path)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(error, result.stderr)
                    self.assertNotIn("PRIVATE-", result.stderr)

    def test_repeated_order_never_dumps_its_reference(self):
        record = example()
        record["pilot"]["orders"][0]["ref"] = "PRIVATE-ORDER-REFERENCE"
        record["pilot"]["orders"][1]["ref"] = "PRIVATE-ORDER-REFERENCE"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "pilot.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            result = self.run_cli(path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Duplicate order or unknown workflow", result.stderr)
        self.assertNotIn("PRIVATE-", result.stderr)
        self.assertEqual(result.stdout, "")
