"""SS-07 wiring: channel/validity config, order/quote/amendment previews."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import sales_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"


def access(capabilities=("manage_orders",)):
    return Row(actor="sales@example.com", company_id=COMPANY,
               capabilities=capabilities)


def customer(**overrides):
    payload = {
        "customer_id": "C-1", "kind": "business", "name": "Acme",
        "tax_id": "TAX-1", "credit_limit_cents": 100000,
        "addresses": [{"address_id": "A-1", "label": "Main",
                       "line": "1 Road", "city": "Riyadh"}],
    }
    payload.update(overrides)
    return payload


def body(**overrides):
    payload = {
        "company_id": COMPANY, "order_id": "SO-1", "channel": "store",
        "delivery_address_id": "A-1", "customer": customer(),
        "lines": [{"sku": "sku-1", "quantity": 5, "unit_price_cents": 1000}],
    }
    payload.update(overrides)
    return payload


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, channels=("store", "phone"),
                   validity=14, capabilities=("manage_orders",)):
        config = {"smartstock_sales_channels": list(channels),
                  "smartstock_quote_validity_days": validity}
        with (
            patch.object(wiring, "require_company_access",
                         return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf",
                         Mock(get=lambda key: config.get(key)), create=True),
        ):
            return func(payload)


class ConfigParsing(unittest.TestCase):
    def test_channels_list_dict_and_fail_closed(self):
        self.assertEqual(
            wiring.parse_channels(["store", "store", "fax"], COMPANY),
            ("store",))
        self.assertEqual(
            wiring.parse_channels({COMPANY: ["phone"]}, COMPANY), ("phone",))
        self.assertEqual(
            wiring.parse_channels({"*": ["messaging"]}, COMPANY),
            ("messaging",))
        self.assertEqual(wiring.parse_channels(None, COMPANY), ())
        self.assertEqual(wiring.parse_channels("store", COMPANY), ())

    def test_validity_dict_and_fail_closed(self):
        self.assertEqual(wiring.parse_quote_validity_days(14, COMPANY), 14)
        self.assertEqual(
            wiring.parse_quote_validity_days({COMPANY: "7"}, COMPANY), 7)
        self.assertEqual(wiring.parse_quote_validity_days(None, COMPANY), 0)
        self.assertEqual(wiring.parse_quote_validity_days(-1, COMPANY), 0)
        self.assertEqual(wiring.parse_quote_validity_days(True, COMPANY), 0)


class OrderPreview(WiringCase):
    def test_order_credit_and_partial_allocation(self):
        result = self.run_wiring(
            wiring.preview_sales_order,
            body(availability=[{"sku": "SKU-1", "available": 3}]))
        self.assertEqual(result["order"]["total_cents"], 5000)
        self.assertEqual(result["order"]["lines"][0]["sku"], "SKU-1")
        self.assertTrue(result["credit"]["allowed"])
        self.assertEqual(result["allocations"],
                         [{"sku": "SKU-1", "ordered": 5, "reserved": 3,
                           "backordered": 2}])

    def test_channel_not_enabled_fails_closed(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_sales_order, body(),
                            channels=())
        self.assertEqual(caught.exception.details["reason"],
                         "channel_not_enabled")

    def test_suspended_and_credit_exceeded_refused(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(
                wiring.preview_sales_order,
                body(customer=customer(membership_status="suspended")))
        self.assertEqual(caught.exception.details["reason"],
                         "membership_suspended")
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(
                wiring.preview_sales_order,
                body(customer=customer(credit_limit_cents=100)))
        self.assertEqual(caught.exception.details["reason"],
                         "credit_limit_exceeded")

    def test_strict_ints_and_capability(self):
        with self.assertRaises(AccessError):
            self.run_wiring(
                wiring.preview_sales_order,
                body(lines=[{"sku": "SKU-1", "quantity": True,
                             "unit_price_cents": 1000}]))
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_sales_order, body(),
                            capabilities=("dispatch_orders",))
        self.assertEqual(caught.exception.status_code, 403)


class QuotePreview(WiringCase):
    def quote_body(self, **overrides):
        payload = body(
            on="2026-12-18",
            quote={"quote_id": "Q-1", "customer_id": "C-1",
                   "issued_on": "2026-12-18",
                   "lines": [{"sku": "SKU-1", "quantity": 2,
                              "unit_price_cents": 900}]},
            catalog_prices_cents={"SKU-1": 5000})
        payload.update(overrides)
        return payload

    def test_approved_quote_price_frozen_despite_catalog_change(self):
        result = self.run_wiring(wiring.preview_quote_order,
                                 self.quote_body())
        self.assertEqual(result["quote"]["status"], "approved")
        self.assertEqual(result["quote"]["expires_on"], "2027-01-01")
        self.assertEqual(result["order"]["total_cents"], 1800)

    def test_revise_supersedes_and_approves_new_version(self):
        result = self.run_wiring(
            wiring.preview_quote_order,
            self.quote_body(revise={
                "lines": [{"sku": "SKU-1", "quantity": 3,
                           "unit_price_cents": 800}]}))
        self.assertEqual(result["quote"]["version"], 2)
        self.assertEqual(result["quote"]["superseded_version"], 1)
        self.assertEqual(result["order"]["total_cents"], 2400)

    def test_expired_quote_refused(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(
                wiring.preview_quote_order,
                self.quote_body(on="2027-02-01"))
        self.assertEqual(caught.exception.details["reason"], "quote_expired")


class AmendmentPreview(WiringCase):
    def test_amendment_deposit_finance_difference(self):
        result = self.run_wiring(
            wiring.preview_amendment,
            body(deposit_cents=2000,
                 amended_lines=[{"sku": "SKU-1", "quantity": 6,
                                 "unit_price_cents": 1000}]))
        self.assertEqual(result["order"]["version"], 2)
        self.assertEqual(result["total_difference_cents"], 1000)
        self.assertEqual(result["advance_payment_difference_cents"], 1000)
        self.assertTrue(result["finance_action_required"])

    def test_substitution_needs_consent_even_at_zero_difference(self):
        sub = {"original_sku": "SKU-1", "substitute_sku": "SKU-2",
               "quantity": 1, "original_unit_price_cents": 1000,
               "substitute_unit_price_cents": 1000}
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(
                wiring.preview_amendment,
                body(amended_lines=body()["lines"], substitution=sub))
        self.assertEqual(caught.exception.details["reason"],
                         "substitution_consent_required")
        result = self.run_wiring(
            wiring.preview_amendment,
            body(amended_lines=body()["lines"],
                 substitution={**sub, "customer_consent": True,
                               "consent_reference": "MSG-9"}))
        self.assertEqual(
            result["substitution"]["price_difference_cents"], 0)

    def test_partial_cancel_after_partial_delivery(self):
        result = self.run_wiring(
            wiring.preview_amendment,
            body(amended_lines=body()["lines"],
                 cancel={"ordered": 5, "reserved": 2, "staged": 1,
                         "shipped": 1, "quantity": 3}))
        self.assertEqual(result["cancellation"]["shipped"], 1)
        self.assertEqual(result["cancellation"]["released_reserved"], 2)
        self.assertEqual(result["cancellation"]["return_to_shelf"], 0)
        self.assertEqual(result["cancellation"]["open_quantity"], 1)


class SellerImportPreview(WiringCase):
    def test_malformed_and_duplicate_write_nothing(self):
        malformed = self.run_wiring(
            wiring.preview_seller_import,
            {"company_id": COMPANY, "payload": {"orders": []}})
        self.assertFalse(malformed["writes_allowed"])
        duplicate = self.run_wiring(
            wiring.preview_seller_import,
            {"company_id": COMPANY,
             "payload": {"import_id": "IMP-1", "orders": []},
             "seen_import_ids": ["IMP-1"]})
        self.assertTrue(duplicate["duplicate"])
        self.assertFalse(duplicate["writes_allowed"])

    def test_invalid_orders_isolated_as_exceptions(self):
        result = self.run_wiring(
            wiring.preview_seller_import,
            {"company_id": COMPANY,
             "payload": {"import_id": "IMP-2", "orders": [
                 {"external_ref": "E-1", "customer_id": "C-1",
                  "channel": "phone",
                  "lines": [{"sku": "SKU-1", "quantity": 1,
                             "unit_price_cents": 100}]},
                 {"external_ref": "E-2", "customer_id": "C-1",
                  "channel": "fax", "lines": []},
             ]}})
        self.assertTrue(result["writes_allowed"])
        self.assertEqual(len(result["accepted"]), 1)
        self.assertEqual(result["exceptions"][0]["external_ref"], "E-2")


if __name__ == "__main__":
    unittest.main()
