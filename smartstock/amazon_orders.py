"""Transport and file-import mapping for Amazon Orders API v2026-01-01."""

import csv
import io
import json
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from smartstock import order_import_rules as rules

ENDPOINTS = {
    "eu": "https://sellingpartnerapi-eu.amazon.com",
    "na": "https://sellingpartnerapi-na.amazon.com",
    "fe": "https://sellingpartnerapi-fe.amazon.com",
}
TOKEN_URL = "https://api.amazon.com/auth/o2/token"
ORDER_PATH = "/orders/2026-01-01/orders"
ADDRESS = {
    "recipient-name": "name", "ship-address-1": "addressLine1", "ship-address-2": "addressLine2",
    "ship-address-3": "addressLine3", "ship-city": "city", "ship-state": "stateOrRegion",
    "ship-postal-code": "postalCode", "ship-country": "countryCode",
}


def enabled_profiles(config) -> dict:
    """Select only the seller profiles explicitly enabled with a JSON boolean."""
    if not isinstance(config, dict):
        return {}
    return {company: profile for company, profile in config.items()
            if isinstance(profile, dict) and profile.get("enabled") is True}


class AmazonError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        pass
    raise AmazonError("invalid_timestamp")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _json(opener, method, url, *, headers=None, data=None, params=None):
    if params:
        url += "?" + urlencode(params)
    request = Request(url, urlencode(data).encode("ascii") if data else None, headers or {}, method=method)
    try:
        with opener.open(request, timeout=20) as response:
            raw = response.read(8_000_001)
            result = json.loads(raw) if len(raw) <= 8_000_000 else None
        if isinstance(result, dict):
            return result
    except HTTPError as error:
        raise AmazonError(f"amazon_http_{error.code}") from None
    except (json.JSONDecodeError, UnicodeError):
        raise AmazonError("invalid_response") from None
    except (URLError, OSError):
        raise AmazonError("amazon_connection") from None
    raise AmazonError("invalid_response")


def fetch_page(settings, credentials, start, end, cursor=None, *, opener=None):
    opener = opener or build_opener(NoRedirect())
    endpoint = ENDPOINTS.get(settings.get("region"))
    if not endpoint:
        raise AmazonError("invalid_region")
    token = _json(opener, "POST", TOKEN_URL, data={**credentials, "grant_type": "refresh_token"}).get("access_token")
    if not isinstance(token, str) or not token:
        raise AmazonError("invalid_token_response")
    params = {
        "marketplaceIds": settings["marketplace_id"], "fulfilledBy": "MERCHANT", "includedData": "RECIPIENT,FULFILLMENT",
        "lastUpdatedAfter": start.isoformat(timespec="seconds"), "lastUpdatedBefore": end.isoformat(timespec="seconds"),
        "maxResultsPerPage": 25,
    }
    if cursor:
        params["paginationToken"] = cursor
    actual = _json(opener, "GET", endpoint + ORDER_PATH, params=params, headers={"x-amz-access-token": token})
    orders = actual.get("orders")
    pagination = actual.get("pagination") or {}
    if not isinstance(orders, list) or not all(isinstance(row, dict) for row in orders) or not isinstance(pagination, dict):
        raise AmazonError("invalid_response")
    next_token = pagination.get("nextToken") or None
    if next_token and (not isinstance(next_token, str) or len(next_token) > 12000 or next_token == cursor):
        raise AmazonError("invalid_pagination")
    return orders, next_token


def seller_file(order):
    """Package a complete merchant order for the same validation as the seller file."""
    order_id = order.get("orderId")
    if not isinstance(order_id, str) or not rules.ORDER_ID.fullmatch(order_id):
        raise AmazonError("invalid_order_id")
    purchased = parse_time(order.get("createdTime")).isoformat(timespec="seconds")
    address = (order.get("recipient") or {}).get("deliveryAddress") or {}
    if not all(isinstance(address.get(field), str) and address[field].strip() for field in ("name", "addressLine1", "city", "countryCode")):
        raise AmazonError("missing_recipient")
    items = order.get("orderItems")
    if not isinstance(items, list) or not items or len(items) > rules.MAX_ROWS:
        raise AmazonError("invalid_order_items")
    target = io.StringIO(newline="")
    writer = csv.writer(target, delimiter="\t", lineterminator="\n")
    writer.writerow([*rules.REQUIRED, *ADDRESS])
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("product"), dict):
            raise AmazonError("invalid_order_items")
        item_id = item.get("orderItemId")
        sku, qty = item["product"].get("sellerSku"), item.get("quantityOrdered")
        if not isinstance(item_id, str) or not rules.ITEM_ID.fullmatch(item_id) or item_id in seen:
            raise AmazonError("invalid_order_items")
        if not isinstance(sku, str) or not sku.strip() or len(sku.strip()) > 64 or type(qty) is not int or not 1 <= qty <= 999999:
            raise AmazonError("invalid_order_items")
        seen.add(item_id)
        writer.writerow([order_id, item_id, purchased, sku, qty, *(address.get(key) for key in ADDRESS.values())])
    return target.getvalue()
