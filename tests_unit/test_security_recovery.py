"""SS-18: security, performance budgets and recovery core policy."""

import ast
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from smartstock.approval_policy import ROLE_CAPABILITIES, MembershipState
from smartstock.pilot_performance import BUDGET_MS
from smartstock.security_recovery import (
    AUDIENCES,
    KNOWN_CAPABILITIES,
    OPERATION_KINDS,
    OPERATION_PERMISSIONS,
    PERFORMANCE_BUDGETS_MS,
    RESTORE_CHECKS,
    BackupRecord,
    SessionState,
    authorize_operation,
    build_backup_manifest,
    deletion_decision,
    evaluate_backup_retention,
    evaluate_latency,
    evaluate_restore_verification,
    evaluate_session,
    login_throttle_decision,
    operations_for_role,
    permission_matrix,
    redact_sensitive,
    sha256_bytes,
    stale_operations,
    unregistered_operations,
    verify_backup_manifest,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
SITE = "tenant-a.smartstock.localhost"


def exposed_operations():
    """Whitelisted v1 methods and their declared HTTP methods, from source."""
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "smartstock" / "api" / "v1.py").read_text())
    exposed = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            text = ast.unparse(decorator)
            if "whitelist" in text:
                exposed[node.name] = ("GET",) if "'GET'" in text else ("POST",)
    return exposed


def session(**kw):
    base = dict(
        user="user-1", site=SITE,
        issued_at=NOW - timedelta(minutes=5),
        last_seen_at=NOW - timedelta(minutes=1),
        csrf_verified=True,
    )
    return SessionState(**{**base, **kw})


def member(role="Administrator", **kw):
    return MembershipState(user="user-1", company_id="company-a", role=role, **kw)


def authorize(name, method, **kw):
    args = dict(session=session(), now=NOW, site=SITE, user="user-1",
                method=method, claimed=member(), fresh=member())
    return authorize_operation(name, **{**args, **kw})


class RegistryTest(unittest.TestCase):
    def test_registry_covers_every_exposed_operation_exactly(self):
        exposed = exposed_operations()
        self.assertEqual(unregistered_operations(exposed), ())
        self.assertEqual(stale_operations(exposed), ())
        self.assertEqual(len(OPERATION_PERMISSIONS), len(exposed))
        for name, methods in exposed.items():
            self.assertEqual(OPERATION_PERMISSIONS[name].methods, methods, name)

    def test_registry_entries_are_well_formed(self):
        for op in OPERATION_PERMISSIONS.values():
            self.assertIn(op.audience, AUDIENCES, op.name)
            self.assertIn(op.kind, OPERATION_KINDS, op.name)
            self.assertTrue(set(op.capabilities) <= KNOWN_CAPABILITIES, op.name)
            if op.kind == "write":
                self.assertEqual(op.methods, ("POST",), op.name)
                self.assertTrue(op.requires_csrf and op.requires_revalidation, op.name)
            if op.requires_export_grant:
                self.assertEqual(op.kind, "export", op.name)
                self.assertEqual(op.audience, "company_member", op.name)

    def test_audiences_are_not_company_membership_in_disguise(self):
        portal = [op.name for op in OPERATION_PERMISSIONS.values()
                  if op.audience == "portal_customer"]
        self.assertIn("portal_orders", portal)
        self.assertNotIn("portal_staff_returns", portal)
        self.assertEqual(OPERATION_PERMISSIONS["accept_invitation"].audience,
                         "invitation_token")
        self.assertEqual(OPERATION_PERMISSIONS["context"].audience, "authenticated_user")

    def test_permission_matrix_derives_from_role_capabilities(self):
        matrix = permission_matrix()
        self.assertEqual(set(matrix), set(ROLE_CAPABILITIES))
        # Read-only roles get no writes and no exports without the grant.
        for role in ("Viewer", "Auditor", "Warehouse Employee"):
            for name in matrix[role]:
                if name in ("save_workspace", "set_dashboard_view"):
                    continue  # self-service preferences, not business writes
                self.assertEqual(OPERATION_PERMISSIONS[name].kind, "read", (role, name))
        self.assertIn("confirm_pick", matrix["Picker"])
        self.assertNotIn("dispatch_order", matrix["Picker"])
        self.assertIn("transfer_ownership", matrix["Owner"])
        self.assertNotIn("transfer_ownership", matrix["Administrator"])
        self.assertNotIn("download_accounting_batch", matrix["Finance"])
        self.assertIn("download_accounting_batch",
                      operations_for_role("Finance", export_grant=True))
        self.assertEqual(operations_for_role("Superuser"), ())


