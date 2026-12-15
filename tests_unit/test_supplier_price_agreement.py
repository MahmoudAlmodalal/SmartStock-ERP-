import unittest
from types import SimpleNamespace
from unittest.mock import create_autospec
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import suppliers
from smartstock.fixture_data import PRODUCT_A


class TestSupplierPriceAgreement(unittest.TestCase):
    def test_supplier_index_passes_filters_and_projection_as_distinct_keywords(self):
        # Pinned Frappe treats its second positional argument as the selected fields.
        def get_all(doctype, fields=None, *, filters=None, order_by=None):
            return []

        query = create_autospec(get_all)
        query.return_value = []
        access = SimpleNamespace(company_id="11111111-1111-4111-8111-111111111111",
                                 capabilities=("view_catalog", "manage_invoices"))
        with (patch.object(suppliers.frappe, "get_all", query, create=True),
              patch.object(suppliers.frappe, "conf", {}, create=True),
              patch.object(suppliers, "require_company_access", return_value=access),
              patch.object(suppliers, "_price_agreement_currency", return_value=None)):
            self.assertEqual(suppliers.list_supplier_orders(access.company_id), {"orders": []})
        query.assert_called_once_with(suppliers.SUPPLIER_ORDER, fields=["name", "agreed_currency"],
                                      filters={"company": access.company_id}, order_by="creation asc")

    def test_prices_are_canonical_and_require_exact_scale_without_rounding(self):
        self.assertEqual(suppliers._agreed_rate("100.0000"), "100")
        self.assertEqual(suppliers._agreed_rate("0.0100"), "0.01")
        self.assertEqual(suppliers._agreed_rate("3.5234"), "3.5234")
        for value in ("0", "1.12345", "1e2", "9,50", " 9", "-9", "NaN", "+9", "0009", "1000000000", 1, True, None):
            with self.subTest(value=value), self.assertRaises(suppliers.AccessError):
                suppliers._agreed_rate(value)

    def test_priced_and_legacy_lines_cannot_be_mixed(self):
        legacy = {"product_id": PRODUCT_A, "quantity": 3}
        priced = {**legacy, "agreed_unit_rate": "20.00"}
        self.assertEqual(suppliers._parse_lines({"lines": [legacy]}), ([(PRODUCT_A, 3)], {}))
        self.assertEqual(suppliers._parse_lines({"lines": [priced]}, priced=True), ([(PRODUCT_A, 3)], {PRODUCT_A: "20"}))
        for enabled, row in ((True, legacy), (False, priced)):
            with self.subTest(enabled=enabled), self.assertRaises(suppliers.AccessError):
                suppliers._parse_lines({"lines": [row]}, priced=enabled)

    def test_purchase_costs_require_currency_and_cannot_mix_with_agreed_rates(self):
        line = {"product_id": PRODUCT_A, "quantity": 3, "unit_cost": "20.00"}
        purchase = {"currency": "USD", "lines": [line]}
        self.assertEqual(suppliers._parse_lines(purchase), ([(PRODUCT_A, 3)], {}))
        with self.assertRaises(suppliers.AccessError):
            suppliers._parse_lines({"lines": [line]})
        with self.assertRaises(suppliers.AccessError):
            suppliers._parse_lines({**purchase, "lines": [{**line, "agreed_unit_rate": "12"}]}, priced=True)

    def test_corrupt_or_duplicate_agreement_is_not_used_as_receipt_evidence(self):
        valid = SimpleNamespace(product=PRODUCT_A, agreed_unit_rate="10")
        missing = SimpleNamespace(product=PRODUCT_A, agreed_unit_rate=None)
        with patch.object(suppliers.frappe, "db", Mock(), create=True) as db:
            db.get_values.return_value = [valid]
            self.assertEqual(suppliers._stored_agreements("order-1"), {PRODUCT_A: "10"})
            self.assertTrue(db.get_values.call_args.kwargs["for_update"])
            for rows in ([], [valid, missing], [valid, valid]):
                db.get_values.return_value = rows
                with self.assertRaises(suppliers.AccessError) as error:
                    suppliers._stored_agreements("order-1")
                self.assertEqual(error.exception.code, "receipt_agreement_mismatch")

    def test_price_summary_never_exposes_partial_or_unverified_amounts(self):
        with patch.object(suppliers, "_stored_agreements") as evidence:
            read = {"lines": [{"product_id": "A"}, {"product_id": "B"}]}
            evidence.return_value = {"A": "100.0000", "B": "3.25"}
            suppliers._show_price_agreement(read, "EUR", "order-1")
            evidence.assert_called_once_with("order-1", for_update=False)
            self.assertEqual(read, {"agreed_currency": "EUR", "lines": [
                {"product_id": "A", "agreed_unit_rate": "100"}, {"product_id": "B", "agreed_unit_rate": "3.25"},
            ]})
            for wrong in ({"A": "100.00"}, {"A": "100.00", "B": "NaN"}, {"A": "100", "B": "10", "C": "20"}):
                with self.subTest(wrong=wrong):
                    read = {"lines": [{"product_id": "A"}, {"product_id": "B"}]}
                    evidence.return_value = wrong
                    suppliers._show_price_agreement(read, "EUR", "order-1")
                    self.assertEqual(read, {"agreement_unavailable": True, "lines": [{"product_id": "A"}, {"product_id": "B"}]})

    def test_price_readback_batches_only_scoped_order_ids_and_keeps_bad_rows_separate(self):
        orders = [{"order_id": order, "lines": [{"product_id": "A"}]} for order in ("A1", "A2", "legacy")]
        with patch.object(suppliers.frappe, "db", Mock(), create=True) as db:
            db.get_values.return_value = [
                SimpleNamespace(parent="A1", product="A", agreed_unit_rate="10.00"),
                SimpleNamespace(parent="OUTSIDE", product="A", agreed_unit_rate="999.00"),
            ]
            suppliers._add_price_agreement_summaries(orders, {"A1": "EUR", "A2": "EUR"})
            self.assertEqual(db.get_values.call_count, 1)
            self.assertEqual(db.get_values.call_args.args[1], {"parent": ["in", ["A1", "A2"]], "parenttype": suppliers.SUPPLIER_ORDER})
        self.assertEqual(orders, [
            {"order_id": "A1", "agreed_currency": "EUR", "lines": [{"product_id": "A", "agreed_unit_rate": "10"}]},
            {"order_id": "A2", "agreement_unavailable": True, "lines": [{"product_id": "A"}]},
            {"order_id": "legacy", "lines": [{"product_id": "A"}]},
        ])
