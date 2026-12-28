"""Build a candidate-specific SS-00/SS-20 report without changing the baseline."""

import argparse
import csv
import json
import re
from pathlib import Path

from smartstock.api_wiring import ENDPOINTS
from smartstock.migration_validation import CRITERION_STATUSES, RELEASE_CRITERIA
from smartstock.migration_wiring import APPROVAL_KINDS, E2E_JOURNEYS

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "docs/market-readiness"

# Starting points for the P0 reviewer, separate from the preview registry.
APPLICATION = {
    36: ["tools/product_trace.py", "tests_unit/test_scenario_register.py"],
    37: ["smartstock/access.py", "smartstock/members.py", "smartstock/test_members.py",
         "smartstock/approval_wiring.py", "tests_unit/test_branch_approval.py"],
    38: ["smartstock/catalog.py", "smartstock/test_catalog.py", "smartstock/test_catalog_cartons.py"],
    39: ["smartstock/suppliers.py", "smartstock/test_suppliers.py"],
    40: ["smartstock/receipts.py", "smartstock/putaway_operator.py", "smartstock/test_receipts.py",
         "smartstock/test_putaway_operator.py"],
    41: ["smartstock/transfer_operations.py", "tests_unit/test_transfer_operations.py",
         "smartstock/test_transfer_operations.py"],
    42: ["smartstock/stock_count.py", "smartstock/test_stock_count.py"],
    43: ["smartstock/orders.py", "smartstock/test_orders.py"],
    44: ["smartstock/picking.py", "smartstock/test_picking.py", "smartstock/test_carrier_labels.py"],
    45: ["smartstock/assembly.py", "smartstock/test_assembly.py"],
    46: ["smartstock/repairs.py", "smartstock/test_repairs.py"],
    47: ["smartstock/shipment_returns.py", "smartstock/test_invoice.py"],
    48: ["smartstock/invoice.py", "smartstock/test_customer_payments.py"],
    49: ["smartstock/pos_register.py", "tests_unit/test_pos_register.py", "frontend/src/Pos.test.ts",
         "smartstock/test_pos_register.py"],
    50: ["smartstock/datev.py", "tests_unit/test_datev_reconciliation.py",
         "docs/market-readiness/FISCAL_REHEARSAL.md"],
    51: ["smartstock/operations_report.py", "frontend/src/Reports.test.ts", "smartstock/test_stock_documents.py"],
    52: ["smartstock/customer_portal.py", "smartstock/test_customer_portal.py",
         "smartstock/notifications.py", "smartstock/test_notifications.py"],
    53: ["frontend/src/i18n.ts", "frontend/src/i18n.test.ts", "frontend/e2e/workspace-layout.mjs"],
    54: ["runtime/verify-restore", "smartstock/security_recovery.py", "tests_unit/test_security_recovery.py",
         "runtime/recovery_snapshot.py", "tests_unit/test_recovery_snapshot.py"],
    55: ["smartstock/subscriptions.py", "smartstock/test_subscriptions.py"],
    56: ["smartstock/migration.py", "smartstock/test_migration.py", "tests_unit/test_release_report.py"],
}

# Ordered exactly as the mandatory end-to-end journeys in GitHub #56.
JOURNEYS = (
    (4, "Purchase, receive, sell and collect cash"),
    (3, "Partial receipt, damage and supplier price amendment"),
    (5, "Reserve the final unit from another branch"),
    (5, "Damage during inter-warehouse transportation"),
    (9, "Custom PC order with an advance"),
    (9, "Failed component and rejected replacement"),
    (9, "Cancel an assembly after work begins"),
    (7, "Partial dispatch and cancellation of the remainder"),
    (13, "Mixed cash and card payment"),
    (13, "Confirmed card payment with lost response"),
    (11, "Product return after shift closure"),
    (14, "Return after accounting export"),
    (11, "Exchange for a more expensive product"),
    (10, "Warranty repair"),
    (10, "Repair declined after diagnosis"),
    (6, "Physical count below reserved quantity"),
    (5, "Concurrent attempts to sell the last unit"),
    (1, "Access revoked during an operation"),
    (7, "Duplicate marketplace import"),
    (8, "Interrupted carrier label purchase"),
    (1, "Company switching during a save"),
    (18, "Disaster recovery with pending operations"),
    (14, "Partial DATEV import failure"),
    (13, "Full two-branch daily close"),
    (19, "Subscription expiry and expansion limits"),
    (6, "Receiving during an inventory count"),
    (16, "Unauthorized customer account access"),
    (3, "Supplier return after price-only credit"),
    (10, "Component replacement after assembled-device sale"),
    (17, "Complete operations in DE, EN and AR"),
)

EXTERNAL = {
    "cashier_fiscal": "provider_acceptance",
    "accounting_tax": "finance_acceptance",
    "accessibility_devices": "device_acceptance",
    "commercial_decision": "commercial_acceptance",
}


