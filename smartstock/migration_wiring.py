"""SS-20 (#56) migration / acceptance wiring: strict rows, fail-closed config.

Authored fresh for the wiring slice on top of ``migration_validation``
(which sits on ``migration_rules.preflight``). Site config keys (all
fail-closed, default-off):

- ``smartstock_migration_operators``: operator ids allowed to run
  rehearsal previews; unconfigured means nobody may.
- ``smartstock_migration_rehearsal_sites``: isolated target sites a
  rehearsal may address; unconfigured means no site is a valid target.
- ``smartstock_migration_candidate_revision``: the immutable release
  candidate under rehearsal; evidence recorded against any other
  revision never counts toward this candidate.

Previews/decisions only: nothing here imports data, writes to a site,
sends customer communications, charges anyone or authorises cutover.
Outbound communications must be explicitly disabled for a rehearsal
preview, and a green release gate is evidence for the named decision
owners, never permission to launch.
"""

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

from smartstock.migration_validation import (
    CRITERION_STATUSES,
    RELEASE_CRITERIA,
    opening_company_balances,
    reconcile_company_balances,
    reconcile_opening_stock,
    release_gate_with_migration,
    validate_migration,
)

_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,127}$")
_REVISION_RE = re.compile(r"^[0-9a-f]{7,64}$")
E2E_JOURNEYS = tuple(f"E2E-{n:03d}" for n in range(1, 31))
APPROVAL_KINDS = ("engineering", "operational", "financial", "commercial")
# Ordered, resumable import sections: identity before catalog before stock.
IMPORT_ORDER = ("users", "companies", "memberships", "products",
                "warehouses", "locations", "opening_stock")


class MigrationWiringError(ValueError):
    """Raised with a stable machine-readable code."""


def _ident(value, field):
    if not isinstance(value, str) or not _IDENT_RE.match(value):
        raise MigrationWiringError(f"invalid_{field}")
    return value


def _config_ids(config, key):
    if not isinstance(config, dict):
        return frozenset()
    value = config.get(key)
    if not isinstance(value, (list, tuple)):
        return frozenset()
    return frozenset(v for v in value if isinstance(v, str) and _IDENT_RE.match(v))


def _candidate(config):
    value = config.get("smartstock_migration_candidate_revision") \
        if isinstance(config, dict) else None
    return value if isinstance(value, str) and _REVISION_RE.match(value) else None


def _authorize(config, operator, site):
    """Fail-closed rehearsal gate: known operator, isolated target site."""
    _ident(operator, "operator")
    _ident(site, "site")
    if operator not in _config_ids(config, "smartstock_migration_operators"):
        raise MigrationWiringError("operator_not_configured")
    if site not in _config_ids(config, "smartstock_migration_rehearsal_sites"):
        raise MigrationWiringError("site_not_rehearsal_target")
    if _candidate(config) is None:
        raise MigrationWiringError("candidate_revision_not_configured")


def _decimal(value, field):
    if isinstance(value, bool) or isinstance(value, float):
        raise MigrationWiringError(f"invalid_{field}")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise MigrationWiringError(f"invalid_{field}") from None
    if not number.is_finite():
        raise MigrationWiringError(f"invalid_{field}")
    return number


def _count(value, field):
    if type(value) is not int or value < 0:
        raise MigrationWiringError(f"invalid_{field}")
    return value


def export_fingerprint(export):
    """Stable checksum of an export, so reruns resume the same data."""
    if not isinstance(export, dict):
        raise MigrationWiringError("invalid_export")
    try:
        canonical = json.dumps(export, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False)
    except (TypeError, ValueError):
        raise MigrationWiringError("invalid_export") from None
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def rehearsal_preview(config, operator, site, export, *,
                      outbound_disabled, require_opening_stock=False):
    """Validate an export for an isolated rehearsal; imports nothing."""
    _authorize(config, operator, site)
    if outbound_disabled is not True:
        raise MigrationWiringError("outbound_communications_not_disabled")
    validation = validate_migration(
        export, require_opening_stock=require_opening_stock)
    return {
        "candidate_revision": _candidate(config),
        "site": site,
        "fingerprint": export_fingerprint(export),
        "ok": validation.ok,
        "errors": validation.errors,
        "error_counts": validation.error_counts,
        "warnings": validation.warnings,
        "record_counts": validation.record_counts,
        "opening_stock_rows": validation.opening_stock_rows,
        "import_order": tuple(s for s in IMPORT_ORDER
                              if validation.record_counts.get(s)),
        "resumable": True,
    }


