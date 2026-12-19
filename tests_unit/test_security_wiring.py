"""SS-18 (#54) security wiring tests: strict rows, fail-closed config."""

import unittest
from datetime import datetime, timedelta, timezone

from smartstock.security_wiring import (
    SecurityError,
    authorize_request,
    backup_manifest_preview,
    backup_retention_preview,
    deletion_preview,
    latency_preview,
    login_throttle_preview,
    parse_membership_row,
    parse_session_row,
    permission_matrix_preview,
    redacted_log_preview,
    registry_coverage_preview,
    session_preview,
)

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def iso(value):
    return value.isoformat()


def session_row(**over):
    row = {
        "user": "user-1", "site": "site-1",
        "issued_at": iso(NOW - timedelta(hours=1)),
        "last_seen_at": iso(NOW - timedelta(minutes=5)),
        "authenticated_at": iso(NOW - timedelta(minutes=5)),
        "cookie_secure": True, "cookie_http_only": True,
        "cookie_host_only": True, "csrf_verified": True,
    }
    row.update(over)
    return row


def membership_row(**over):
    row = {
        "user": "user-1", "company_id": "company-1", "role": "Owner",
        "active": True, "user_enabled": True, "company_active": True,
        "branch_ids": ["branch-1"], "access_version": 3,
    }
    row.update(over)
    return row


class ParseTests(unittest.TestCase):
    def test_session_defaults_fail_closed(self):
        row = session_row()
        for key in ("cookie_secure", "cookie_http_only", "cookie_host_only",
                    "csrf_verified"):
            del row[key]
        session = parse_session_row(row)
        self.assertFalse(session.cookie_secure)
        self.assertFalse(session.csrf_verified)

    def test_unknown_and_naive_fields_refused(self):
        with self.assertRaises(SecurityError):
            parse_session_row(session_row(extra=1))
        with self.assertRaises(SecurityError):
            parse_session_row(session_row(issued_at="2026-12-19T11:00:00"))
        with self.assertRaises(SecurityError):
            parse_session_row(session_row(revoked="yes"))

    def test_membership_unknown_role_and_bad_version_refused(self):
        with self.assertRaises(SecurityError):
            parse_membership_row(membership_row(role="Superuser"))
        with self.assertRaises(SecurityError):
            parse_membership_row(membership_row(access_version=True))
        member = parse_membership_row(membership_row())
        self.assertTrue(member.usable)


class AuthorizeTests(unittest.TestCase):
    def authorize(self, config=None, **over):
        args = dict(operation="context", method="GET",
                    session_row=session_row(), membership_row=None,
                    claimed_row=None, now=NOW, site="site-1", user="user-1")
        args.update(over)
        return authorize_request(config or {}, **args)

    def test_authenticated_operation_allowed(self):
        result = self.authorize()
        self.assertTrue(result["allowed"], result)

    def test_unregistered_operation_denied(self):
        result = self.authorize(operation="no_such_operation")
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "operation_not_registered")

    def test_export_needs_configured_grant(self):
        over = dict(operation="export_products", method="POST",
                    membership_row=membership_row())
        denied = self.authorize(**over)
        self.assertFalse(denied["allowed"])
        self.assertEqual(denied["reason"], "export_grant_required")
        granted = self.authorize(
            {"smartstock_export_grant_users": ["user-1"]}, **over)
        self.assertTrue(granted["allowed"], granted)
        self.assertTrue(granted["requires_csrf"])

    def test_revoked_membership_denied_on_write(self):
        result = self.authorize(
            operation="create_product", method="POST",
            membership_row=membership_row(active=False))
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "access_revoked")

    def test_malformed_row_denies_with_code_not_exception(self):
        result = self.authorize(session_row=session_row(cookie_secure="yes"))
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "invalid_cookie_secure")

    def test_portal_operation_needs_external_grant(self):
        denied = self.authorize(operation="portal_orders")
        self.assertEqual(denied["reason"], "external_grant_required")
        allowed = self.authorize(operation="portal_orders",
                                 external_grant_verified=True)
        self.assertTrue(allowed["allowed"])


