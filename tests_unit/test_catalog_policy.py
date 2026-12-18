"""SS-02 (#38): catalog, barcode and pricing policy."""

import unittest
from datetime import date

from smartstock.catalog_policy import (
    BarcodeMapping,
    BarcodeRegistry,
    CatalogError,
    PackagingUnit,
    PriceRule,
    Product,
    can_sell,
    check_margin,
    convert_to_base,
    freeze_price,
    historical_view,
    is_compatible,
    resolve_price,
    under_warranty,
    validate_bulk_import,
    validate_capture,
    warranty_until,
)

ON = date(2026, 12, 18)


def product(**kw):
    return Product("company-a", "gpu-4070", "RTX 4070", **kw)


class ProductTest(unittest.TestCase):
    def test_kinds_and_serial_rules(self):
        self.assertTrue(product(kind="finished_device", tracking="serial").requires_serials)
        with self.assertRaises(CatalogError):
            product(kind="finished_device")  # serial capture is mandatory
        with self.assertRaises(CatalogError):
            product(kind="service", tracking="batch")
        with self.assertRaises(CatalogError):
            product(kind="mystery")

    def test_archived_retained_for_history_not_sellable(self):
        archived = product(archived=True)
        self.assertFalse(can_sell(archived))
        view = historical_view(archived)
        self.assertEqual((view["sku"], view["name"]), ("GPU-4070", "RTX 4070"))
        self.assertTrue(can_sell(product()))

    def test_packaging_conversion_20_unit_carton(self):
        carton = PackagingUnit("carton20", 20)
        self.assertEqual(convert_to_base(3, carton), 60)
        with self.assertRaises(CatalogError):
            PackagingUnit("carton", 0)

    def test_tracked_carton_requires_individual_serials(self):
        tracked = product(tracking="serial")
        self.assertTrue(validate_capture(tracked, 2, serials=("S1", "S2")))
        with self.assertRaises(CatalogError):  # duplicate serials
            validate_capture(tracked, 2, serials=("S1", "S1"))
        with self.assertRaises(CatalogError):  # one serial for a 20-unit carton
            validate_capture(tracked, 20, serials=("CARTON-1",))
        with self.assertRaises(CatalogError):  # batch required
            validate_capture(product(tracking="batch"), 5)
        self.assertTrue(validate_capture(product(tracking="batch"), 5, batch="LOT-9"))

    def test_warranty_period_configurable_and_clamped(self):
        self.assertEqual(warranty_until(date(2026, 1, 31), 1), date(2026, 2, 28))
        covered = product(warranty_months=24)
        self.assertTrue(under_warranty(covered, date(2026, 1, 1), date(2027, 12, 31)))
        self.assertFalse(under_warranty(covered, date(2026, 1, 1), date(2028, 1, 2)))
        self.assertFalse(under_warranty(product(), date(2026, 1, 1), date(2026, 1, 2)))

    def test_compatibility_and_alternatives_metadata(self):
        board = Product("company-a", "mb-1", "Board", attributes=(("socket", "AM5"),),
                        alternatives=("mb-2",), compatible_with=("cpu-1",))
        self.assertEqual(board.alternatives, ("MB-2",))
        self.assertTrue(is_compatible(board, "cpu-1", {"socket": "AM5"}))
        self.assertFalse(is_compatible(board, "cpu-1", {"socket": "LGA1700"}))
        self.assertFalse(is_compatible(board, "cpu-9"))


class BarcodeTest(unittest.TestCase):
    def test_multiple_barcodes_one_product_packaging_each(self):
        registry = BarcodeRegistry([
            BarcodeMapping("company-a", "4006381333931", "gpu-4070", "pcs"),
            BarcodeMapping("company-a", "SUPPLIER-CARTON", "gpu-4070", "carton20"),
        ])
        self.assertEqual(registry.resolve("company-a", "SUPPLIER-CARTON").packaging_code,
                         "carton20")
        # Company-scoped: same barcode elsewhere is a different identity.
        registry.register(BarcodeMapping("company-b", "4006381333931", "other"))
        self.assertIsNone(registry.resolve("company-c", "4006381333931"))

    def test_barcode_cannot_map_to_two_products(self):
        registry = BarcodeRegistry([BarcodeMapping("company-a", "X1", "gpu-4070")])
        with self.assertRaises(CatalogError):
            registry.register(BarcodeMapping("company-a", "X1", "gpu-4080", "carton20"))

    def test_unknown_barcode_needs_independent_approval(self):
        registry = BarcodeRegistry()
        registry.propose_unknown("company-a", "NEW-1", "gpu-4070", "pcs", "receiver-1")
        self.assertIsNone(registry.resolve("company-a", "NEW-1"))  # pending never resolves
        with self.assertRaises(CatalogError):
            registry.approve_unknown("company-a", "NEW-1",
                                     approver="receiver-1", proposed_by="receiver-1")
        registry.approve_unknown("company-a", "NEW-1",
                                 approver="supervisor-1", proposed_by="receiver-1")
        self.assertEqual(registry.resolve("company-a", "NEW-1").sku, "GPU-4070")


