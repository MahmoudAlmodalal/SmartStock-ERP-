"""Invitation tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from smartstock.access import MEMBERSHIP, AccessError
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    OWNER,
    REVOKED,
    SINGLE_RECEIVER,
    VIEWER,
)
from smartstock.members import update_member
from smartstock.invitations import (
    INVITATION,
    accept_invitation,
    create_invitation,
    list_invitations,
    revoke_invitation,
)
from smartstock.test_receiving import signed_in_as

from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def acting_as(actor):
    """Switch the acting user inside one test transaction.

    Creating or deleting a real session commits in Frappe, which would leak test data
    into the fixture site, so the active user is replaced instead. The session itself
    is covered by signed_in_as in the other tests and by the HTTPS check.
    """
    user = {"login": actor, "name": actor}
    with patch("smartstock.access._active_actor", return_value=user), patch(
        "smartstock.invitations._active_actor", return_value=user
    ):
        yield


def code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


def invite(email=REVOKED, role="Viewer", **extra):
    return create_invitation({"company_id": COMPANY_A, "email": email, "role": role, **extra})


def token(result):
    return result["accept_path"].rsplit("/", 1)[1]


class TestInvitations(IntegrationTestCase):
    def test_invited_user_joins_with_the_invited_role_once(self):
        with signed_in_as(OWNER):
            result = invite(REVOKED.upper(), "Viewer")
            self.assertEqual(result["email"], REVOKED)
            self.assertEqual(len(list_invitations(COMPANY_A)["invitations"]), 1)
            # Only the hash is stored.
            self.assertNotIn(token(result), str(frappe.get_all(INVITATION, fields=["*"])))
            with acting_as(REVOKED):
                self.assertEqual(accept_invitation({"token": token(result)})["role"], "Viewer")
                row = frappe.db.get_value(MEMBERSHIP, {"company": COMPANY_A, "user": REVOKED}, ["role", "active"], as_dict=True)
                self.assertEqual((row.role, row.active), ("Viewer", 1))
                self.assertEqual(code(self, lambda: accept_invitation({"token": token(result)})), "invitation_invalid")

    def test_another_user_expired_revoked_and_unknown_tokens_all_look_the_same(self):
        with signed_in_as(OWNER):
            mine = invite()
            expired = invite("expired.person@example.com")
            revoked = invite("revoked.person@example.com")
            revoke_invitation({"company_id": COMPANY_A, "invitation_id": revoked["invitation_id"]})
            frappe.db.set_value(INVITATION, expired["invitation_id"], "expires_at", add_to_date(now_datetime(), days=-1))
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: accept_invitation({"token": token(mine)})), "invitation_invalid")
                self.assertEqual(code(self, lambda: accept_invitation({"token": "x" * 43})), "invitation_invalid")
            with acting_as(SINGLE_RECEIVER):
                for other in (expired, revoked):
                    self.assertEqual(code(self, lambda: accept_invitation({"token": token(other)})), "invitation_invalid")
            with acting_as(REVOKED):
                self.assertEqual(code(self, lambda: accept_invitation({"token": token(revoked)})), "invitation_invalid")

    def test_only_owners_invite_owners_and_viewers_cannot_invite(self):
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: invite(role="Owner")), "permission_denied")
            self.assertEqual(invite(role="Warehouse Employee")["role"], "Warehouse Employee")
        with signed_in_as(VIEWER):
            self.assertEqual(code(self, lambda: invite()), "permission_denied")
            self.assertEqual(code(self, lambda: list_invitations(COMPANY_A)), "permission_denied")

    def test_active_members_and_bad_input_are_rejected_and_a_new_invite_replaces_the_old(self):
        with signed_in_as(OWNER):
            self.assertEqual(code(self, lambda: invite(SINGLE_RECEIVER)), "already_member")
            self.assertEqual(code(self, lambda: invite("not-an-email")), "validation_error")
            self.assertEqual(code(self, lambda: invite(role="Root")), "validation_error")
            first = invite()
            second = invite()
            pending = [i["invitation_id"] for i in list_invitations(COMPANY_A)["invitations"]]
            self.assertEqual(pending, [second["invitation_id"]])
            with acting_as(REVOKED):
                self.assertEqual(code(self, lambda: accept_invitation({"token": token(first)})), "invitation_invalid")

    def test_an_invitation_dies_with_the_inviters_access_and_the_company(self):
        with signed_in_as(ADMINISTRATOR):
            mine = invite(role="Warehouse Employee")
            with acting_as(OWNER):
                update_member({"company_id": COMPANY_A, "user": ADMINISTRATOR, "active": 0})
            with acting_as(REVOKED):
                self.assertEqual(code(self, lambda: accept_invitation({"token": token(mine)})), "invitation_invalid")

    def test_accepting_into_an_inactive_company_is_refused(self):
        with signed_in_as(OWNER):
            mine = invite()
            frappe.db.set_value("SmartStock Company", COMPANY_A, "active", 0)
            with acting_as(REVOKED):
                self.assertEqual(code(self, lambda: accept_invitation({"token": token(mine)})), "company_inactive")
