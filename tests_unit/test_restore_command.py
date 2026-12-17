"""Exercise the real restore driver with an option-like synthetic backup key."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class TestRestoreCommand(unittest.TestCase):
    def test_restore_passes_a_leading_dash_key_without_logging_it(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory)
            shutil.copy2(root / "runtime" / "verify-restore", fake / "verify-restore")
            compose = fake / "compose"
            compose.write_text('''#!/usr/bin/env bash
set -euo pipefail
[[ $1 == run && $2 == --rm && $3 == -T && $4 == bench ]]
shift 4
export PATH="$PWD:$PATH" DB_ROOT_PASSWORD=synthetic ADMIN_PASSWORD=synthetic
exec "$@"
''')
            bench = fake / "bench"
            bench.write_text('''#!/usr/bin/env bash
set -euo pipefail
site=
if [[ $1 == --site ]]; then site=$2; shift 2; fi
case "$1" in
    execute)
        if [[ $2 == smartstock.restore_putaway_fixture.seed_putaway ]]; then
            touch putaway-seeded
        elif [[ $2 == smartstock.restore_tracked_fixture.seed_tracked ]]; then
            touch tracked-seeded
        elif [[ $2 == smartstock.restore_fixture.snapshot ]]; then
            [[ -f putaway-seeded && -f tracked-seeded ]]
            linked_hash=original-links
            allocation_hash=original-allocation
            if [[ $site == restore-* ]]; then
                linked_hash=${RESTORED_LINKS_HASH:-$linked_hash}
                allocation_hash=${RESTORED_ALLOCATION_HASH:-$allocation_hash}
            fi
            printf '{"supplier_evidence":{"native_bill_lots":{"count":2},"price_proposals":{"count":1},"native_payment_allocations":{"count":1,"sha256":"%s"}},"putaway_evidence":{"count":%s},"tracked_evidence":{"count":%s,"sha256":"%s"}}\n' "$allocation_hash" "${PUTAWAY_ROWS:-1}" "${TRACKED_ROWS:-2}" "$linked_hash"
        fi
        ;;
    backup)
        while [[ $# -gt 1 && $1 != --backup-path-conf ]]; do shift; done
        [[ $1 == --backup-path-conf ]]
        printf '%s\\n' '{"encryption_key":"-qsynthetic-test-key=="}' > "$2"
        ;;
    set-config)
        if [[ $2 == -p ]]; then exit 0; fi
        [[ $# == 4 && $2 == -- && $3 == encryption_key && $4 == '-qsynthetic-test-key==' ]]
        touch key-as-value
        ;;
    restore) [[ -f key-as-value ]]; ;;
    new-site|migrate|drop-site) ;;
    *) exit 22 ;;
esac
''')
            compose.chmod(0o700)
            bench.chmod(0o700)
            completed = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True, text=True, timeout=15)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("PASS restored site has an empty background queue", completed.stdout)
            self.assertIn("2 invoice lot links, 1 price proposal records", completed.stdout)
            self.assertIn("PASS supplier payment allocation snapshot: 1 exact posted allocations", completed.stdout)
            self.assertNotIn("-qsynthetic-test-key==", completed.stdout + completed.stderr)
            self.assertIn("PASS put-away evidence snapshot: 1 register record", completed.stdout)
            empty = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True, text=True, timeout=15,
                                   env={**os.environ, "PUTAWAY_ROWS": "0"})
            self.assertNotEqual(empty.returncode, 0)
            self.assertIn("Missing populated put-away evidence", empty.stderr)
            self.assertNotIn("PASS put-away evidence snapshot", empty.stdout)

            self.assertIn("PASS tracked evidence snapshot: 2 native serial–lot links verified", completed.stdout)
            for overrides, reason in (
                ({"TRACKED_ROWS": "0"}, "Missing restored native serial–lot links"),
                ({"RESTORED_LINKS_HASH": "different-links"}, "different-links"),
                ({"RESTORED_ALLOCATION_HASH": "same-count-different-payment"}, "same-count-different-payment"),
            ):
                with self.subTest(overrides=overrides):
                    failed = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True,
                                            text=True, timeout=15, env={**os.environ, **overrides})
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertIn(reason, failed.stderr + failed.stdout)
                    self.assertNotIn("PASS tracked evidence snapshot", failed.stdout)
