"""Order import tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.catalog import create_product, update_product
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, OWNER, SINGLE_RECEIVER, VIEWER
from smartstock.orders import ORDER, REVIEW, import_orders, list_import_reviews, list_orders
from smartstock.test_receiving import signed_in_as

HEADER = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased"


def code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


def run(*rows, seller="Seller A", marketplace="DE", **extra):
    text = "\n".join([HEADER, *rows])
    return import_orders({"company_id": COMPANY_A, "seller_account": seller, "marketplace": marketplace, "file_text": text, **extra})


class TestOrders(IntegrationTestCase):
    def test_the_same_file_twice_gives_one_order(self):
        with signed_in_as(ADMINISTRATOR):
            rows = ("111-1\ti1\t2026-12-01\tram-001\t2", "111-1\ti2\t2026-12-01\tRAM-001\t1")
            first = run(*rows)
            self.assertEqual((first["orders_new"], first["orders_duplicate"], first["lines_new"]), (1, 0, 2))
            second = run(*rows)
            self.assertEqual((second["orders_new"], second["orders_duplicate"]), (0, 1))
            orders = list_orders(COMPANY_A)["orders"]
            self.assertEqual(len(orders), 1)
            self.assertEqual(sorted(line["quantity"] for line in orders[0]["lines"]), [1, 2])
            self.assertEqual(orders[0]["external_order_id"], "111-1")

    def test_another_seller_or_marketplace_is_a_separate_order(self):
        with signed_in_as(ADMINISTRATOR):
            row = "222-2\ti1\t2026-12-01\tRAM-001\t1"
            run(row)
            self.assertEqual(run(row, seller="Seller B")["orders_new"], 1)
            self.assertEqual(run(row, marketplace="FR")["orders_new"], 1)
            self.assertEqual(frappe.db.count(ORDER, {"company": COMPANY_A}), 3)

    def test_unmapped_archived_and_malformed_rows_go_to_review_without_an_order(self):
        with signed_in_as(ADMINISTRATOR):
            archived = create_product({"company_id": COMPANY_A, "sku": "old-1", "name": "Old", "unit_code": "pcs"})
            update_product({"company_id": COMPANY_A, "product_id": archived["product_id"], "active": 0})
            result = run(
                "333-3\ti1\t2026-12-01\tRAM-001\t1", "333-3\ti2\t2026-12-01\tNOPE-9\t1",
                "444-4\ti1\t2026-12-01\tOLD-1\t1",
                "555-5\ti1\tyesterday\tRAM-001\t1",
                "666-6\ti1\t2026-12-01\tRAM-001\t1",
            )
            self.assertEqual((result["orders_new"], result["orders_review"]), (1, 3))
            self.assertEqual(sorted(p["reason"] for p in result["problems"]), ["archived_sku", "malformed", "unmapped_sku"])
            self.assertEqual([o["external_order_id"] for o in list_orders(COMPANY_A)["orders"]], ["666-6"])
            self.assertEqual(len(list_import_reviews(COMPANY_A)["reviews"]), 3)
            # A repeat does not pile up the same open review items.
            run("333-3\ti1\t2026-12-01\tRAM-001\t1", "333-3\ti2\t2026-12-01\tNOPE-9\t1")
            self.assertEqual(frappe.db.count(REVIEW, {"company": COMPANY_A, "status": "open", "reason": "unmapped_sku"}), 1)

    def test_fixing_the_catalog_lets_the_order_in_and_closes_its_review(self):
        with signed_in_as(ADMINISTRATOR):
            row = "777-7\ti1\t2026-12-01\tNEW-77\t4"
            self.assertEqual(run(row)["orders_review"], 1)
            create_product({"company_id": COMPANY_A, "sku": "new-77", "name": "Seventy-seven", "unit_code": "pcs"})
            self.assertEqual(run(row)["orders_new"], 1)
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])
            self.assertEqual(len(list_import_reviews(COMPANY_A, "resolved")["reviews"]), 1)

    def test_a_preview_writes_nothing(self):
        with signed_in_as(ADMINISTRATOR):
            before = frappe.db.count(ORDER) + frappe.db.count(REVIEW)
            result = run("888-8\ti1\t2026-12-01\tRAM-001\t1", "999-9\ti1\t2026-12-01\tNOPE\t1", dry_run="1")
            self.assertEqual((result["dry_run"], result["orders_new"], result["orders_review"]), (True, 1, 1))
            self.assertEqual(frappe.db.count(ORDER) + frappe.db.count(REVIEW), before)

    def test_roles_and_bad_input(self):
        for actor in (OWNER, VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: run("1\ti\t2026-12-01\tRAM-001\t1")), "permission_denied")
                self.assertEqual(code(self, lambda: list_orders(COMPANY_A)), "permission_denied")
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: import_orders({"company_id": COMPANY_A, "seller_account": "S", "marketplace": "DE", "file_text": "sku\n1"})), "validation_error")
            self.assertEqual(code(self, lambda: run("1\ti\t2026-12-01\tRAM-001\t1", marketplace="d e")), "validation_error")
            self.assertEqual(code(self, lambda: run("1\ti\t2026-12-01\tRAM-001\t1", surprise=1)), "validation_error")
