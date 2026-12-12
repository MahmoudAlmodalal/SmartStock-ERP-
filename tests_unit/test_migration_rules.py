import copy
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conftest  # noqa: F401

from smartstock import migration_rules as rules


def u():
    return str(uuid.uuid4())


def export():
    c1, c2, w1, w2, o1, o2, v = u(), u(), u(), u(), u(), u(), u()
    return {
        "users": [{"id": o1, "email": "owner1@example.test"}, {"id": o2, "email": "owner2@example.test"}, {"id": v, "email": "viewer@example.test"}],
        "companies": [{"id": c1, "name": "Synthetic A", "abbr": "SYA"}, {"id": c2, "name": "Synthetic B", "abbr": "SYB"}],
        "memberships": [
            {"company_id": c1, "user_id": o1, "role": "Owner", "active": True},
            {"company_id": c1, "user_id": v, "role": "Viewer", "active": True},
            {"company_id": c2, "user_id": o2, "role": "Owner", "active": True},
        ],
        "products": [
            {"id": u(), "company_id": c1, "sku": "RAM-001", "name": "RAM", "unit": "pcs"},
            {"id": u(), "company_id": c2, "sku": "ram-001", "name": "RAM", "unit": "pcs"},
        ],
        "warehouses": [{"id": w1, "company_id": c1, "name": "Hall 1"}, {"id": w2, "company_id": c2, "name": "Hall 2"}],
        "locations": [{"id": u(), "company_id": c1, "warehouse_id": w1, "code": "40-10-2"}, {"id": u(), "company_id": c2, "warehouse_id": w2, "code": "40-10-2"}],
    }


def codes(e):
    return sorted(x["code"] for x in rules.preflight(e)["errors"])