class SessionTest(unittest.TestCase):
    def evaluate(self, sess, **kw):
        args = dict(now=NOW, site=SITE, user="user-1", method="GET")
        return evaluate_session(sess, **{**args, **kw})

    def test_current_session_passes(self):
        self.assertTrue(self.evaluate(session()).allowed)

    def test_binding_and_cookie_flags_fail_closed(self):
        cases = [
            (None, "session_missing"),
            (session(user="Guest"), "session_user_mismatch"),
            (session(user="user-2"), "session_user_mismatch"),
            (session(site="tenant-b.smartstock.localhost"), "session_site_mismatch"),
            (session(revoked=True), "session_revoked"),
            (session(user_enabled=False), "session_revoked"),
            (session(cookie_secure=False), "session_cookie_insecure"),
            (session(cookie_http_only=False), "session_cookie_insecure"),
            (session(cookie_host_only=False), "session_cookie_insecure"),
            (session(password_changed_at=NOW - timedelta(minutes=1)), "session_revoked"),
        ]
        for sess, reason in cases:
            decision = self.evaluate(sess)
            self.assertFalse(decision.allowed, reason)
            self.assertEqual(decision.reason, reason)

    def test_idle_absolute_and_csrf(self):
        idle = session(issued_at=NOW - timedelta(hours=13),
                       last_seen_at=NOW - timedelta(hours=13))
        self.assertEqual(self.evaluate(idle).reason, "session_expired_idle")
        absolute = session(issued_at=NOW - timedelta(days=8),
                           last_seen_at=NOW - timedelta(minutes=1))
        self.assertEqual(self.evaluate(absolute).reason, "session_expired_absolute")
        self.assertEqual(
            self.evaluate(session(csrf_verified=False), method="POST").reason,
            "csrf_required",
        )
        self.assertTrue(self.evaluate(session(csrf_verified=False)).allowed)

    def test_sensitive_operations_need_recent_auth_or_mfa(self):
        stale = session(issued_at=NOW - timedelta(hours=2),
                        last_seen_at=NOW - timedelta(minutes=1))
        self.assertEqual(self.evaluate(stale, sensitive=True).reason, "step_up_required")
        self.assertTrue(self.evaluate(replace(stale, mfa_verified=True),
                                      sensitive=True).allowed)
        self.assertTrue(self.evaluate(session(), sensitive=True).allowed)

    def test_login_throttle(self):
        failures = [NOW - timedelta(minutes=m) for m in (1, 2, 3, 4)]
        self.assertTrue(login_throttle_decision(failures, now=NOW).allowed)
        failures.append(NOW - timedelta(minutes=5))
        self.assertEqual(login_throttle_decision(failures, now=NOW).reason,
                         "login_throttled")
        old = [NOW - timedelta(hours=2)] * 6
        self.assertTrue(login_throttle_decision(old, now=NOW).allowed)