def _inventory(name):
    with (INVENTORY / name).open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _scenarios():
    trace = {row["id"]: row for row in _inventory("REQUIREMENTS_TRACEABILITY_MATRIX.csv")}
    methods = {row["method"] for row in _inventory("API_INVENTORY.csv")}
    scenarios = {}
    for row in _inventory("SCENARIO_REGISTER.csv"):
        key = row["scenario_id"]
        if row["capture_id"]:
            pointers = trace.pop(row["capture_id"])
            paths = [pointers["area_ui"], *pointers["candidate_tests"].split("|")]
            endpoints = pointers["candidate_endpoints"].split("|") if pointers["candidate_endpoints"] else []
            surface = "developer_preview" if row["area"] == "Put-away preview" else "application"
        else:
            paths = row["evidence_ref"].split("; candidate: ")[1].split("; ")
            endpoints = []
            surface = "reconciliation"
        if not methods.issuperset(endpoints) or not all((ROOT / path).is_file() for path in paths):
            raise ValueError(f"Stale scenario pointer for {key}")
        if key in scenarios:
            raise ValueError(f"Duplicate scenario {key}")
        scenarios[key] = {
            "title": row["title"],
            "priority": row["priority"],
            "spec": f"SS-{int(row['spec_issue'][1:]) - 36:02d}",
            "baseline_implementation": row["implementation_status"],
            "paths": paths,
            "endpoints": endpoints,
            "surface": surface,
            "required_source": {
                "application": "browser_review",
                "developer_preview": "preview_review",
                "reconciliation": "criterion_review",
            }[surface],
            "status": "untested",
        }
    if trace or len(scenarios) != 740:
        raise ValueError("Incomplete scenario register")
    return scenarios


def _ref(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,179}", value)


def _merge(records, commit, image, entries):
    seen = set()
    approvals = set()
    for record in records:
        if not isinstance(record, dict):
            raise TypeError("Expected an evidence object")
        key = record.get("id")
        if not isinstance(key, str) or key not in entries or key in seen:
            raise ValueError("Unknown or duplicate evidence ID")
        seen.add(key)
        if record.get("candidate_revision") != commit or record.get("image_digest") != image:
            raise ValueError(f"Wrong candidate for {key}")
        status = record.get("status")
        if status not in (*CRITERION_STATUSES, "skipped") or record.get("environment") not in ("ci", "rehearsal", "staging"):
            raise ValueError(f"Invalid status or environment for {key}")
        if not _ref(record.get("evidence")):
            raise ValueError(f"Missing evidence reference for {key}")
        entry = entries[key]
        if status == "passed":
            if record.get("source") != entry["required_source"]:
                raise ValueError(f"Wrong evidence source for {key}")
            if (key in EXTERNAL or key.startswith("approval_")) and record["environment"] == "ci":
                raise ValueError(f"CI cannot supply sign-off for {key}")
            if key.startswith("approval_"):
                if record["evidence"] in approvals:
                    raise ValueError(f"Separate sign-off reference required for {key}")
                approvals.add(record["evidence"])
            if key in E2E_JOURNEYS:
                if not _ref(record.get("readback")) or record["readback"] == record["evidence"]:
                    raise ValueError(f"Independent ERPNext readback required for {key}")
                entry["readback"] = record["readback"]
        entry.update(status=status, evidence=record["evidence"], environment=record["environment"])


def candidate_report(commit, image, records):
    """Check reference coverage for one candidate. The reviewer verifies the artefacts."""
    if not isinstance(commit, str) or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Expected the full Git commit hash")
    if not isinstance(image, str) or not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise ValueError("Expected the candidate image manifest digest")
    if not isinstance(records, list):
        raise TypeError("Expected a list of evidence records")
    journeys = {
        key: {"title": title, "spec": f"SS-{spec:02d}", "status": "untested", "required_source": "browser_erpnext"}
        for key, (spec, title) in zip(E2E_JOURNEYS, JOURNEYS, strict=True)
    }
    previews = {entry.issue: entry.module for entry in ENDPOINTS}
    specs = {}
    for issue, paths in APPLICATION.items():
        module = previews.get(issue)
        specs[f"SS-{issue - 36:02d}"] = {
            "issue": issue, "status": "untested", "required_source": "spec_review",
            "application": paths.copy(),
            "preview": [f"smartstock/{module}.py", f"tests_unit/test_{module}.py"] if module else [],
        }
    criteria = {
        key: {"status": "blocked" if key in EXTERNAL else "untested", "required_source": EXTERNAL.get(key, key)}
        for key in RELEASE_CRITERIA
    }
    approvals = {
        f"approval_{kind}": {"status": "blocked", "required_source": f"{kind}_signoff"}
        for kind in APPROVAL_KINDS
    }
    scenarios = _scenarios()
    entries = {**journeys, **specs, **criteria, **scenarios, **approvals}
    _merge(records, commit, image, entries)
    blockers = [
        key for key, entry in entries.items()
        if entry.get("priority", "P0") == "P0" and entry["status"] != "passed"
    ]
    return {
        "candidate_revision": commit, "image_digest": image, "scenarios": scenarios,
        "journeys": journeys, "specifications": specs, "criteria": criteria,
        "approvals": approvals, "blockers": blockers,
        "complete": not blockers, "launch_authorised": False,
    }


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate evidence field")
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True, help="Full Git SHA for this checkout")
    parser.add_argument("--image", required=True, help="Candidate manifest digest (sha256:...)")
    parser.add_argument("--evidence", type=Path, help="Private JSON list of redacted evidence references")
    parser.add_argument("--require-complete", action="store_true", help="Exit 1 when required records are missing")
    args = parser.parse_args()
    records = []
    try:
        if args.evidence:
            with args.evidence.open(encoding="utf-8") as source:
                records = json.load(source, object_pairs_hook=_unique_fields)
        report = candidate_report(args.commit, args.image, records)
    except (OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if args.require_complete and not report["complete"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
