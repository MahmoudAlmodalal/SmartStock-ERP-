"""Company-scoped customers, selling prices, and quotes convertible to warehouse orders."""

import hashlib
import json
import re
import uuid
from datetime import date
from decimal import Decimal

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.catalog import _rate
from smartstock.members import _record_audit
from smartstock.orders import ORDER, PRODUCT, _as_erpnext, _invalid, _manager

CUSTOMER = "SmartStock Sales Customer"
PRICE_LIST = "SmartStock Sales Price List"
QUOTE = "SmartStock Sales Quote"


def _access(payload, required, optional=()):
    unknown = sorted(set(payload) - {"company_id", *required, *optional})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    return access


def _text(payload, field, maximum):
    raw = payload.get(field)
    if not isinstance(raw, str) or not 1 <= len(raw.strip()) <= maximum:
        raise _invalid(field, f"Enter 1 to {maximum} characters.")
    return raw.strip()


def _scoped(doctype, company, value, field, *, for_update=False):
    ident = public_uuid(value, field)
    if not frappe.db.exists(doctype, {"name": ident, "company": company}):
        raise AccessError("quote_not_found", 404, "This sales record was not found in this company.")
    return frappe.get_doc(doctype, ident, for_update=True) if for_update else frappe.get_doc(doctype, ident)


def _create(doctype, access, **fields):
    return frappe.get_doc({"doctype": doctype, "company": access.company_id, **fields}).insert(ignore_permissions=True)


def _audit(access, doc, action, after):
    _record_audit(access.company_id, doc.name, doc.name, access.actor, action, {}, after)


def create_customer(payload):
    access = _access(payload, ("display_name", "shipping_address", "destination_country"), ("buyer_type",))
    name = _text(payload, "display_name", 140)
    address = _text(payload, "shipping_address", 600)
    country = _text(payload, "destination_country", 2).upper()
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise _invalid("destination_country", "Use a two-letter country code.")
    buyer_type = payload.get("buyer_type", "b2b")
    if buyer_type not in ("b2b", "b2c"):
        raise _invalid("buyer_type", "Choose a business or consumer customer.")
    if frappe.db.exists(CUSTOMER, {"company": access.company_id, "display_name": name, "shipping_address": address, "destination_country": country}):
        raise _invalid("display_name", "This company already has a customer with this name and address.")
    doc = insert_customer(access, name, address, country, buyer_type)
    return {"customer_id": doc.name, "display_name": name, "destination_country": country}


def insert_customer(access, name, address, country, buyer_type, phone=None):
    with _as_erpnext():
        native = frappe.get_doc({
            "doctype": "Customer", "customer_name": name, "customer_type": "Company" if buyer_type == "b2b" else "Individual",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}),
        }).insert(ignore_permissions=True, set_name=str(uuid.uuid4()))
    doc = _create(CUSTOMER, access, phone=phone, display_name=name, shipping_address=address, destination_country=country, erp_customer=native.name)
    _audit(access, doc, "sales_customer_created", {"customer": doc.name})
    return doc


def _products(company):
    return {row.name: row for row in frappe.get_all(PRODUCT, {"company": company, "active": 1}, ["name", "sku", "sales_rate"])}


def _price_list_view(row, matches):
    prices = frappe.parse_json(row.prices_json)
    relevant = {ident: matches[ident] for ident in prices if ident in matches}
    return {"price_list_id": row.name, "title": row.title, "revision": str(row.modified), "prices": prices,
            "product_skus": {ident: product.sku for ident, product in relevant.items()},
            "archived_product_ids": [ident for ident, product in relevant.items() if not product.active]}


def _price_list_products(company, rows):
    ids = sorted({ident for row in rows for ident in frappe.parse_json(row.prices_json)})
    return {row.name: row for row in frappe.get_all(
        PRODUCT, filters={"company": company, "name": ["in", ids]}, fields=["name", "sku", "active"],
    )} if ids else {}


def get_price_list(company_id, price_list_id):
    access = _manager(public_uuid(company_id, "company_id"))
    row = _scoped(PRICE_LIST, access.company_id, price_list_id, "price_list_id")
    return _price_list_view(row, _price_list_products(access.company_id, [row]))