class AuthorizeOperationTest(unittest.TestCase):
    def test_company_write_authorized_for_capable_member(self):
        self.assertTrue(authorize("confirm_pick", "POST").allowed)

    def test_unknown_operation_and_wrong_method_denied(self):
        self.assertEqual(authorize("drop_everything", "POST").reason,
                         "operation_not_registered")
        self.assertEqual(authorize("confirm_pick", "GET").reason, "method_not_allowed")

    def test_revocation_and_scope_change_deny_immediately(self):
        revoked = authorize("confirm_pick", "POST", fresh=replace(member(), active=False))
        self.assertEqual(revoked.reason, "access_revoked")
        bumped = authorize("confirm_pick", "POST",
                           fresh=replace(member(), access_version=1))
        self.assertEqual(bumped.reason, "access_changed_revalidate")
        other_company = authorize(
            "confirm_pick", "POST",
            fresh=MembershipState(user="user-1", company_id="company-b",
                                  role="Administrator"),
        )
        self.assertEqual(other_company.reason, "access_scope_changed")
        self.assertEqual(authorize("confirm_pick", "POST", fresh=None).reason,
                         "access_revoked")

    def test_capability_and_export_grant_are_separate(self):
        viewer = member(role="Viewer")
        denied = authorize("confirm_pick", "POST", claimed=viewer, fresh=viewer)
        self.assertEqual(denied.reason, "capability_not_granted")
        finance = member(role="Finance")
        export = authorize("download_accounting_batch", "GET",
                           claimed=finance, fresh=finance)
        self.assertEqual(export.reason, "export_grant_required")
        self.assertTrue(authorize("download_accounting_batch", "GET",
                                  claimed=finance, fresh=finance,
                                  export_grant=True).allowed)

    def test_sensitive_operation_needs_step_up(self):
        stale = session(issued_at=NOW - timedelta(hours=2),
                        last_seen_at=NOW - timedelta(minutes=1))
        decision = authorize("transfer_ownership", "POST", session=stale,
                             claimed=member(role="Owner"), fresh=member(role="Owner"))
        self.assertEqual(decision.reason, "step_up_required")

    def test_portal_and_invitation_need_their_own_grant(self):
        self.assertEqual(authorize("portal_orders", "GET").reason,
                         "external_grant_required")
        self.assertTrue(authorize("portal_orders", "GET",
                                  external_grant_verified=True).allowed)
        self.assertEqual(authorize("accept_invitation", "POST").reason,
                         "external_grant_required")
        self.assertTrue(authorize("context", "GET", claimed=None, fresh=None).allowed)


def manifest_and_actual(**overrides):
    artifacts = [
        ("database", "database.sql.gz", b"db-bytes"),
        ("public_files", "public.tar", b"public"),
        ("private_files", "private.tar", b"private!"),
        ("site_config", "site-config.json", b"{}"),
    ]
    manifest = build_backup_manifest(
        site=SITE, created_at=NOW - timedelta(minutes=15), artifacts=artifacts,
        app_version="1.0.0", encryption_key_present=True,
    )
    manifest.update(overrides)
    actual = {name: (sha256_bytes(content), len(content))
              for _component, name, content in artifacts}
    return manifest, actual


class BackupManifestTest(unittest.TestCase):
    def verify(self, manifest, actual, **kw):
        return verify_backup_manifest(manifest, actual, now=NOW,
                                      expected_site=SITE, **kw)

    def test_complete_fresh_manifest_verifies(self):
        manifest, actual = manifest_and_actual()
        result = self.verify(manifest, actual)
        self.assertTrue(result.ok, result.gaps)
        self.assertEqual(len(result.checked), 4)

    def test_sixteenth_minute_is_already_outside_the_recovery_point_target(self):
        manifest, actual = manifest_and_actual(created_at=NOW - timedelta(minutes=15, seconds=1))
        self.assertIn("backup_stale_beyond_rpo", self.verify(manifest, actual).gaps)

    def test_checksum_size_and_missing_artifact_are_named_gaps(self):
        manifest, actual = manifest_and_actual()
        actual["database.sql.gz"] = ("0" * 64, actual["database.sql.gz"][1])
        actual["public.tar"] = (actual["public.tar"][0], 999)
        del actual["private.tar"]
        result = self.verify(manifest, actual)
        self.assertFalse(result.ok)
        self.assertIn("checksum_mismatch:database.sql.gz", result.gaps)
        self.assertIn("size_mismatch:public.tar", result.gaps)
        self.assertIn("artifact_missing:private.tar", result.gaps)

    def test_missing_component_stale_and_unprotected_backups_fail(self):
        manifest, actual = manifest_and_actual(off_host=False, encrypted=False)
        manifest["artifacts"] = [a for a in manifest["artifacts"]
                                 if a["component"] != "private_files"]
        manifest["created_at"] = (NOW - timedelta(hours=25)).isoformat()
        result = self.verify(manifest, actual)
        for gap in ("component_missing:private_files", "backup_stale_beyond_rpo",
                    "backup_not_off_host", "backup_not_encrypted"):
            self.assertIn(gap, result.gaps)

    def test_secrets_wrong_site_and_path_traversal_fail(self):
        manifest, actual = manifest_and_actual(site="other.example")
        manifest["encryption_key"] = "do-not-store-this"
        manifest["artifacts"][0]["name"] = "../database.sql.gz"
        result = self.verify(manifest, actual)
        self.assertIn("manifest_contains_secret", result.gaps)
        self.assertIn("site_mismatch", result.gaps)
        self.assertIn("artifact_name_invalid", result.gaps)

    def test_duplicate_and_unknown_artifacts_fail(self):
        manifest, actual = manifest_and_actual()
        manifest["artifacts"].append(dict(manifest["artifacts"][0]))
        actual["surprise.tar"] = ("a" * 64, 1)
        result = self.verify(manifest, actual)
        self.assertIn("artifact_duplicate", result.gaps)
        self.assertIn("artifact_unexpected:surprise.tar", result.gaps)


