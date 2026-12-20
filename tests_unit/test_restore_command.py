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
rm -f source-profitability-checked restored-profitability-checked backup-written destination-migrated tracked-po-seeded
exec "$@"
''')
            bench = fake / "bench"
            bench.write_text('''#!/usr/bin/env bash
set -euo pipefail
site=
if [[ $1 == --site ]]; then site=$2; shift 2; fi
case "$1" in
    execute)
        if [[ $2 == smartstock.restore_fixture.verify_profitability_preview_disabled ]]; then
            if [[ $site == fixture-* ]]; then
                [[ ! -f backup-written && ${SOURCE_PROFITABILITY_CONFIGURED:-0} == 0 ]]
                touch source-profitability-checked
            else
                [[ -f destination-migrated && ${RESTORED_PROFITABILITY_CONFIGURED:-0} == 0 ]]
                touch restored-profitability-checked
            fi
        elif [[ $2 == smartstock.restore_putaway_fixture.seed_putaway ]]; then
            touch putaway-seeded
        elif [[ $2 == smartstock.restore_tracked_fixture.seed_tracked ]]; then
            touch tracked-seeded
        elif [[ $2 == smartstock.restore_tracked_fixture.seed_tracked_purchase_orders ]]; then
            touch tracked-po-seeded
        elif [[ $2 == smartstock.restore_fixture.snapshot ]]; then
            [[ -f putaway-seeded && -f tracked-seeded && -f tracked-po-seeded ]]
            if [[ $site == restore-* ]]; then [[ -f restored-profitability-checked ]]; fi
            linked_hash=original-links
            tracked_po_hash=original-po-links
            allocation_hash=original-allocation
            receivable_hash=original-receivables
            preview_disabled=true
            supplier_credit_hash=original-credit-ledger
            supplier_preview_disabled=true
            if [[ $site == restore-* ]]; then
                linked_hash=${RESTORED_LINKS_HASH:-$linked_hash}
                tracked_po_hash=${RESTORED_TRACKED_PO_HASH:-$tracked_po_hash}
                allocation_hash=${RESTORED_ALLOCATION_HASH:-$allocation_hash}
                receivable_hash=${RESTORED_RECEIVABLE_HASH:-$receivable_hash}
                preview_disabled=${RESTORED_PREVIEW_DISABLED:-$preview_disabled}
                supplier_credit_hash=${RESTORED_SUPPLIER_CREDIT_HASH:-$supplier_credit_hash}
                supplier_preview_disabled=${RESTORED_SUPPLIER_PREVIEW_DISABLED:-$supplier_preview_disabled}
            fi
            receivable=""
            [[ $3 == --kwargs ]]
            # The pinned bench command expects a Python kwargs expression. Literal evaluation
            # here checks that contract without executing arbitrary expressions in the harness.
            include_receivables=$(python3 -c 'import ast,sys; value=ast.literal_eval(sys.argv[1])["include_receivables"]; assert isinstance(value, bool); print(int(value))' "$4")
            if [[ $include_receivables == 1 && ${INCLUDE_RECEIVABLE_EVIDENCE:-1} == 1 ]]; then
                printf -v receivable ',"receivable_evidence":{"invoice":{"count":1},"ledger":{"count":4,"sha256":"%s"},"preview_disabled":%s}' "$receivable_hash" "$preview_disabled"
            fi
            supplier_credit=""
            include_supplier_credit=$(python3 -c 'import ast,sys; value=ast.literal_eval(sys.argv[1])["include_supplier_credit"]; assert isinstance(value, bool); print(int(value))' "$4")
            if [[ $include_supplier_credit == 1 && ${INCLUDE_SUPPLIER_CREDIT_EVIDENCE:-1} == 1 ]]; then
                printf -v supplier_credit ',"supplier_credit_evidence":{"invoices":{"count":2},"ledger":{"count":2,"sha256":"%s"},"preview_disabled":%s}' "$supplier_credit_hash" "$supplier_preview_disabled"
            fi
            printf '{"supplier_evidence":{"native_bill_lots":{"count":2},"price_proposals":{"count":1},"native_payment_allocations":{"count":1,"sha256":"%s"}},"putaway_evidence":{"count":%s},"tracked_evidence":{"count":%s,"sha256":"%s"},"tracked_purchase_order_evidence":{"count":%s,"sha256":"%s"}%s%s}\\n' "$allocation_hash" "${PUTAWAY_ROWS:-1}" "${TRACKED_ROWS:-2}" "$linked_hash" "${TRACKED_PO_ROWS:-2}" "$tracked_po_hash" "$receivable" "$supplier_credit"
        fi
        ;;
    backup)
        [[ -f source-profitability-checked && -f tracked-po-seeded ]]
        touch backup-written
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
    migrate) touch destination-migrated ;;
    new-site|drop-site) ;;
    *) exit 22 ;;