def save_price_list(payload):
    access = _access(payload, ("title", "prices"), ("price_list_id", "expected_revision"))
    doc = _scoped(PRICE_LIST, access.company_id, payload["price_list_id"], "price_list_id", for_update=True) if payload.get("price_list_id") else None
    if doc and payload.get("expected_revision") != str(doc.modified):
        raise AccessError("idempotency_conflict", 409, "Price list changed. Review the current prices before saving.")
    if not doc and "expected_revision" in payload:
        raise _invalid("expected_revision", "Only an existing price list has a revision.")
    title = _text(payload, "title", 100)
    products = _products(access.company_id)
    raw = payload.get("prices")
    if not isinstance(raw, dict) or not 1 <= len(raw) <= 200:
        raise _invalid("prices", "Send between 1 and 200 product prices.")
    prices = {}
    for key, price in raw.items():
        ident = public_uuid(key, "prices")
        if ident not in products or ident in prices:
            raise _invalid("prices", "Each price must belong to a distinct active company product.")
        prices[ident] = f"{_rate(price, 'prices'):.2f}"
    duplicate = frappe.db.get_value(PRICE_LIST, {"company": access.company_id, "title": title}, "name")
    if duplicate and (not doc or duplicate != doc.name):
        raise _invalid("title", "A price list already has this name.")
    if doc:
        doc.update({"title": title, "prices_json": frappe.as_json(prices)})
        doc.save(ignore_permissions=True)
    else:
        doc = _create(PRICE_LIST, access, title=title, prices_json=frappe.as_json(prices))
    _audit(access, doc, "sales_price_list_saved", {"price_list": doc.name, "product_count": len(prices)})
    return {"price_list_id": doc.name, "title": title, "revision": str(doc.modified), "prices": prices,
            "product_skus": {ident: products[ident].sku for ident in prices}, "archived_product_ids": []}


def _quote_view(quote, codes=None):
    if codes is None and quote.order:
        codes = {quote.order: frappe.db.get_value(ORDER, {"company": quote.company, "name": quote.order}, "portal_reference")}
    lines = frappe.parse_json(quote.lines_json)
    return {
        "locked_rate": format(Decimal(str(quote.locked_rate)).normalize(), "f") if quote.locked_rate else None, "base_currency": quote.base_currency,
        "quote_id": quote.name, "customer_id": quote.sales_customer, "price_list_id": quote.price_list or None,
        "valid_until": str(quote.valid_until), "currency": quote.currency, "order_id": quote.order or None, "display_code": (codes or {}).get(quote.order),
        "lines": lines, "total": f"{sum(Decimal(row['unit_price']) * row['quantity'] for row in lines):.2f}",
    }


def list_sales(company_id, search=None):
    access = _manager(public_uuid(company_id, "company_id"))
    customers = frappe.get_all(CUSTOMER, {"company": access.company_id}, ["name", "display_name", "destination_country", "phone"], order_by="display_name asc, name asc")
    lists = frappe.get_all(PRICE_LIST, {"company": access.company_id}, ["name", "title", "prices_json", "modified"], order_by="title asc, name asc")
    priced_products = _price_list_products(access.company_id, lists)
    price_lists = [_price_list_view(row, priced_products) for row in lists]
    matches = {}
    if search:
        term = str(search).strip()[:140]
        matches = {"name": ["like", "%" + term + "%"], "order": ["like", "%" + term + "%"]}
        ids = [row.name for row in customers if term.casefold() in row.display_name.casefold()]
        if ids:
            matches["sales_customer"] = ["in", ids]
    quotes = frappe.get_all(QUOTE, {"company": access.company_id}, ["name", "sales_customer", "price_list", "valid_until", "currency", "order", "lines_json", "base_currency", "locked_rate"], order_by="creation desc, name asc", or_filters=matches or None, limit=100)
    linked = [row.order for row in quotes if row.order]
    codes = dict(frappe.get_all(ORDER, {"company": access.company_id, "name": ["in", linked]},
                                ["name", "portal_reference"], as_list=True)) if linked else {}
    return {
        "business_date": frappe.utils.getdate().isoformat(),
        "customers": [{"customer_id": row.name, "display_name": row.display_name, "destination_country": row.destination_country, "phone": row.phone} for row in customers],
        "price_lists": price_lists,
        "pricing": {p.name: {"cost": p.approved_rate or None, "price": p.sales_rate or None}
                    for p in frappe.get_all(PRODUCT, {"company": access.company_id},
                                            ["name", "approved_rate", "sales_rate"])} if access.can_view_profit else {},
        "quotes": [_quote_view(row, codes) for row in quotes],
    }


