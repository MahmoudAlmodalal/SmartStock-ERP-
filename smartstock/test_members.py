"""ERP-006 membership administration tests. Run on a fixture site: bench run-tests --app smartstock."""

import json

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import MEMBERSHIP, AccessError
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    COMPANY_B,
    OWNER,
    SINGLE_RECEIVER,
    VIEWER,
)
from smartstock.members import AUDIT, list_members, transfer_ownership, update_member
from smartstock.test_receiving import signed_in_as


def code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


def change(user, **extra):
    return update_member({"company_id": COMPANY_A, "user": user, **extra})


def row(user, company=COMPANY_A):
    return frappe.db.get_value(
        MEMBERSHIP, {"company": company, "user": user}, ["role", "active", "can_receive"], as_dict=True
    )


class TestMembers(IntegrationTestCase):
    def test_owner_lists_and_changes_a_member_and_it_is_audited(self):
        with signed_in_as(OWNER):
            names = [m["user"] for m in list_members(COMPANY_A)["members"]]
            self.assertIn(SINGLE_RECEIVER, names)
            result = change(SINGLE_RECEIVER, can_receive=0)
            self.assertFalse(result["can_receive"])
            audit = frappe.get_all(
                AUDIT, {"company": COMPANY_A, "target_user": SINGLE_RECEIVER}, ["actor", "before", "after"]
            )
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0].actor, OWNER)
        self.assertEqual(json.loads(audit[0].before)["can_receive"], 1)
        self.assertEqual(json.loads(audit[0].after)["can_receive"], 0)

    def test_the_last_active_owner_cannot_be_removed_or_demoted(self):
        with signed_in_as(OWNER):
            self.assertEqual(code(self, lambda: change(OWNER, active=0)), "last_owner")
            self.assertEqual(code(self, lambda: change(OWNER, role="Administrator")), "last_owner")
            self.assertEqual(row(OWNER)["active"], 1)

    def test_a_second_owner_lets_the_first_step_down_once(self):
        with signed_in_as(OWNER):
            change(ADMINISTRATOR, role="Owner")
            change(OWNER, role="Administrator")
            self.assertEqual(code(self, lambda: change(ADMINISTRATOR, active=0)), "permission_denied")

    def test_administrator_cannot_touch_owners_or_grant_owner(self):
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: change(OWNER, active=0)), "permission_denied")
            self.assertEqual(code(self, lambda: change(SINGLE_RECEIVER, role="Owner")), "permission_denied")
            self.assertEqual(change(SINGLE_RECEIVER, role="Viewer")["role"], "Viewer")

    def test_viewer_and_employee_cannot_list_or_change(self):
        for actor in (VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: list_members(COMPANY_A)), "permission_denied")
                self.assertEqual(code(self, lambda: change(VIEWER, active=0)), "permission_denied")

    def test_another_company_is_not_reachable_and_unknown_members_are_not_found(self):
        with signed_in_as(OWNER):
            # The owner is only a viewer in company B.
            self.assertEqual(code(self, lambda: list_members(COMPANY_B)), "permission_denied")
            self.assertEqual(code(self, lambda: change("nobody@example.com", active=0)), "member_not_found")

    def test_bad_input_is_rejected(self):
        with signed_in_as(OWNER):
            self.assertEqual(code(self, lambda: change(SINGLE_RECEIVER, role="Root")), "validation_error")
            self.assertEqual(code(self, lambda: change(SINGLE_RECEIVER, active="yes")), "validation_error")
            self.assertEqual(code(self, lambda: change(SINGLE_RECEIVER, rate=1)), "validation_error")
            self.assertEqual(code(self, lambda: change(SINGLE_RECEIVER)), "validation_error")

    def test_ownership_transfer_swaps_roles_and_is_audited(self):
        with signed_in_as(OWNER):
            result = transfer_ownership({"company_id": COMPANY_A, "user": ADMINISTRATOR})
            self.assertEqual(result["owner"], ADMINISTRATOR)
            self.assertEqual(row(ADMINISTRATOR)["role"], "Owner")
            self.assertEqual(row(OWNER)["role"], "Administrator")
            audits = frappe.get_all(AUDIT, {"company": COMPANY_A, "action": "transfer_ownership"}, pluck="target_user")
            self.assertEqual(sorted(audits), sorted([OWNER, ADMINISTRATOR]))

    def test_ownership_transfer_rules(self):
        def move(user):
            return transfer_ownership({"company_id": COMPANY_A, "user": user})

        with signed_in_as(OWNER):
            self.assertEqual(code(self, lambda: move(OWNER)), "member_not_active")
            self.assertEqual(code(self, lambda: move("nobody@example.com")), "member_not_found")
            self.assertEqual(code(self, lambda: move("revoked@smartstock.example.com")), "member_not_active")
            self.assertEqual(code(self, lambda: move("inactive@smartstock.example.com")), "member_not_active")
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: move(SINGLE_RECEIVER)), "permission_denied")