class TestPreflight(unittest.TestCase):
    def test_export_decoder_allows_bom_and_metadata_without_opening_stock(self):
        self.assertEqual(rules.decode_export(b'\xef\xbb\xbf{"users": []}'), {"users": []})

    def test_export_decoder_refuses_ambiguous_values_without_echoing_the_file(self):
        for raw in (b'{"private-key": 1, "private-key": 2}', b'{"x": Infinity}', b'{"x": -Infinity}',
                    b'{"x": NaN}', b'{"x": 1e999}', b'{"opening_stock": [{"quantity": 1, "quantity": 2}]}', b"\xff"):
            with self.subTest(raw=raw), self.assertRaisesRegex(rules.ExportFileError, "unique field names and finite numbers"):
                rules.decode_export(raw)

    def test_opening_stock_uses_one_valued_balance_per_product_and_shelf(self):
        data = export()
        company, product, shelf = data["companies"][0], data["products"][0], data["locations"][0]
        opening = {
            "company_id": company["id"], "product_id": product["id"], "location_id": shelf["id"],
            "quantity": 3, "valuation_rate": "21.25",
        }
        data["opening_stock"] = [opening]
        report = rules.preflight(data)
        self.assertTrue(report["ok"], report["errors"])
        self.assertIn("opening_stock", report["checksums"])
        data["opening_stock"].append({**opening, "valuation_rate": "21.257"})
        self.assertEqual(codes(data), ["bad_valuation_rate", "duplicate_opening_stock"])
        data["opening_stock"] = [{**opening, "location_id": data["locations"][1]["id"]}]
        self.assertEqual(codes(data), ["tenant_mismatch"])

    def test_a_clean_export_passes_and_the_same_sku_may_exist_in_two_companies(self):
        report = rules.preflight(export())
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(len(report["counts"]), 2)

    def test_counts_and_checksums_are_the_same_on_a_rerun_in_any_order(self):
        e = export()
        r = copy.deepcopy(e)
        r["products"].reverse()
        self.assertEqual(rules.preflight(e)["checksums"], rules.preflight(r)["checksums"])
        self.assertEqual(rules.preflight(e)["counts"], rules.preflight(r)["counts"])

    def test_a_company_without_an_active_owner_fails(self):
        e = export()
        e["memberships"][0]["active"] = False
        self.assertEqual(codes(e), ["owner_count"])

    def test_active_company_rejects_its_disabled_owner_but_keeps_disabled_non_owners(self):
        e = export()
        e["users"][2]["enabled"] = False
        self.assertTrue(rules.preflight(e)["ok"])
        e["users"][0]["enabled"] = False
        self.assertEqual(codes(e), ["owner_user_disabled"])
        e["companies"][0]["active"] = False
        self.assertTrue(rules.preflight(e)["ok"])

    def test_owner_related_state_flags_require_json_booleans(self):
        e = export()
        e["users"][2]["enabled"] = "false"
        e["companies"][0]["active"] = 1
        e["memberships"][1]["active"] = None
        self.assertEqual(codes(e), ["bad_company_active", "bad_membership_active", "bad_user_enabled"])

    def test_two_active_owners_fail(self):
        e = export()
        e["memberships"][1]["role"] = "Owner"
        self.assertEqual(codes(e), ["owner_count"])

    def test_malformed_and_duplicate_skus_fail(self):
        e = export()
        e["products"] += [{"id": u(), "company_id": e["companies"][0]["id"], "sku": " ram-001 ", "name": "n", "unit": "pcs"}, {"id": u(), "company_id": e["companies"][0]["id"], "sku": "X" * 65, "name": "n", "unit": "pcs"}, {"id": u(), "company_id": e["companies"][0]["id"], "sku": "  ", "name": "n", "unit": "pcs"}]
        self.assertEqual(codes(e), ["bad_sku", "bad_sku", "duplicate_sku"])

    def test_a_decomposed_sku_is_flagged(self):
        e = export()
        e["products"][0]["sku"] = "CAFE\u0301-1"
        self.assertEqual(codes(e), ["sku_not_composed"])

    def test_warehouse_assignments_are_unique_and_belong_to_the_members_company(self):
        e = export()
        home, other = [warehouse["id"] for warehouse in e["warehouses"]]
        member = e["memberships"][1]
        member["warehouse_ids"] = [home]
        self.assertTrue(rules.preflight(e)["ok"])
        member["warehouse_ids"] = [home, home, other, u(), False, {}]
        self.assertEqual(codes(e), [
            "bad_assignment_warehouse_id", "bad_assignment_warehouse_id", "duplicate_warehouse_assignment",
            "unknown_assignment_warehouse", "warehouse_assignment_tenant_mismatch",
        ])

    def test_warehouse_assignment_must_be_a_list_not_a_single_string_or_null(self):
        for value in (u(), None, {"id": u()}):
            with self.subTest(value=value):
                e = export()
                e["memberships"][1]["warehouse_ids"] = value
                self.assertEqual(codes(e), ["bad_warehouse_assignments"])

    def test_tenant_mismatches_fail(self):
        e = export()
        e["locations"][0]["company_id"] = e["companies"][1]["id"]
        e["products"][0]["company_id"] = u()
        e["memberships"][1]["user_id"] = u()
        self.assertEqual(codes(e), ["tenant_mismatch", "tenant_mismatch", "unknown_user"])

    def test_bad_emails_roles_units_and_codes_fail_with_a_reviewable_entry(self):
        e = export()
        e["users"][2]["email"] = "not-an-email"
        e["users"][1]["email"] = "OWNER1@example.test"
        e["memberships"][1]["role"] = "Boss"
        e["products"][0]["unit"] = "kg"
        e["locations"].append(dict(e["locations"][0], id=u()))
        report = rules.preflight(e)
        self.assertEqual(sorted(x["code"] for x in report["errors"]), ["bad_email", "bad_role", "bad_unit", "duplicate_code", "duplicate_email"])
        self.assertTrue(all(x["entity"] and "message" in x for x in report["errors"]))

    def test_company_names_cannot_merge_separate_company_ids(self):
        e = export()
        e["companies"][0]["name"] = "Café Warehouse"
        e["companies"][1]["name"] = " cafe\u0301 warehouse "
        self.assertEqual(codes(e), ["duplicate_company_name"])

    def test_reused_company_abbreviation_is_rejected_even_for_distinct_company_names(self):
        e = export()
        e["companies"][1]["abbr"] = e["companies"][0]["abbr"].lower()
        self.assertEqual(codes(e), ["duplicate_company_abbr"])

    def test_warehouse_labels_must_not_map_two_records_to_the_same_target_name(self):
        e = export()
        first, second = e["warehouses"]
        second["name"] = first["name"]
        self.assertTrue(rules.preflight(e)["ok"], "Different company suffixes keep equal names separate.")
        e["warehouses"].append({**first, "id": u(), "name": " hall 1 "})
        self.assertEqual(codes(e), ["duplicate_warehouse_target"])

    def test_shelf_label_does_not_reuse_a_warehouse_name(self):
        e = export()
        first = e["warehouses"][0]
        e["locations"][0]["code"] = "A-01"
        e["warehouses"].append({**first, "id": u(), "name": "Hall 1 a-01"})
        self.assertEqual(codes(e), ["duplicate_warehouse_target"])

    def test_missing_names_abbreviations_and_bad_location_codes_fail(self):
        e = export()
        e["companies"][0]["abbr"] = "X"
        e["warehouses"][0]["name"] = ""
        e["products"][0]["name"] = ""
        e["locations"][0]["code"] = "bad code!"
        self.assertEqual(codes(e), ["bad_abbr", "bad_code", "bad_name", "bad_name"])

    def test_a_warehouse_employee_role_is_accepted(self):
        e = export()
        e["memberships"][1]["role"] = "Warehouse Employee"
        self.assertTrue(rules.preflight(e)["ok"])

    def test_an_export_that_is_not_an_object_is_one_error(self):
        self.assertEqual(codes([]), ["not_an_object"])


if __name__ == "__main__":
    unittest.main()