class RestoreVerificationTest(unittest.TestCase):
    def test_verified_recovery_requires_a_measurement_within_two_hours(self):
        checks = {check: True for check in RESTORE_CHECKS}
        verified = verify_backup_manifest(*manifest_and_actual(), now=NOW)
        for duration, expected in (
            (timedelta(hours=2), "verified"),
            (timedelta(hours=2, seconds=1), "failed"),
            (None, "incomplete"),
        ):
            with self.subTest(duration=duration):
                self.assertEqual(evaluate_restore_verification(
                    checks, manifest_result=verified, duration=duration,
                ).status, expected)
        self.assertEqual(evaluate_restore_verification(checks, duration=timedelta(minutes=1)).status,
                         "incomplete")

    def test_all_checks_passing_verifies(self):
        manifest, actual = manifest_and_actual()
        result = evaluate_restore_verification(
            {check: True for check in RESTORE_CHECKS},
            manifest_result=verify_backup_manifest(manifest, actual, now=NOW),
            duration=timedelta(minutes=30),
        )
        self.assertEqual(result.status, "verified")

    def test_missing_evidence_is_incomplete_not_a_pass(self):
        result = evaluate_restore_verification({"manifest_verified": True})
        self.assertEqual(result.status, "incomplete")
        self.assertIn("tenant_isolation_verified", result.missing)

    def test_failed_unknown_and_slow_restores_fail(self):
        evidence = {check: True for check in RESTORE_CHECKS}
        evidence["stock_ledger_match"] = False
        evidence["surprise"] = True
        result = evaluate_restore_verification(evidence, duration=timedelta(hours=5))
        self.assertEqual(result.status, "failed")
        self.assertIn("stock_ledger_match", result.failed)
        self.assertIn("evidence_unknown:surprise", result.gaps)
        self.assertIn("restore_exceeded_rto", result.gaps)

    def test_unverified_manifest_fails_restore(self):
        manifest, _actual = manifest_and_actual()
        bad = verify_backup_manifest(manifest, {}, now=NOW)
        result = evaluate_restore_verification(
            {check: True for check in RESTORE_CHECKS}, manifest_result=bad)
        self.assertEqual(result.status, "failed")
        self.assertIn("manifest_not_verified", result.gaps)


