"""Exercise Amazon order reconciliation on the synthetic ERPNext site."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import amazon_sync
from smartstock.amazon_sync import _apply_order
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A
from smartstock.orders import ORDER, REVIEW, cancel_order, confirm_order, list_orders
from smartstock.test_orders import code, put_stock
from smartstock.test_receiving import signed_in_as

PROFILE = {"seller_account": "Amazon Test", "marketplace": "DE", "marketplace_id": "A1PA6795UKMFR9"}


def amazon_order(order_id, status, updated_at="2026-12-09T10:10:00Z", *, address=True):
    return {
        "orderId": order_id, "createdTime": "2026-12-09T09:10:00Z", "lastUpdatedTime": updated_at,
        "salesChannel": {"marketplaceId": PROFILE["marketplace_id"]},
        "fulfillment": {"fulfilledBy": "MERCHANT", "fulfillmentStatus": status},
        "recipient": {"deliveryAddress": {"name": "Fixture Buyer", "addressLine1": "Markt 1", "city": "Berlin", "countryCode": "DE"}} if address else {},
        "orderItems": [{"orderItemId": "1", "quantityOrdered": 2, "product": {"sellerSku": "RAM-001"}}],
    }


class TestAmazonSync(IntegrationTestCase):
    def test_marked_rehearsal_never_enqueues_or_executes_amazon_intake(self):
        with (
            patch.dict(frappe.conf, {"smartstock_migration_target": True, "smartstock_amazon": {COMPANY_A: {"enabled": True}}}),
            patch.object(frappe, "enqueue") as enqueue,
            patch.object(amazon_sync, "_profile") as profile,
            patch.object(amazon_sync, "_credentials") as credentials,
            patch.object(frappe, "get_doc") as get_doc,
            patch.object(amazon_sync.amazon_orders, "fetch_page") as fetch,
        ):
            amazon_sync.scan()
            self.assertEqual(amazon_sync.sync(COMPANY_A), {"status": "disabled"})
        for dependency in (enqueue, profile, credentials, get_doc, fetch):
            dependency.assert_not_called()

    def test_an_ordinary_site_can_still_enqueue_only_enabled_profiles(self):
        with patch.dict(frappe.conf, {"smartstock_migration_target": False, "smartstock_amazon": {
            COMPANY_A: {"enabled": True}, "disabled": {"enabled": False},
        }}), patch.object(frappe, "enqueue") as enqueue:
            amazon_sync.scan()
        enqueue.assert_called_once_with(amazon_sync.sync, company_id=COMPANY_A,
                                        job_id=f"smartstock-amazon-{COMPANY_A}", deduplicate=True, timeout=160)

    def test_missing_shipping_data_goes_to_review_then_imports_once_when_complete(self):
        with signed_in_as(ADMINISTRATOR):
            order_id = "AMAZON-SYNC-1"
            _apply_order(COMPANY_A, PROFILE, amazon_order(order_id, "UNSHIPPED", address=False))
            self.assertFalse(frappe.db.exists(ORDER, {"external_order_id": order_id}))
            self.assertEqual(frappe.db.count(REVIEW, {"external_order_id": order_id, "status": "open"}), 1)
            incoming = amazon_order(order_id, "UNSHIPPED")
            _apply_order(COMPANY_A, PROFILE, incoming)
            _apply_order(COMPANY_A, PROFILE, incoming)
            self.assertEqual(frappe.db.count(ORDER, {"external_order_id": order_id}), 1)
            self.assertEqual(frappe.db.count(REVIEW, {"external_order_id": order_id, "status": "open"}), 0)

    def test_cancelled_reserved_orders_are_held_and_old_updates_do_not_clear_the_hold(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(4)
            order_id = "AMAZON-SYNC-2"
            _apply_order(COMPANY_A, PROFILE, amazon_order(order_id, "UNSHIPPED"))
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            payload = {"company_id": COMPANY_A, "order_id": order}
            self.assertEqual(confirm_order(payload)["status"], "confirmed")
            _apply_order(COMPANY_A, PROFILE, amazon_order(order_id, "CANCELLED", "2026-12-09T11:00:00Z"))
            _apply_order(COMPANY_A, PROFILE, amazon_order(order_id, "UNSHIPPED"))
            self.assertEqual(code(self, lambda: confirm_order(payload)), "marketplace_hold")
            self.assertEqual(cancel_order(payload)["status"], "cancelled")

    def test_cancellation_of_an_unreserved_order_is_applied_once(self):
        with signed_in_as(ADMINISTRATOR):
            order_id = "AMAZON-SYNC-3"
            _apply_order(COMPANY_A, PROFILE, amazon_order(order_id, "UNSHIPPED"))
            cancelled = amazon_order(order_id, "CANCELLED", "2026-12-09T11:00:00Z")
            _apply_order(COMPANY_A, PROFILE, cancelled)
            _apply_order(COMPANY_A, PROFILE, cancelled)
            self.assertEqual(frappe.db.get_value(ORDER, {"external_order_id": order_id}, "status"), "cancelled")
