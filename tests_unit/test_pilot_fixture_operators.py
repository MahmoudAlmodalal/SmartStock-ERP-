from collections import Counter
from types import SimpleNamespace as Row
import sys
import unittest
from unittest.mock import Mock, patch

from smartstock.fixture_data import COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_fixture_operators import ASSOCIATE, MANAGER, ROSTER_KEY, _password, _preflight, _secret, operator_roster, seed

SITE = "fixture-perf-ci-a.smartstock.localhost"
KEY = "a7" * 32


class TestSyntheticPilotOperators(unittest.TestCase):
    def test_distinct_logins_and_credentials_with_least_needed_roles(self):
        roster = operator_roster()
        self.assertEqual(Counter(role for _, role in roster), Counter({MANAGER: 3, ASSOCIATE: 7}))
        keys = _secret(KEY)
        logins = [login for login, _ in roster]
        self.assertEqual(len(set(logins)), 10)
        self.assertEqual(len({_password(keys, login) for login in logins}), 10)
        self.assertEqual(_password(keys, logins[0]), _password(_secret(KEY), logins[0]))
        self.assertNotEqual(_password(keys, logins[0]), _password(_secret("0c" * 32), logins[0]))
        for value in ("short", "not-hex" * 10, None):
            with self.assertRaises(ValueError):
                _secret(value)
        with self.assertRaisesRegex(ValueError, "synthetic operator login"):
            _password(keys, "employee@example.com")

    def test_preflight_refuses_unmarked_or_changed_accounts_before_mutation(self):
        frappe = Mock()
        frappe.local.site = SITE
        frappe.db.get_value.return_value = None
        frappe.get_all.side_effect = [[Row(name=operator_roster()[0][0])], []]
        with self.assertRaisesRegex(ValueError, "Unmarked synthetic"):
            _preflight(frappe, _secret(KEY), operator_roster())
        frappe.db.set_default.assert_not_called()
        frappe.get_all.reset_mock(side_effect=True)
        frappe.get_all.return_value = []
        self.assertFalse(_preflight(frappe, _secret(KEY), operator_roster()))
        marker_key, fingerprint = frappe.db.set_default.call_args.args
        self.assertEqual(marker_key, ROSTER_KEY)
        self.assertNotEqual(KEY, fingerprint)
        frappe.db.get_value.return_value = fingerprint
        frappe.db.set_default.reset_mock()
        frappe.get_all.reset_mock()
        with self.assertRaisesRegex(ValueError, "differs from the pinned fixture"):
            _preflight(frappe, _secret("b0" * 32), operator_roster())
        frappe.get_all.assert_not_called()
        frappe.db.set_default.assert_not_called()

    def test_replay_rejects_a_different_role_or_an_extra_warehouse(self):
        roster = operator_roster()
        frappe = Mock()
        frappe.local.site = SITE
        frappe.db.get_value.return_value = None
        frappe.get_all.return_value = []
        _preflight(frappe, _secret(KEY), roster)
        frappe.db.get_value.return_value = frappe.db.set_default.call_args.args[1]
        roster_users = [Row(name=login, user_type="Website User", enabled=1) for login, _ in roster]
        memberships = [Row(name=f"m{i}", user=login, company=COMPANY_A, role=role, can_receive=1, active=1)
                       for i, (login, role) in enumerate(roster)]
        assignments = [Row(membership=m.name, warehouse=WAREHOUSE_A1) for m in memberships]
        frappe.get_all.side_effect = [roster_users, memberships, assignments]
        self.assertTrue(_preflight(frappe, _secret(KEY), roster))
        frappe.get_all.side_effect = [roster_users, memberships, [*assignments, assignments[0]]]
        with self.assertRaisesRegex(ValueError, "warehouse assignments"):
            _preflight(frappe, _secret(KEY), roster)
        memberships[-1].role = MANAGER
        frappe.get_all.side_effect = [roster_users, memberships]
        with self.assertRaisesRegex(ValueError, "memberships no longer"):
            _preflight(frappe, _secret(KEY), roster)

    def test_requires_separate_disposable_site_opt_in_before_mutation(self):
        frappe = Mock()
        frappe.local.site = SITE
        frappe.conf = {"allow_tests": True, "smartstock_perf_fixture": True}
        with patch.dict(sys.modules, {"frappe": frappe}):
            with self.assertRaisesRegex(ValueError, "Enable synthetic operator provisioning"):
                seed()
            frappe.local.site = "production.example"
            frappe.conf.update(smartstock_perf_operator_setup=True)
            with self.assertRaisesRegex(ValueError, "dedicated opted-in"):
                seed()
        frappe.db.commit.assert_not_called()
        frappe.db.get_value.assert_not_called()
