"""Company profile tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.company_profile import get_company_profile, update_company_profile
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, COMPANY_B, OWNER, SINGLE_RECEIVER, VIEWER
from smartstock.members import AUDIT
from smartstock.test_receiving import signed_in_as


def code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


def save(**fields):
    return update_company_profile({"company_id": COMPANY_A, **fields})


class TestCompanyProfile(IntegrationTestCase):
    def test_owner_and_administrator_edit_the_profile_and_it_is_audited(self):
        with signed_in_as(OWNER):
            result = save(legal_name="Fixture A GmbH", contact_email="office@example.com", address="Hauptstr. 1")
            self.assertEqual(result["legal_name"], "Fixture A GmbH")
            self.assertEqual(get_company_profile(COMPANY_A)["address"], "Hauptstr. 1")
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "profile"}), 1)
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(save(legal_name="Fixture A AG")["legal_name"], "Fixture A AG")

    def test_others_and_other_companies_are_refused_and_input_is_checked(self):
        for actor in (VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: get_company_profile(COMPANY_A)), "permission_denied")
                self.assertEqual(code(self, lambda: save(legal_name="x")), "permission_denied")
        with signed_in_as(OWNER):
            # The owner is only a viewer in company B.
            self.assertEqual(code(self, lambda: update_company_profile({"company_id": COMPANY_B, "legal_name": "x"})), "permission_denied")
            self.assertEqual(code(self, lambda: save(contact_email="nope")), "validation_error")
            self.assertEqual(code(self, lambda: save(legal_name="x" * 141)), "validation_error")
            self.assertEqual(code(self, lambda: save(active=0)), "validation_error")
            self.assertEqual(code(self, lambda: save()), "validation_error")

    def test_combined_profile_validates_before_saving_any_field(self):
        with signed_in_as(OWNER):
            before = get_company_profile(COMPANY_A)
            categories = ("profile", "notifications", "order_limit")
            counts = {action: frappe.db.count(AUDIT, {"company": COMPANY_A, "action": action}) for action in categories}
            valid = {
                "legal_name": "Combined fixture company",
                "contact_email": "combined@example.invalid",
                "notify_dispatch": not before["notify_dispatch"],
                "max_line_quantity": before["max_line_quantity"] + 1 if before["max_line_quantity"] < 100000 else 0,
            }
            for invalid in ({"max_line_quantity": 2.5}, {"max_line_quantity": True}, {"notify_dispatch": "false"},
                            {"contact_email": "not-an-email"}):
                with self.subTest(invalid=invalid):
                    self.assertEqual(code(self, lambda: save(**{**valid, **invalid})), "validation_error")
                    self.assertEqual(get_company_profile(COMPANY_A), before)
                    for action in categories:
                        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": action}), counts[action])
            saved = save(**valid)
            self.assertEqual({key: saved[key] for key in valid}, valid)
            self.assertEqual(get_company_profile(COMPANY_A), saved)
            for action in categories:
                self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": action}), counts[action] + 1)

    def test_stale_profile_revision_cannot_overwrite_a_newer_change(self):
        with signed_in_as(OWNER):
            first = get_company_profile(COMPANY_A)
            saved = save(legal_name="Saved in another tab", expected_revision=first["profile_revision"])
            self.assertNotEqual(saved["profile_revision"], first["profile_revision"])
            # Simulate two snapshots of this form in the same signed-in session.
            # Leaving the fixture login context rolls back the newer write.
            history = frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "profile"})
            self.assertEqual(code(self, lambda: save(legal_name="Stale draft",
                                                     expected_revision=first["profile_revision"])), "stale_company_profile")
            self.assertEqual(get_company_profile(COMPANY_A), saved)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "profile"}), history)
            current = save(legal_name="Reviewed edit", expected_revision=saved["profile_revision"])
            self.assertEqual(current["legal_name"], "Reviewed edit")