def opening_reconciliation_preview(config, operator, site,
                                   expected_rows, observed_rows,
                                   observed_balances=None):
    """Opening stock + balance reconciliation against an independent readback."""
    _authorize(config, operator, site)
    opening = reconcile_opening_stock(expected_rows, observed_rows)
    balances = None
    if observed_balances is not None:
        try:
            expected_balances = opening_company_balances(expected_rows)
        except ValueError:
            expected_balances = None
        balances = reconcile_company_balances(expected_balances or {},
                                              observed_balances)
    return {
        "candidate_revision": _candidate(config),
        "ok": opening.ok and (balances is None or balances.ok),
        "opening": opening.summary(),
        "balances_ok": None if balances is None else balances.ok,
        "balance_discrepancies": () if balances is None
        else balances.discrepancies,
    }


def _evidence_rows(rows, known, field):
    """Strict evidence rows -> {id: {status, evidence}}; unknown ids block."""
    if not isinstance(rows, (list, tuple)):
        raise MigrationWiringError(f"invalid_{field}")
    evidence, seen = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            raise MigrationWiringError(f"invalid_{field}")
        ident = row.get("id")
        if not isinstance(ident, str) or not ident or ident in seen:
            raise MigrationWiringError(f"invalid_{field}")
        seen.add(ident)
        status = row.get("status")
        if status not in CRITERION_STATUSES:
            raise MigrationWiringError(f"invalid_{field}")
        ref = row.get("evidence")
        if ref is not None and not (isinstance(ref, str) and ref.strip()):
            raise MigrationWiringError(f"invalid_{field}")
        revision = row.get("candidate_revision")
        if revision is not None and not (
                isinstance(revision, str) and _REVISION_RE.match(revision)):
            raise MigrationWiringError(f"invalid_{field}")
        evidence[ident] = {"status": status, "evidence": ref,
                           "candidate_revision": revision}
    return evidence


def e2e_suite_preview(config, operator, site, rows):
    """Mandatory E2E-001..030 checklist; every journey needs evidence."""
    _authorize(config, operator, site)
    candidate = _candidate(config)
    evidence = _evidence_rows(rows, E2E_JOURNEYS, "e2e_rows")
    blockers = []
    for journey in E2E_JOURNEYS:
        entry = evidence.get(journey)
        if entry is None:
            blockers.append((journey, "untested", "journey_missing"))
        elif entry["candidate_revision"] != candidate:
            blockers.append((journey, "untested", "wrong_candidate_revision"))
        elif entry["status"] != "passed":
            blockers.append((journey, entry["status"],
                             f"journey_{entry['status']}"))
        elif not entry["evidence"]:
            blockers.append((journey, "untested", "evidence_reference_required"))
    for ident in sorted(set(evidence) - set(E2E_JOURNEYS)):
        blockers.append((ident, "untested", "unknown_journey"))
    return {"candidate_revision": candidate, "ready": not blockers,
            "passed": tuple(j for j in E2E_JOURNEYS
                            if j not in {b[0] for b in blockers}),
            "blockers": tuple(blockers)}


def release_gate_preview(config, operator, site, rows, export,
                         expected_rows, observed_rows,
                         observed_balances=None):
    """Release gate with migration/opening taken from the real checks.

    Evidence recorded against another candidate revision is dropped, so
    a previous candidate's passes can never green this one.
    """
    _authorize(config, operator, site)
    candidate = _candidate(config)
    raw = _evidence_rows(rows, RELEASE_CRITERIA, "evidence_rows")
    evidence = {ident: {"status": e["status"], "evidence": e["evidence"]}
                for ident, e in raw.items()
                if e["candidate_revision"] == candidate}
    validation = validate_migration(export, require_opening_stock=True)
    opening = reconcile_opening_stock(expected_rows, observed_rows)
    balances = None
    if observed_balances is not None:
        try:
            expected_balances = opening_company_balances(expected_rows)
        except ValueError:
            expected_balances = {}
        balances = reconcile_company_balances(expected_balances,
                                              observed_balances)
    gate = release_gate_with_migration(evidence, validation, opening, balances)
    return {"candidate_revision": candidate, "ready": gate.ready,
            "passed": gate.passed, "blockers": gate.blockers,
            "statuses": gate.statuses,
            "authorises_launch": False}


