import os
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import carrier_labels
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, VIEWER
from smartstock.picking import confirm_pick, dispatch_order, print_delivery_note
from smartstock.test_orders import code
from smartstock.test_picking import reserved_orders
from smartstock.test_receiving import signed_in_as

ACCOUNT = "a" * 32
PRICE = "b" * 32
TRANSACTION = "c" * 32
ADDRESS = {"name": "Test address", "street1": "Teststr. 1", "zip": "10115", "city": "Berlin", "country": "DE"}
LABEL_URL = "https://shippo-delivery.s3.amazonaws.com/example.pdf?Expires=9999999999"


class TestCarrierLabels(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        config = patch.dict(frappe.conf, {"smartstock_shippo": {COMPANY_A: {
            "enabled": True, "token_env": "SMARTSTOCK_TEST_SHIPPO_TOKEN", "sender": ADDRESS,
            "accounts": {"DHL": {"account_id": ACCOUNT, "service": "dhlde_paket"}},
        }}})
        config.start()
        self.addCleanup(config.stop)
        environ = patch.dict(os.environ, {"SMARTSTOCK_TEST_SHIPPO_TOKEN": "shippo_test_synthetic"})
        environ.start()
        self.addCleanup(environ.stop)
        commit = patch.object(frappe.db, "commit")
        commit.start()
        self.addCleanup(commit.stop)
        (order,) = reserved_orders("LABEL-1\ti1\t2026-12-01\tRAM-001\t1")
        self.base = {"company_id": COMPANY_A, "order_id": order}
        confirm_pick(self.base)
        self.delivery = dispatch_order(self.base)["delivery_note"]
        self.pending = {}
        self.buy_requests = 0

    def provider(self, token, path, data=None):
        self.assertTrue(token.startswith("shippo_test_"))
        if path == "shipments/":
            self.assertEqual((data["carrier_accounts"], data["parcels"][0]["mass_unit"]), ([ACCOUNT], "kg"))
            return {"rates": [
                {"carrier_account": "d" * 32, "object_id": "e" * 32, "amount": "1.00", "currency": "EUR",
                 "servicelevel": {"name": "Wrong account", "token": "dhlde_paket"}},
                {"carrier_account": ACCOUNT, "object_id": PRICE, "amount": "5.19", "currency": "EUR",
                 "servicelevel": {"name": "DHL Paket", "token": "dhlde_paket"}},
            ]}
        if path == "transactions/":
            self.buy_requests += 1
            self.assertEqual(data["rate"], PRICE)
            self.pending = {"metadata": data["metadata"], "test": True, "status": "SUCCESS", "object_id": TRANSACTION,
                            "tracking_number": "TRACK-001", "label_url": LABEL_URL}
            raise carrier_labels.CarrierError("Provider reply was lost")
        if path == f"transactions/{TRANSACTION}/":
            return self.pending
        self.fail(f"Unexpected provider request: {path}")

    def test_quote_preserves_exact_localized_client_measurements_without_purchase(self):
        parcel = {"length": "30.010", "width": "20", "height": "10.125", "weight": "1.5"}
        request = {**self.base, "carrier": "DHL", "recipient": ADDRESS, "parcel": parcel}
        with patch.object(carrier_labels, "_request", side_effect=self.provider) as provider:
            invalid = {**request, "parcel": {**parcel, "weight": "1.5001"}}
            self.assertEqual(code(self, lambda: carrier_labels.quote(invalid)), "validation_error")
            provider.assert_not_called()
            quote = carrier_labels.quote(request)
            self.assertEqual((quote["delivery_note"], quote["status"]), (self.delivery, "quoted"))
            provider.assert_called_once()
            _, path, payload = provider.call_args.args
            self.assertEqual(path, "shipments/")
            self.assertEqual(payload["parcels"], [{**parcel, "distance_unit": "cm", "mass_unit": "kg"}])
            self.assertIsNone(quote["transaction_id"])
            self.assertEqual(self.buy_requests, 0)

    def test_expired_quote_is_identified_without_contacting_the_carrier_to_buy(self):
        request = {**self.base, "carrier": "DHL", "recipient": ADDRESS,
                   "parcel": {"length": 20, "width": 15, "height": 10, "weight": "1.25"}}
        with patch.object(carrier_labels, "_request", side_effect=self.provider) as provider:
            quote = carrier_labels.quote(request)
            self.assertFalse(quote["quote_expired"])
            name = frappe.db.get_value(carrier_labels.LABEL, {"company": COMPANY_A, "delivery_note": self.delivery}, "name")
            frappe.db.set_value(carrier_labels.LABEL, name, "quoted_at",
                                frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=-16))
            saved = carrier_labels.info(**self.base)["label"]
            self.assertTrue(saved["quote_expired"])
            self.assertEqual(saved["rate_id"], quote["rate_id"])
            self.assertEqual(code(self, lambda: carrier_labels.purchase({**self.base, "rate_id": quote["rate_id"]})),
                             "carrier_quote_expired")
            provider.assert_called_once()
            self.assertEqual(self.buy_requests, 0)
            self.assertIsNone(carrier_labels.info(**self.base)["label"]["transaction_id"])

    def test_lost_purchase_reply_is_reconciled_without_buying_twice(self):
        with patch.object(carrier_labels, "_request", side_effect=self.provider):
            fresh = carrier_labels.info(**self.base)
            self.assertTrue(fresh["test_mode"])
            self.assertEqual(fresh["carriers"], ["DHL"])
            quote = carrier_labels.quote({**self.base, "carrier": "DHL", "recipient": ADDRESS,
                                          "parcel": {"length": 20, "width": 15, "height": 10, "weight": "1.25"}})
            self.assertEqual((quote["delivery_note"], quote["amount"]), (self.delivery, "5.19"))
            first = carrier_labels.purchase({**self.base, "rate_id": quote["rate_id"]})
            self.assertEqual(first["status"], "needs_review")
            self.assertEqual(carrier_labels.purchase({**self.base, "rate_id": quote["rate_id"]}), first)
            self.assertEqual(self.buy_requests, 1)
            input_ = {**self.base, "transaction_id": TRANSACTION}
            self.pending["metadata"] = "other shipment"
            self.assertEqual(code(self, lambda: carrier_labels.reconcile(input_)), "carrier_review")
            self.pending["metadata"] = first["reference"]
            verified = carrier_labels.reconcile(input_)
            self.assertEqual((verified["label_url"], verified["tracking_number"], verified["status"]), (LABEL_URL, "TRACK-001", "ready"))
            self.assertEqual(carrier_labels.info(**self.base)["label"]["tracking_number"], "TRACK-001")
            self.assertIn("Test-Sendungsnummer DHL · TRACK-001", print_delivery_note(**self.base)["html"])
        with signed_in_as(VIEWER):
            self.assertEqual(code(self, lambda: carrier_labels.info(**self.base)), "permission_denied")
