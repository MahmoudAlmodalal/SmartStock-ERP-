"""SS-01 wiring: config limits, request parsing, live-member decisions."""

import unittest
from decimal import Decimal
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import approval_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"
CONFIG = {
    COMPANY: [
        {"operation": "purchase_order", "currency": "EUR", "max_amount": "1000"},
        {"operation": "*", "currency": "EUR", "max_amount": "bad"},
        {"operation": "stock_adjustment", "currency": "EUR", "max_amount": "5000"},
    ],
    "*": [{"operation": "purchase_order", "currency": "USD", "max_amount": "10"}],
}


def member(user, role, active=1):
    return Row(user=user, company=COMPANY, role=role, active=active)


class ParseLimits(unittest.TestCase):
    def test_company_and_wildcard_rows_malformed_dropped(self):
        limits = wiring.parse_limits(CONFIG, COMPANY)
        self.assertEqual(
            [(limit.operation, limit.currency, limit.max_amount) for limit in limits],
            [
                ("purchase_order", "EUR", Decimal("1000")),
                ("stock_adjustment", "EUR", Decimal("5000")),
                ("purchase_order", "USD", Decimal("10")),
            ],
        )
        self.assertTrue(all(limit.company_id == COMPANY for limit in limits))

    def test_no_config_means_no_limits(self):
        self.assertEqual(wiring.parse_limits(None, COMPANY), ())
        self.assertEqual(wiring.parse_limits([], COMPANY), ())


class ParseRequest(unittest.TestCase):
    def test_defaults_requester_and_parses_amount(self):
        request = wiring.parse_request(
            {"operation": "purchase_order", "amount": "12.50", "currency": "EUR"},
            company_id=COMPANY,
            default_requester="buyer@example.com",
        )
        self.assertEqual(request.amount, Decimal("12.50"))
        self.assertEqual(request.requester, "buyer@example.com")
        self.assertFalse(request.sensitive)

    def test_missing_operation_rejected(self):
        with self.assertRaises(AccessError):
            wiring.parse_request(
                {"amount": "1", "currency": "EUR"},
                company_id=COMPANY,
                default_requester="buyer@example.com",
            )


class LiveDecisions(unittest.TestCase):
    def run_check(self, body, members, actor="owner@example.com"):
        if body.get("requester") == "buyer@example.com":
            members = [*members, member("buyer@example.com", "Purchaser")]
        access = Row(actor=actor, company_id=COMPANY)
        db = Mock()
        db.get_value.return_value = 1
        db.get_all.side_effect = [
            members,
            [Row(name=m.user, enabled=1) for m in members],
        ]
        with (
            patch.object(wiring, "require_company_access", return_value=access),
            patch.object(wiring.frappe, "db", db, create=True),
            patch.object(wiring.frappe, "conf", Mock(get=lambda key: CONFIG), create=True),
        ):
            return wiring.check_approval(body)

    def test_owner_within_limit_approved_with_audit(self):
        result = self.run_check(
            {
                "company_id": COMPANY,
                "operation": "purchase_order",
                "amount": "900",
                "currency": "EUR",
                "requester": "buyer@example.com",
            },
            [member("owner@example.com", "Owner")],
        )
        self.assertTrue(result["allowed"])
        self.assertEqual(result["effective_limit"], "1000")
        self.assertEqual(result["audit"]["actor"], "owner@example.com")
        self.assertEqual(result["audit"]["requester"], "buyer@example.com")

    def test_unconfigured_operation_denied(self):
        result = self.run_check(
            {
                "company_id": COMPANY,
                "operation": "refund",
                "amount": "1",
                "currency": "EUR",
                "requester": "buyer@example.com",
            },
            [member("owner@example.com", "Owner")],
        )
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "no_approval_limit_configured")

    def test_sensitive_self_approval_denied(self):
        result = self.run_check(
            {
                "company_id": COMPANY,
                "operation": "stock_adjustment",
                "amount": "10",
                "currency": "EUR",
            },
            [member("owner@example.com", "Owner")],
        )
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "self_approval_forbidden")

    def test_revoked_membership_denied(self):
        result = self.run_check(
            {
                "company_id": COMPANY,
                "operation": "purchase_order",
                "amount": "10",
                "currency": "EUR",
                "requester": "buyer@example.com",
            },
            [member("owner@example.com", "Owner", active=0)],
        )
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "approver_not_active_member")

    def test_eligible_approvers_excludes_requester_and_viewer(self):
        members = [
            member("owner@example.com", "Owner"),
            member("finance@example.com", "Finance"),
            member("viewer@example.com", "Viewer"),
        ]
        access = Row(actor="owner@example.com", company_id=COMPANY)
        db = Mock()
        db.get_value.return_value = 1
        db.get_all.side_effect = [members, [Row(name=m.user, enabled=1) for m in members]]
        with (
            patch.object(wiring, "require_company_access", return_value=access),
            patch.object(wiring.frappe, "db", db, create=True),
            patch.object(wiring.frappe, "conf", Mock(get=lambda key: CONFIG), create=True),
        ):
            result = wiring.list_eligible_approvers(
                COMPANY, "purchase_order", "100", "EUR", "owner@example.com"
            )
        self.assertEqual(result["eligible_approvers"], ["finance@example.com"])


if __name__ == "__main__":
    unittest.main()