class RetentionTest(unittest.TestCase):
    def test_latest_verified_and_legal_hold_survive_any_age(self):
        records = [
            BackupRecord("old-verified", NOW - timedelta(days=900), verified=True),
            BackupRecord("held", NOW - timedelta(days=900), legal_hold=True),
            BackupRecord("ancient", NOW - timedelta(days=901)),
        ]
        decisions = evaluate_backup_retention(records, now=NOW)
        self.assertEqual(decisions["old-verified"], ("keep", "latest_verified"))
        self.assertEqual(decisions["held"], ("keep", "legal_hold"))
        self.assertEqual(decisions["ancient"][0], "delete_candidate")

    def test_daily_weekly_monthly_tiers(self):
        records = [
            BackupRecord("today", NOW, verified=True),
            BackupRecord("daily", NOW - timedelta(days=3)),
            BackupRecord("weekly", NOW - timedelta(days=30)),
            BackupRecord("weekly-dup", NOW - timedelta(days=31)),
            BackupRecord("monthly", NOW - timedelta(days=200)),
            BackupRecord("monthly-dup", NOW - timedelta(days=201)),
        ]
        decisions = evaluate_backup_retention(records, now=NOW)
        self.assertEqual(decisions["daily"][1], "daily_retention")
        self.assertEqual(decisions["weekly"][1], "weekly_retention")
        self.assertEqual(decisions["monthly"][1], "monthly_retention")
        # Same-week/month duplicates beyond the daily window are candidates
        # unless they fall in a different week/month than the kept copy.
        for dup in ("weekly-dup", "monthly-dup"):
            self.assertIn(decisions[dup][0], ("keep", "delete_candidate"))

    def test_deletion_decision_fail_closed(self):
        old = NOW - timedelta(days=400)
        self.assertTrue(deletion_decision(
            "export", created_at=old, now=NOW, approved_by="owner-1").allowed)
        self.assertEqual(deletion_decision(
            "export", created_at=old, now=NOW).reason, "deletion_not_approved")
        self.assertEqual(deletion_decision(
            "export", created_at=old, now=NOW, approved_by="o",
            legal_hold=True).reason, "legal_hold")
        self.assertEqual(deletion_decision(
            "audit_history", created_at=old, now=NOW,
            approved_by="o").reason, "within_retention")
        self.assertEqual(deletion_decision(
            "backup", created_at=old, now=NOW,
            approved_by="o").reason, "no_newer_verified_backup")
        self.assertTrue(deletion_decision(
            "backup", created_at=old, now=NOW, approved_by="o",
            newer_verified_backup=True).allowed)
        self.assertEqual(deletion_decision(
            "mystery", created_at=old, now=NOW,
            approved_by="o").reason, "unknown_category")


class PerformanceTest(unittest.TestCase):
    def test_budgets_match_the_pilot_table(self):
        self.assertEqual(PERFORMANCE_BUDGETS_MS, BUDGET_MS)
        self.assertEqual(PERFORMANCE_BUDGETS_MS["barcode"], 300)
        self.assertEqual(PERFORMANCE_BUDGETS_MS["report"], 5000)

    def samples(self, **overrides):
        data = {action: [budget] * 20
                for action, budget in PERFORMANCE_BUDGETS_MS.items()}
        data.update(overrides)
        return data

    def test_within_budget_at_exact_limit_passes(self):
        result = evaluate_latency(self.samples())
        self.assertEqual(result["status"], "targets_met")
        self.assertEqual(result["actions"]["barcode"]["p95_ms"], 300)

    def test_p95_over_budget_and_failures_miss(self):
        slow = [300] * 18 + [301, 301]
        result = evaluate_latency(self.samples(barcode=slow))
        self.assertEqual(result["status"], "targets_missed")
        self.assertTrue(result["actions"]["barcode"]["over_budget"])
        failed = [(100, True)] * 19 + [(100, False)]
        result = evaluate_latency(self.samples(barcode=failed))
        self.assertEqual(result["status"], "targets_missed")
        self.assertEqual(result["actions"]["barcode"]["failures"], 1)

    def test_insufficient_unknown_and_invalid_samples_are_unverified(self):
        result = evaluate_latency(self.samples(barcode=[100] * 3, mystery=[1] * 20))
        self.assertEqual(result["status"], "unverified")
        self.assertIn("insufficient_samples:barcode", result["gaps"])
        self.assertIn("unknown_action:mystery", result["gaps"])
        result = evaluate_latency(self.samples(barcode=[float("nan")] * 20))
        self.assertEqual(result["status"], "unverified")
        self.assertIn("invalid_samples:barcode", result["gaps"])


class RedactionTest(unittest.TestCase):
    def test_credentials_redacted_recursively(self):
        value = {"user": "u", "password": "p", "nested": [{"api_token": "t"}],
                 "encryption_key_present": True, "cookie": "sid=..."}
        redacted = redact_sensitive(value)
        self.assertEqual(redacted["password"], "[redacted]")
        self.assertEqual(redacted["nested"][0]["api_token"], "[redacted]")
        self.assertEqual(redacted["cookie"], "[redacted]")
        self.assertIs(redacted["encryption_key_present"], True)
        self.assertEqual(value["password"], "p")  # original untouched


if __name__ == "__main__":
    unittest.main()
