"""Keep the independent HTTPS fixture contract in step with the company roles."""

import runpy
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from smartstock.fixture_data import COMPANY_A, COMPANY_B

ROOT = Path(__file__).resolve().parents[1]
verifier = runpy.run_path(str(ROOT / "runtime/verify-tenant-fixtures"))


class TestTenantFixtureContract(unittest.TestCase):
    def test_default_roles_match_the_independent_https_expectations(self):
        with patch.dict(sys.modules, {"frappe": ModuleType("frappe")}):
            roles = runpy.run_path(str(ROOT / "smartstock/access.py"))["ROLE_CAPABILITIES"]
        for role, expected in [
            ("Administrator", verifier["ADMIN_CAPABILITIES"]),
            ("Owner", verifier["OWNER_CAPABILITIES"]),
            ("Viewer", verifier["READ"]),
            ("Warehouse Employee", verifier["READ"]),
        ]:
            with self.subTest(role=role):
                result = {"company_id": COMPANY_A, "capabilities": list(roles[role])}
                verifier["check_selected"](result, COMPANY_A, expected)

    def test_admin_requires_both_pc_permissions_and_no_unexpected_grants(self):
        expected = verifier["ADMIN_CAPABILITIES"]
        self.assertTrue({"configure_pc", "assemble_pc"} <= expected)
        for capabilities in (
            list(expected - {"configure_pc"}),
            list(expected - {"assemble_pc"}),
            [*expected, "review_supplier_price_proposals"],
            [*expected, "manage_owner_assignments"],
            [*expected, "configure_pc"],
        ):
            with self.subTest(capabilities=capabilities), self.assertRaises(RuntimeError):
                result = {"company_id": COMPANY_A, "capabilities": capabilities}
                verifier["check_selected"](result, COMPANY_A, expected)
        with self.assertRaises(RuntimeError):
            result = {"company_id": COMPANY_B, "capabilities": list(expected)}
            verifier["check_selected"](result, COMPANY_A, expected)