def commercial_acceptance_preview(config, operator, site, metrics):
    """Commercial targets: measured, never assumed; missing data blocks."""
    _authorize(config, operator, site)
    if not isinstance(metrics, dict):
        raise MigrationWiringError("invalid_metrics")
    baseline_weeks = _count(metrics.get("baseline_weeks"), "baseline_weeks")
    evaluation_weeks = _count(metrics.get("evaluation_weeks"),
                              "evaluation_weeks")
    stocked_orders = _count(metrics.get("stocked_orders"), "stocked_orders")
    builds = _count(metrics.get("builds"), "builds")
    base_pick = _decimal(metrics.get("baseline_median_pick_seconds"),
                         "baseline_median_pick_seconds")
    eval_pick = _decimal(metrics.get("evaluation_median_pick_seconds"),
                         "evaluation_median_pick_seconds")
    base_err = _decimal(metrics.get("baseline_error_rate"), "baseline_error_rate")
    eval_err = _decimal(metrics.get("evaluation_error_rate"),
                        "evaluation_error_rate")
    base_var = _decimal(metrics.get("baseline_inventory_variance"),
                        "baseline_inventory_variance")
    eval_var = _decimal(metrics.get("evaluation_inventory_variance"),
                        "evaluation_inventory_variance")
    savings = _decimal(metrics.get("monthly_savings_cents"),
                       "monthly_savings_cents")
    subscription = _decimal(metrics.get("monthly_subscription_cents"),
                            "monthly_subscription_cents")
    if min(base_pick, eval_pick, subscription) <= 0 or \
            min(base_err, eval_err, base_var, eval_var, savings) < 0:
        raise MigrationWiringError("invalid_metrics")
    improvement = (base_pick - eval_pick) / base_pick
    checks = {
        "two_baseline_weeks": baseline_weeks >= 2,
        "four_evaluation_weeks": evaluation_weeks >= 4,
        "hundred_stocked_orders": stocked_orders >= 100,
        "ten_builds": builds >= 10,
        "picking_30pct_faster": improvement >= Decimal("0.30"),
        "errors_not_worse": eval_err <= base_err,
        "variance_not_worse": eval_var <= base_var,
        "savings_3x_subscription": savings >= 3 * subscription,
    }
    return {"candidate_revision": _candidate(config),
            "ready": all(checks.values()), "checks": checks,
            "picking_improvement": improvement,
            "blockers": tuple(k for k, ok in checks.items() if not ok)}


def cutover_readiness_preview(config, operator, site, plan):
    """Cutover/rollback rehearsal readiness; separate approvals required."""
    _authorize(config, operator, site)
    if not isinstance(plan, dict):
        raise MigrationWiringError("invalid_plan")
    blockers = []
    if plan.get("source_export_approved") is not True:
        blockers.append("source_export_not_approved")
    if plan.get("source_backup_verified") is not True:
        blockers.append("source_backup_not_verified")
    if plan.get("rollback_rehearsed") is not True:
        blockers.append("rollback_not_rehearsed")
    if plan.get("outbound_disabled") is not True:
        blockers.append("outbound_communications_not_disabled")
    approvals = plan.get("approvals")
    approvers = {}
    if isinstance(approvals, dict):
        for kind in APPROVAL_KINDS:
            who = approvals.get(kind)
            if isinstance(who, str) and _IDENT_RE.match(who):
                approvers[kind] = who
    for kind in APPROVAL_KINDS:
        if kind not in approvers:
            blockers.append(f"{kind}_approval_missing")
    if len(set(approvers.values())) != len(approvers):
        # One person cannot hold two of the separate approval records.
        blockers.append("approvals_not_separate")
    return {"candidate_revision": _candidate(config),
            "ready": not blockers, "blockers": tuple(blockers),
            "approvals": approvers, "starts_production_writes": False}