class PricingTest(unittest.TestCase):
    def rules(self):
        return [
            PriceRule("gpu-4070", 60000),
            PriceRule("gpu-4070", 58000, branch_id="berlin"),
            PriceRule("gpu-4070", 55000, customer_id="cust-1"),
            PriceRule("gpu-4070", 52000, customer_id="cust-1", branch_id="berlin"),
            PriceRule("gpu-4070", 50000, min_quantity=10),
            PriceRule("gpu-4070", 1, valid_to=date(2026, 1, 1)),  # expired
        ]

    def test_customer_branch_quantity_and_date_resolution(self):
        rules = self.rules()
        self.assertEqual(resolve_price(rules, "gpu-4070", on=ON).unit_price_cents, 60000)
        self.assertEqual(resolve_price(rules, "gpu-4070", branch_id="berlin",
                                       on=ON).unit_price_cents, 58000)
        self.assertEqual(resolve_price(rules, "gpu-4070", customer_id="cust-1",
                                       branch_id="berlin", on=ON).unit_price_cents, 52000)
        self.assertEqual(resolve_price(rules, "gpu-4070", quantity=10,
                                       on=ON).unit_price_cents, 50000)
        self.assertEqual(resolve_price(rules, "unknown", on=ON).status, "no_rule")

    def test_conflicting_rules_require_explicit_resolution(self):
        rules = [PriceRule("gpu-4070", 55000, customer_id="cust-1"),
                 PriceRule("gpu-4070", 54000, customer_id="cust-1")]
        decision = resolve_price(rules, "gpu-4070", customer_id="cust-1", on=ON)
        self.assertEqual(decision.status, "conflict")
        self.assertTrue(decision.requires_explicit_resolution)
        self.assertEqual(decision.conflicting_prices, (54000, 55000))
        with self.assertRaises(CatalogError):
            freeze_price(decision, "gpu-4070", 1, ON)

    def test_frozen_price_independent_of_later_catalog_changes(self):
        decision = resolve_price(self.rules(), "gpu-4070", on=ON)
        frozen = freeze_price(decision, "gpu-4070", 2, ON)
        later = resolve_price([PriceRule("gpu-4070", 70000)], "gpu-4070", on=ON)
        self.assertEqual(frozen.unit_price_cents, 60000)
        self.assertEqual(frozen.total_cents, 120000)
        self.assertEqual(later.unit_price_cents, 70000)

    def test_minimum_margin_requires_approval_below_floor(self):
        ok = check_margin(10000, 8000, 1500)  # 20% margin vs 15% floor
        self.assertTrue(ok.allowed)
        low = check_margin(10000, 9000, 1500)  # 10% margin
        self.assertFalse(low.allowed)
        self.assertTrue(low.approval_required)
        self.assertEqual(low.reason, "below_minimum_margin")


class BulkImportTest(unittest.TestCase):
    def test_invalid_rows_identified_before_posting(self):
        rows = [
            {"sku": "A-1", "name": "One", "barcode": "111"},
            {"sku": "a-1", "name": "Duplicate SKU"},
            {"sku": "B-2", "name": "Dup barcode", "barcode": "111"},
            {"sku": "C-3", "name": "Bad kind", "kind": "mystery"},
            {"name": "No SKU"},
        ]
        result = validate_bulk_import(rows, existing_skus=("Z-9",))
        self.assertFalse(result.posting_allowed)
        self.assertTrue(result.rows[0].valid)
        self.assertIn("duplicate_sku", result.rows[1].errors)
        self.assertIn("duplicate_barcode", result.rows[2].errors)
        self.assertFalse(result.rows[3].valid)
        self.assertFalse(result.rows[4].valid)

    def test_clean_import_may_post(self):
        result = validate_bulk_import([{"sku": "A-1", "name": "One"}])
        self.assertTrue(result.posting_allowed)


if __name__ == "__main__":
    unittest.main()
