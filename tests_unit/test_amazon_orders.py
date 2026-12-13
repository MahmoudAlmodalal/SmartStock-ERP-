import io
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from smartstock import amazon_orders, order_import_rules


def sample_order(**overrides):
    return {
        "orderId": "123-4567890-1234567", "createdTime": "2026-12-09T09:10:00.123Z", "lastUpdatedTime": "2026-12-09T10:10:00Z",
        "salesChannel": {"marketplaceId": "A1PA6795UKMFR9"},
        "fulfillment": {"fulfilledBy": "MERCHANT", "fulfillmentStatus": "UNSHIPPED"},
        "recipient": {"deliveryAddress": {"name": "Fixture Buyer", "addressLine1": "Markt 1", "city": "Berlin", "postalCode": "10115", "countryCode": "DE"}},
        "orderItems": [{"orderItemId": "1", "quantityOrdered": 2, "product": {"sellerSku": "RAM-001"}}],
        **overrides,
    }


class AmazonOrdersTests(unittest.TestCase):
    def test_only_an_explicitly_enabled_seller_profile_is_selected(self):
        enabled = {"enabled": True}
        self.assertEqual(amazon_orders.enabled_profiles({
            "enabled": enabled, "false": {"enabled": False}, "string": {"enabled": "true"},
            "numeric": {"enabled": 1}, "missing": {}, "malformed": None,
        }), {"enabled": enabled})
        self.assertEqual(amazon_orders.enabled_profiles(None), {})

    def test_maps_orders_including_recipient_to_the_standard_importer(self):
        order = sample_order()
        parsed = order_import_rules.parse(amazon_orders.seller_file(order))
        self.assertEqual(parsed.malformed, [])
        row = parsed.orders[order["orderId"]][0]
        self.assertEqual((row.quantity, row.sku, row.recipient.country, row.purchased_at), (2, "RAM-001", "DE", "2026-12-09T09:10:00+00:00"))

    def test_missing_address_and_duplicate_item_ids_do_not_create_a_partial_file(self):
        with self.assertRaisesRegex(amazon_orders.AmazonError, "missing_recipient"):
            amazon_orders.seller_file(sample_order(recipient={}))
        item = sample_order()["orderItems"][0]
        with self.assertRaisesRegex(amazon_orders.AmazonError, "invalid_order_items"):
            amazon_orders.seller_file(sample_order(orderItems=[item, item]))

    def test_search_uses_the_authorized_region_and_passes_the_page_token(self):
        class Opener:
            def __init__(self):
                self.requests = []

            def open(self, request, timeout):
                self.requests.append(request)
                response = {"access_token": "synthetic"} if request.get_method() == "POST" else {"orders": [sample_order()], "pagination": {"nextToken": "page2"}}
                return io.BytesIO(json.dumps(response).encode())

        opener = Opener()
        start = amazon_orders.parse_time("2026-12-09T06:00:00Z")
        end = amazon_orders.parse_time("2026-12-09T12:00:00Z")
        result, token = amazon_orders.fetch_page({"region": "eu", "marketplace_id": "A1PA6795UKMFR9"}, {"refresh_token": "fixture"}, start, end, "page1", opener=opener)
        self.assertEqual((len(result), token), (1, "page2"))
        auth, search = opener.requests
        self.assertEqual((urlsplit(auth.full_url).hostname, urlsplit(search.full_url).hostname), ("api.amazon.com", "sellingpartnerapi-eu.amazon.com"))
        params = parse_qs(urlsplit(search.full_url).query)
        self.assertEqual((params["paginationToken"], params["fulfilledBy"], params["includedData"]), (["page1"], ["MERCHANT"], ["RECIPIENT,FULFILLMENT"]))
        self.assertNotIn("refresh_token", search.full_url)
