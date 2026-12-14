from dataclasses import replace
from decimal import Decimal
import unittest

from smartstock.repair_approval_rules import (
    ApprovedPart,
    RepairApproval,
    RepairScope,
    allows_charge,
    allows_replacement,
)


class RepairApprovalRulesTest(unittest.TestCase):
    def setUp(self):
        self.scope = RepairScope("company-a", "repair-visit-1", "customer-a")
        self.approval = RepairApproval(self.scope, (ApprovedPart("RAM-001", 2),), "EUR", Decimal("80.00"))

    def test_no_approval_does_not_allow_a_replacement_or_a_charge(self):
        self.assertFalse(allows_replacement(None, self.scope, "RAM-001", 1, 0))
        self.assertFalse(allows_charge(None, self.scope, "EUR", Decimal("1.00")))

    def test_exact_visit_customer_and_company_are_required(self):
        for scope in (replace(self.scope, company_id="company-b"), replace(self.scope, repair_id="repair-visit-2"),
                      replace(self.scope, customer_id="customer-b")):
            with self.subTest(scope=scope):
                self.assertFalse(allows_replacement(self.approval, scope, "RAM-001", 1, 0))
                self.assertFalse(allows_charge(self.approval, scope, "EUR", Decimal("1.00")))

    def test_replacement_limits_are_exact_and_cumulative(self):
        self.assertTrue(allows_replacement(self.approval, self.scope, "RAM-001", 1, 1))
        self.assertFalse(allows_replacement(self.approval, self.scope, "RAM-001", 1, 2))
        self.assertFalse(allows_replacement(self.approval, self.scope, "RAM-002", 1, 0))
        self.assertFalse(allows_replacement(self.approval, self.scope, "RAM-001", True, 0))
        self.assertFalse(allows_replacement(self.approval, self.scope, "RAM-001", 1, -1))
        duplicate = replace(self.approval, parts=self.approval.parts * 2)
        self.assertFalse(allows_replacement(duplicate, self.scope, "RAM-001", 1, 0))

    def test_free_warranty_replacement_still_requires_a_part_approval(self):
        warranty = replace(self.approval, max_gross=Decimal("0.00"))
        self.assertFalse(allows_replacement(replace(warranty, parts=()), self.scope, "RAM-001", 1, 0))
        self.assertTrue(allows_replacement(warranty, self.scope, "RAM-001", 1, 0))
        self.assertFalse(allows_charge(warranty, self.scope, "EUR", Decimal("0.01")))

    def test_charge_limit_is_gross_exact_and_currency_bound(self):
        self.assertTrue(allows_charge(self.approval, self.scope, "EUR", Decimal("80.00")))
        self.assertFalse(allows_charge(self.approval, self.scope, "EUR", Decimal("80.01")))
        self.assertFalse(allows_charge(self.approval, self.scope, "USD", Decimal("79.00")))
        self.assertFalse(allows_charge(self.approval, self.scope, "EUR", Decimal("NaN")))
        self.assertFalse(allows_charge(replace(self.approval, max_gross=Decimal("Infinity")), self.scope, "EUR", Decimal("1.00")))