class PreviewTests(unittest.TestCase):
    def test_session_csrf_and_step_up(self):
        result = session_preview(session_row(csrf_verified=False), now=NOW,
                                 site="site-1", user="user-1", method="POST")
        self.assertEqual(result["reason"], "csrf_required")
        stale = session_preview(
            session_row(authenticated_at=iso(NOW - timedelta(hours=2))),
            now=NOW, site="site-1", user="user-1", sensitive=True)
        self.assertEqual(stale["reason"], "step_up_required")

    def test_login_throttle_locks_after_five_failures(self):
        rows = [{"failed_at": iso(NOW - timedelta(minutes=m))}
                for m in (1, 2, 3, 4, 5)]
        result = login_throttle_preview(rows, now=NOW)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "login_throttled")
        self.assertFalse(login_throttle_preview("nope", now=NOW)["allowed"])
        self.assertTrue(login_throttle_preview(rows[:2], now=NOW)["allowed"])

    def test_registry_coverage_flags_unregistered(self):
        result = registry_coverage_preview(["context", "made_up_op"])
        self.assertFalse(result["covered"])
        self.assertEqual(result["unregistered"], ["made_up_op"])
        self.assertIn("portal_orders", result["stale"])

    def test_permission_matrix_export_column_gated(self):
        plain = permission_matrix_preview({}, user="user-1")
        self.assertFalse(plain["export_grant"])
        granted = permission_matrix_preview(
            {"smartstock_export_grant_users": ["user-1"]}, user="user-1")
        self.assertTrue(granted["export_grant"])
        self.assertGreaterEqual(len(granted["roles"]["Owner"]),
                                len(plain["roles"]["Owner"]))

    def test_backup_manifest_unconfigured_site_denies(self):
        result = backup_manifest_preview({}, {}, {}, now=NOW)
        self.assertFalse(result["ok"])
        self.assertEqual(result["gaps"], ["backup_site_not_configured"])
        wrong = backup_manifest_preview(
            {"smartstock_backup_site": "site-1"},
            {"schema_version": 1, "site": "other"}, {}, now=NOW)
        self.assertFalse(wrong["ok"])
        self.assertIn("site_mismatch", wrong["gaps"])

    def test_retention_keeps_latest_verified_and_legal_hold(self):
        rows = [
            {"backup_id": "old-verified",
             "created_at": iso(NOW - timedelta(days=400)), "verified": True},
            {"backup_id": "older",
             "created_at": iso(NOW - timedelta(days=500))},
            {"backup_id": "held",
             "created_at": iso(NOW - timedelta(days=500)), "legal_hold": True},
        ]
        result = backup_retention_preview(rows, now=NOW)
        self.assertEqual(result["old-verified"]["action"], "keep")
        self.assertEqual(result["held"]["reason"], "legal_hold")
        self.assertEqual(result["older"]["action"], "delete_candidate")

    def test_deletion_needs_configured_admin(self):
        old = NOW - timedelta(days=60)
        denied = deletion_preview({}, category="export", created_at=old,
                                  now=NOW, approved_by="user-1")
        self.assertEqual(denied["reason"], "approver_not_security_admin")
        allowed = deletion_preview(
            {"smartstock_security_admins": ["user-1"]}, category="export",
            created_at=old, now=NOW, approved_by="user-1")
        self.assertTrue(allowed["allowed"], allowed)
        held = deletion_preview(
            {"smartstock_security_admins": ["user-1"]}, category="export",
            created_at=old, now=NOW, approved_by="user-1", legal_hold=True)
        self.assertEqual(held["reason"], "legal_hold")

    def test_latency_and_redaction(self):
        result = latency_preview({"unknown_action_xyz": [10, 20]})
        self.assertEqual(result["status"], "unverified")
        redacted = redacted_log_preview(
            {"api_key": "shh", "nested": {"password": "shh", "ok": 1}})
        self.assertNotIn("shh", str(redacted))
        self.assertEqual(redacted["nested"]["ok"], 1)


if __name__ == "__main__":
    unittest.main()