def get_quote(company_id, quote_id, *, include_company=False):
    access = _manager(public_uuid(company_id, "company_id"))
    quote = _quote_view(_scoped(QUOTE, access.company_id, quote_id, "quote_id"))
    return {**quote, "company_id": access.company_id} if include_company else quote


def create_quote(payload):
    access = _access(payload, ("customer_id", "valid_until", "lines"), ("price_list_id", "operation_ref", "currency"))
    return _create_quote(access, payload)


def _create_quote(access, payload):
    customer_id = public_uuid(payload.get("customer_id"), "customer_id")
    price_list_id = public_uuid(payload["price_list_id"], "price_list_id") if payload.get("price_list_id") else None
    ref = public_uuid(payload["operation_ref"], "operation_ref") if "operation_ref" in payload else None
    raw = _text(payload, "valid_until", 10)
    try:
        expires = date.fromisoformat(raw)
    except ValueError:
        raise _invalid("valid_until", "Use a date in YYYY-MM-DD format.") from None
    if expires.isoformat() != raw:
        raise _invalid("valid_until", "Use a date in YYYY-MM-DD format.")
    source = payload.get("lines")
    if not isinstance(source, list) or not 1 <= len(source) <= 20:
        raise _invalid("lines", "Send between 1 and 20 distinct products.")
    requested, seen = [], set()
    for row in source:
        if not isinstance(row, dict) or set(row) != {"product_id", "quantity"}:
            raise _invalid("lines", "Each line needs a product and quantity.")
        product_id = public_uuid(row["product_id"], "product_id")
        quantity = row["quantity"]
        if product_id in seen or type(quantity) is not int or not 1 <= quantity <= 999999:
            raise _invalid("lines", "Use distinct active company products and positive whole quantities.")
        seen.add(product_id)
        requested.append((product_id, quantity))

    from smartstock import commerce
    config = commerce.settings(access)
    currency = payload.get("currency", config["sales_currency"])
    acknowledgement = {"company_id": access.company_id, "operation_ref": ref} if ref else {}
    digest = None
    if ref:
        canonical = json.dumps([customer_id, price_list_id, raw, requested, *([currency] if "currency" in payload else [])], separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        # The company lock in _access serializes these writes. Read the committed row
        # with a locking read so a previous snapshot cannot miss a concurrent save.
        previous = frappe.db.get_value(QUOTE, {"company": access.company_id, "operation_ref": ref},
            ["name", "sales_customer", "price_list", "valid_until", "currency", "order", "lines_json", "base_currency", "locked_rate", "company", "request_hash"],
            as_dict=True, for_update=True)
        if previous:
            if previous.request_hash != digest:
                raise AccessError("idempotency_conflict", 409, "This reference was already used for another quote submission.")
            return {**_quote_view(previous), **acknowledgement}

    if expires < frappe.utils.getdate():
        raise _invalid("valid_until", "Use today or a future date in YYYY-MM-DD format.")
    customer = _scoped(CUSTOMER, access.company_id, customer_id, "customer_id")
    if not customer.shipping_address:
        raise _invalid("customer_id", "A quote requires a shipping address.")
    fx = commerce.rate(config, currency)
    price_list = _scoped(PRICE_LIST, access.company_id, price_list_id, "price_list_id") if price_list_id else None
    prices = frappe.parse_json(price_list.prices_json) if price_list else {}
    products = _products(access.company_id)
    lines = []
    for product_id, quantity in requested:
        product = products.get(product_id)
        if not product:
            # Echo only the submitted ID; never resolve another company's SKU.
            raise AccessError("validation_error", 400, "A selected product is not available.",
                              {"lines": "Use active company products.", "product_id": product_id})
        rate = prices.get(product_id, product.sales_rate)
        if not rate:
            raise AccessError("invoice_rate_missing", 409, "Set a net selling price for every quoted product.", {"sku": product.sku})
        lines.append({"product_id": product_id, "sku": product.sku, "quantity": quantity, "unit_price": f"{commerce.money(Decimal(str(_rate(rate, 'unit_price'))) / fx):.2f}"})
    quote = _create(QUOTE, access, sales_customer=customer.name, price_list=price_list_id,
                    valid_until=expires, currency=currency, locked_rate=fx, base_currency=config["base_currency"],
                    lines_json=frappe.as_json(lines), operation_ref=ref, request_hash=digest,
                    shipping_address=f"{customer.display_name}\n{customer.shipping_address}\n{customer.destination_country}")
    _audit(access, quote, "sales_quote_created", {"quote": quote.name})
    return {**_quote_view(quote), **acknowledgement}

def convert_quote(payload):
    access = _access(payload, ("quote_id",))
    return _convert_quote(access, payload)


def _convert_quote(access, payload):
    quote_id = public_uuid(payload.get("quote_id"), "quote_id")
    # Decide whether to create or reuse an order from the current row under the company lock.
    quote = frappe.db.get_value(QUOTE, {"company": access.company_id, "name": quote_id},
        ["name", "sales_customer", "price_list", "valid_until", "currency", "order", "lines_json", "shipping_address", "company", "base_currency", "locked_rate"],
        as_dict=True, for_update=True)
    if not quote:
        raise AccessError("quote_not_found", 404, "This sales record was not found in this company.")
    if quote.order:
        return _quote_view(quote)
    if frappe.utils.getdate(quote.valid_until) < frappe.utils.getdate():
        raise AccessError("quote_expired", 409, "Make a new quote because this quote has expired.")
    currency = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    if (quote.base_currency or quote.currency) != currency:
        raise AccessError("order_state", 409, "The company currency changed. Create a new quote.")
    customer = _scoped(CUSTOMER, access.company_id, quote.sales_customer, "customer_id")
    products = _products(access.company_id)
    lines = frappe.parse_json(quote.lines_json)
    if any(line["product_id"] not in products for line in lines):
        raise AccessError("product_not_found", 409, "One or more quoted products are no longer active.")
    order = _create(ORDER, access, channel="direct", seller_account="SmartStock", marketplace="DIRECT",
                    external_order_id=quote.name, dedupe_key=f"quote:{quote.name}", purchased_at=frappe.utils.nowdate(),
                    status="imported", source_ref=quote.name, imported_by=access.actor, sales_customer=customer.name, agreed_currency=quote.currency, locked_rate=quote.locked_rate, base_currency=quote.base_currency,
                    recipient_name=customer.display_name, shipping_address=quote.shipping_address,
                    lines=[{"product": line["product_id"], "seller_sku": line["sku"], "quantity": line["quantity"],
                            "agreed_rate": line["unit_price"]} for line in lines])
    frappe.db.set_value(QUOTE, quote.name, "order", order.name)
    quote.order = order.name
    _audit(access, quote, "sales_quote_converted", {"order": order.name})
    return _quote_view(quote)


def print_quote(company_id, quote_id, format="html", locale="de"):
    access = _manager(public_uuid(company_id, "company_id"))
    quote = _scoped(QUOTE, access.company_id, quote_id, "quote_id")
    view = _quote_view(quote)
    from smartstock.picking import _document
    from smartstock.printouts import quote_page

    rendered = _document(quote.name, "quote", quote_page(view, access.erpnext_company, quote.shipping_address, locale), format)
    return {**rendered, "company_id": access.company_id, "quote_id": quote.name, "locale": locale} if format == "pdf" else rendered
