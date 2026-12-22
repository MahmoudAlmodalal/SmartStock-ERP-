"""Catalog management tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.catalog import validate_import, create_product, find_by_barcode, get_product, update_product
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, COMPANY_B, OWNER, PRODUCT_A, PRODUCT_B, SINGLE_RECEIVER, VIEWER
from smartstock.members import AUDIT
from smartstock.stock_reads import list_products
from smartstock.test_invitations import acting_as
from smartstock.test_receiving import signed_in_as


def code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


def new(company=COMPANY_A, **fields):
    return create_product({"company_id": company, "sku": "ram-002", "name": "Module 2", "unit_code": "pcs", **fields})


class TestCatalog(IntegrationTestCase):
    def test_create_canonicalizes_the_sku_and_rejects_duplicates_even_archived(self):
        with signed_in_as(ADMINISTRATOR):
            made = new(sku="  ram-002 ", approved_rate="12.50", barcode="4006381333931")
            self.assertEqual(made["sku"], "RAM-002")
            self.assertEqual(made["approved_rate"], "12.50")
            self.assertEqual(code(self, lambda: new(sku="RAM-002")), "duplicate_product")
            self.assertEqual(code(self, lambda: new(sku="ram-003", barcode="4006381333931")), "duplicate_product")
            update_product({"company_id": COMPANY_A, "product_id": made["product_id"], "active": 0})
            self.assertEqual(code(self, lambda: new(sku="RAM-002")), "duplicate_product")
            self.assertEqual(code(self, lambda: new(sku="RAM-001")), "duplicate_product")

    def test_two_companies_keep_independent_ram_001(self):
        # The fixtures already hold RAM-001 in both companies.
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: new(sku="ram-001")), "duplicate_product")
            self.assertEqual([p["sku"] for p in list_products(COMPANY_A)["products"]], ["RAM-001"])
        self.assertNotEqual(frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item"), frappe.db.get_value("SmartStock Company Product", PRODUCT_B, "item"))

    def test_input_is_validated(self):
        with signed_in_as(ADMINISTRATOR):
            for fields in ({"sku": ""}, {"sku": "x" * 65}, {"name": " "}, {"unit_code": "kg"}, {"approved_rate": "0"}, {"approved_rate": "1.234"}, {"barcode": "bad code"}, {"surprise": 1}):
                self.assertEqual(code(self, lambda f=fields: new(sku=f.pop("sku", "ram-009"), **f)), "validation_error", fields)

    def test_roles_and_company_scope(self):
        for actor in (OWNER, VIEWER, SINGLE_RECEIVER):  # the documented Owner role has no catalog capability
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: new()), "permission_denied")
                self.assertEqual(code(self, lambda: get_product(COMPANY_A, PRODUCT_A)), "permission_denied")
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: new(company=COMPANY_B)), "permission_denied")
            self.assertEqual(code(self, lambda: update_product({"company_id": COMPANY_A, "product_id": PRODUCT_B, "name": "x"})), "product_not_found")

    # A real session switch commits and rolls back, so the viewer reads use acting_as inside one outer block.
    def test_update_and_barcode_lookup_with_scoped_read(self):
        with signed_in_as(ADMINISTRATOR):
            pid = new(barcode="ABC-1")["product_id"]
            update_product({"company_id": COMPANY_A, "product_id": pid, "name": "Renamed", "approved_rate": "13.00"})
            self.assertEqual(get_product(COMPANY_A, pid)["name"], "Renamed")
            self.assertEqual(get_product(COMPANY_A, pid)["approved_rate"], "13.00")
            with acting_as(VIEWER):
                found = find_by_barcode(COMPANY_A, "ABC-1")
                self.assertEqual(found["product_id"], pid)
                self.assertNotIn("approved_rate", found)
                self.assertEqual(code(self, lambda: find_by_barcode(COMPANY_A, "NOPE")), "product_not_found")

    def test_stale_product_editor_cannot_overwrite_a_newer_rename_or_price(self):
        with signed_in_as(ADMINISTRATOR):
            pid = new(approved_rate="5.00")["product_id"]
            target = {"company_id": COMPANY_A, "product_id": pid}
            initial = get_product(COMPANY_A, pid)
            update_product({**target, "name": "Renamed in another tab", "revision": initial["revision"]})
            renamed = get_product(COMPANY_A, pid)
            self.assertNotEqual(initial["revision"], renamed["revision"])
            update_product({**target, "sales_rate": "17.50", "revision": renamed["revision"]})
            revised = get_product(COMPANY_A, pid)
            self.assertNotEqual(renamed["revision"], revised["revision"])
            before = frappe.db.count(AUDIT, {"company": COMPANY_A, "membership": pid})
            self.assertEqual(code(self, lambda: update_product({**target, "name": initial["name"],
                "sales_rate": "99.00", "revision": initial["revision"]})), "idempotency_conflict")
            self.assertEqual(get_product(COMPANY_A, pid), revised)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "membership": pid}), before)

    def test_archive_hides_the_barcode_and_is_audited(self):
        with signed_in_as(ADMINISTRATOR):
            pid = new(barcode="ABC-2")["product_id"]
            update_product({"company_id": COMPANY_A, "product_id": pid, "active": 0})
            self.assertEqual(get_product(COMPANY_A, pid)["active"], False)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "membership": pid}), 2)
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: find_by_barcode(COMPANY_A, "ABC-2")), "product_not_found")

    def test_same_unit_write_is_accepted_and_movement_flag_matches_the_ledger(self):
        # Only "pcs" is approved, so a real unit change cannot be exercised until a second unit is approved.
        with signed_in_as(ADMINISTRATOR):
            pid = new(approved_rate="5.00")["product_id"]
            update_product({"company_id": COMPANY_A, "product_id": pid, "unit_code": "pcs"})
            self.assertFalse(get_product(COMPANY_A, pid)["has_movements"])
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            moved = bool(frappe.db.exists("Stock Ledger Entry", {"item_code": item}))
            self.assertEqual(get_product(COMPANY_A, PRODUCT_A)["has_movements"], moved)

    def test_import_validation_reports_row_problems_and_writes_nothing(self):
        with signed_in_as(ADMINISTRATOR):
            before = frappe.db.count("SmartStock Company Product")
            rows = [
                {"sku": "new-1", "name": "One", "unit_code": "pcs", "approved_rate": "2.50"},
                {"sku": "NEW-1", "name": "Dup in file", "unit_code": "pcs"},
                {"sku": "ram-001", "name": "Exists", "unit_code": "pcs"},
                {"sku": "new-2", "name": "Bad unit", "unit_code": "kg"},
                {"sku": "new-3", "name": "Bad rate", "unit_code": "pcs", "approved_rate": "1.234"},
            ]
            result = validate_import({"company_id": COMPANY_A, "rows": rows})
            self.assertEqual((result["rows"], result["valid"]), (5, 1))
            self.assertEqual([(e["row"], e["field"]) for e in result["errors"]], [(2, "sku"), (3, "sku"), (4, "unit_code"), (5, "approved_rate")])
            self.assertEqual([(e["reason"], e.get("related_row")) for e in result["errors"]],
                             [("repeated_value", 1), ("existing_value", None),
                              ("invalid_field", None), ("invalid_field", None)])
            self.assertEqual(frappe.db.count("SmartStock Company Product"), before)
            self.assertEqual(code(self, lambda: validate_import({"company_id": COMPANY_A, "rows": []})), "validation_error")
        with signed_in_as(VIEWER):
            self.assertEqual(code(self, lambda: validate_import({"company_id": COMPANY_A, "rows": rows})), "permission_denied")

    def test_import_review_reports_unsupported_and_malformed_fields_without_posting(self):
        with signed_in_as(ADMINISTRATOR):
            counts = lambda: (frappe.db.count("SmartStock Company Product"), frappe.db.count("Item"))
            before = counts()
            base = {"name": "Catalog rehearsal", "unit_code": "pcs"}
            rows = [
                {**base, "sku": "CAT-INVALID-UNIT", "unit_code": ["pcs"]},
                {**base, "sku": "CAT-INVALID-PRICE", "sales_rate": "1.234"},
                {**base, "sku": "CAT-INVALID-TRACKING", "tracking": "lot_number"},
                {**base, "sku": "CAT-UNKNOWN-FIELD", "company_id": COMPANY_A, "case_size": "twenty"},
                {**base, "sku": "CAT-VALID", "sales_rate": "7.50", "tracking": "none"},
            ]
            result = validate_import({"company_id": COMPANY_A, "rows": rows})
            self.assertEqual((result["rows"], result["valid"]), (5, 1))
            self.assertEqual([(entry["row"], entry["field"]) for entry in result["errors"]],
                             [(1, "unit_code"), (2, "sales_rate"), (3, "tracking"),
                              (4, "case_size"), (4, "company_id")])
            self.assertEqual(code(self, lambda: new(sku="CAT-INVALID-UNIT", unit_code=["pcs"])), "validation_error")
            self.assertEqual(counts(), before)


    def test_catalog_import_checks_only_file_identities_and_reserves_archived_codes(self):
        from unittest.mock import patch

        with signed_in_as(ADMINISTRATOR):
            archive = new(sku="CAT-ARCHIVED-REVIEW", barcode="001204020")["product_id"]
            update_product({"company_id": COMPANY_A, "product_id": archive, "active": 0})
            before = frappe.db.count("SmartStock Company Product")
            with patch("smartstock.catalog.frappe.get_all", wraps=frappe.get_all) as get_all:
                result = validate_import({"company_id": COMPANY_A, "rows": [
                    {"sku": " cat-archived-review ", "name": "Existing", "unit_code": "pcs"},
                    {"sku": "CAT-NEW-REVIEW", "name": "Barcode collision", "barcode": "001204020", "unit_code": "pcs"},
                    {"sku": "CAT-VALID-REVIEW", "name": "Good", "unit_code": "pcs"},
                ]})
                lookups = [call for call in get_all.call_args_list
                           if call.args and call.args[0] == "SmartStock Company Product"]
            self.assertEqual([c.args[1] for c in lookups], [
                {"company": COMPANY_A, "sku": ["in", ["CAT-ARCHIVED-REVIEW", "CAT-NEW-REVIEW", "CAT-VALID-REVIEW"]]},
                {"company": COMPANY_A, "barcode": ["in", ["001204020"]]},
            ])
            self.assertEqual([(e["row"], e["field"], e["reason"]) for e in result["errors"]],
                             [(1, "sku", "existing_value"), (2, "barcode", "existing_value")])
            self.assertEqual(result["valid"], 1)
            self.assertEqual(frappe.db.count("SmartStock Company Product"), before)
