from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.members import AUDIT

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, PRODUCT_A, PRODUCT_B, VIEWER
from smartstock.replenishment import create_draft, list_rules, set_rule
from smartstock.suppliers import add_supplier, create_supplier_order, receive_supplier_order
from smartstock.test_orders import code
from smartstock.test_picking import reserved_orders
from smartstock.test_receiving import signed_in_as


class TestReplenishment(IntegrationTestCase):
    def rule(self):
        supplier = add_supplier({"company_id": COMPANY_A, "name": "Replenishment supplier"})["supplier_id"]
        return {"company_id": COMPANY_A, "product_id": PRODUCT_A, "supplier_id": supplier,
                "minimum": 8, "target": 12, "lead_days": 5}

    def test_uses_saleable_stock_and_open_quantity_then_creates_a_repeat_safe_draft(self):
        with signed_in_as(ADMINISTRATOR):
            reserved_orders("REORDER-1\ti1\t2026-12-01\tRAM-001\t2")
            config = self.rule()
            set_rule(config)
            rule = list_rules(COMPANY_A)["rules"][0]
            self.assertEqual((rule["available"], rule["incoming"], rule["suggested"], rule["lead_days"]), ("3", 0, 9, 5))
            existing = create_supplier_order({"company_id": COMPANY_A, "supplier_id": config["supplier_id"],
                                              "product_id": PRODUCT_A, "quantity": 3})
            receive_supplier_order({"company_id": COMPANY_A, "order_id": existing["order_id"], "location_id": LOCATION_A1_A01,
                                    "lines": [{"product_id": PRODUCT_A, "quantity": 1}], "reference": "partial-reorder"})
            revised = list_rules(COMPANY_A)["rules"][0]
            self.assertEqual((revised["available"], revised["incoming"], revised["suggested"]), ("4", 2, 6))
            body = {"company_id": COMPANY_A, "product_id": PRODUCT_A, "supplier_id": config["supplier_id"],
                    "operation_reference": str(uuid4())}
            self.assertEqual(code(self, lambda: create_draft({**body, "quantity": 9})), "reorder_changed")
            draft = create_draft({**body, "quantity": 6})
            self.assertEqual((draft["quantity"], draft["status"]), (6, "draft"))
            coverage = list_rules(COMPANY_A)["rules"][0]
            self.assertEqual((coverage["incoming"], coverage["suggested"]), (8, 0))
            self.assertEqual(create_draft({**body, "quantity": 6})["order_id"], draft["order_id"])
            self.assertEqual(code(self, lambda: create_draft({**body, "quantity": 5})), "idempotency_conflict")
            self.assertEqual(list_rules(COMPANY_A)["rules"][0], coverage)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_created"}), 2)

    def test_manual_draft_replay_counts_once_and_does_not_hide_the_reorder_suggestion(self):
        with signed_in_as(ADMINISTRATOR):
            reserved_orders("REORDER-MANUAL\ti1\t2026-12-01\tRAM-001\t2")
            config = self.rule()
            set_rule(config)
            request = {"company_id": COMPANY_A, "supplier_id": config["supplier_id"], "product_id": PRODUCT_A,
                       "quantity": 3, "operation_reference": str(uuid4())}
            original = create_supplier_order(request)
            replay = create_supplier_order(request)
            self.assertEqual(replay["order_id"], original["order_id"])
            self.assertEqual(code(self, lambda: create_supplier_order({**request, "quantity": 2})), "idempotency_conflict")
            rule = list_rules(COMPANY_A)["rules"][0]
            self.assertEqual((rule["available"], rule["incoming"], rule["suggested"]), ("3", 3, 6))
            filters = {"company": COMPANY_A, "action": "supplier_order_created"}
            self.assertEqual(frappe.db.count(AUDIT, filters), 1)
            another = create_supplier_order({**request, "operation_reference": str(uuid4())})
            self.assertNotEqual(another["order_id"], original["order_id"])
            self.assertEqual(frappe.db.count(AUDIT, filters), 2)
            self.assertEqual(list_rules(COMPANY_A)["rules"][0]["incoming"], 6)

    def test_rules_are_restricted_to_company_catalog_managers(self):
        with signed_in_as(VIEWER):
            self.assertEqual(code(self, lambda: list_rules(COMPANY_A)), "permission_denied")
        with signed_in_as(ADMINISTRATOR):
            config = self.rule()
            self.assertEqual(code(self, lambda: set_rule({**config, "product_id": PRODUCT_B})), "validation_error")
            self.assertEqual(code(self, lambda: set_rule({**config, "target": config["minimum"]})), "validation_error")
            set_rule(config)
            set_rule({**config, "supplier_id": None})
            self.assertEqual(list_rules(COMPANY_A)["rules"], [])