esac
''')
            compose.chmod(0o700)
            bench.chmod(0o700)
            completed = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True, text=True, timeout=15,
                                       env={**os.environ, "SMARTSTOCK_REQUIRE_RECEIVABLES": "1",
                                            "SMARTSTOCK_REQUIRE_SUPPLIER_CREDIT": "1"})
            self.assertEqual(completed.returncode, 0, completed.stderr)
            marker = "PASS profitability rehearsal settings are absent before backup and after restore"
            self.assertIn(marker, completed.stdout)
            for variable in ("SOURCE_PROFITABILITY_CONFIGURED", "RESTORED_PROFITABILITY_CONFIGURED"):
                with self.subTest(variable=variable):
                    blocked = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True,
                                             text=True, timeout=15, env={**os.environ, variable: "1"})
                    self.assertNotEqual(blocked.returncode, 0)
                    self.assertNotIn(marker, blocked.stdout)
                    self.assertEqual((fake / "backup-written").exists(), variable.startswith("RESTORED_"))
            self.assertIn("PASS restored site has an empty background queue", completed.stdout)
            self.assertIn("2 invoice lot links, 1 price proposal records", completed.stdout)
            self.assertIn("PASS supplier payment allocation snapshot: 1 exact posted allocations", completed.stdout)
            self.assertIn("PASS supplier credit restore preserves the original bill and independent ledger while preview stays disabled",
                          completed.stdout)
            self.assertNotIn("-qsynthetic-test-key==", completed.stdout + completed.stderr)
            self.assertIn("PASS put-away evidence snapshot: 1 register record", completed.stdout)
            empty = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True, text=True, timeout=15,
                                   env={**os.environ, "PUTAWAY_ROWS": "0"})
            self.assertNotEqual(empty.returncode, 0)
            self.assertIn("Missing populated put-away evidence", empty.stderr)
            self.assertNotIn("PASS put-away evidence snapshot", empty.stdout)

            self.assertIn("PASS tracked evidence snapshot: 2 native serial–lot links verified", completed.stdout)
            self.assertIn("PASS tracked purchase order restore: two exact receipt lines", completed.stdout)
            self.assertIn("PASS receivables restore preserves invoice and exact dated allocations while preview stays disabled", completed.stdout)
            stock_only = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True, text=True, timeout=15,
                                        env={**os.environ, "INCLUDE_RECEIVABLE_EVIDENCE": "0"})
            self.assertEqual(stock_only.returncode, 0, stock_only.stderr)
            self.assertIn("PASS restored site has an empty background queue", stock_only.stdout)
            self.assertNotIn("PASS receivables restore", stock_only.stdout)
            required = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True, text=True, timeout=15,
                                      env={**os.environ, "INCLUDE_RECEIVABLE_EVIDENCE": "0", "SMARTSTOCK_REQUIRE_RECEIVABLES": "1"})
            self.assertNotEqual(required.returncode, 0)
            self.assertIn("Missing required native receivables restore evidence", required.stderr)
            self.assertNotIn("PASS restored site has an empty background queue", required.stdout)
            no_credit = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True, text=True, timeout=15,
                                       env={**os.environ, "INCLUDE_SUPPLIER_CREDIT_EVIDENCE": "0",
                                            "SMARTSTOCK_REQUIRE_SUPPLIER_CREDIT": "1"})
            self.assertNotEqual(no_credit.returncode, 0)
            self.assertIn("Missing required native supplier credit restore evidence", no_credit.stderr)
            self.assertNotIn("PASS restored site has an empty background queue", no_credit.stdout)
            for overrides, reason in (
                ({"TRACKED_ROWS": "0"}, "Missing restored native serial–lot links"),
                ({"RESTORED_LINKS_HASH": "different-links"}, "different-links"),
                ({"TRACKED_PO_ROWS": "1"}, "Missing restored tracked purchase orders"),
                ({"RESTORED_TRACKED_PO_HASH": "wrong-order-line-evidence"}, "wrong-order-line-evidence"),
                ({"RESTORED_ALLOCATION_HASH": "same-count-different-payment"}, "same-count-different-payment"),
                ({"RESTORED_RECEIVABLE_HASH": "same-count-different-receivable"}, "same-count-different-receivable"),
                ({"RESTORED_PREVIEW_DISABLED": "false"}, '"preview_disabled":false'),
                ({"RESTORED_SUPPLIER_CREDIT_HASH": "same-count-wrong-credit"}, "same-count-wrong-credit"),
                ({"RESTORED_SUPPLIER_PREVIEW_DISABLED": "false"}, '"preview_disabled":false'),
            ):
                with self.subTest(overrides=overrides):
                    failed = subprocess.run([str(fake / "verify-restore"), "ci"], capture_output=True,
                                            text=True, timeout=15, env={**os.environ, "SMARTSTOCK_REQUIRE_RECEIVABLES": "1",
                                                 "SMARTSTOCK_REQUIRE_SUPPLIER_CREDIT": "1", **overrides})
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertIn(reason, failed.stderr + failed.stdout)
                    self.assertNotIn("PASS tracked evidence snapshot", failed.stdout)
