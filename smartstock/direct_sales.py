"""Direct orders enter the same reservation transaction as seller orders."""

import hashlib
import json
import re
from decimal import Decimal

import frappe

from smartstock import commerce, orders, quotes
from smartstock.access import AccessError, public_uuid
from smartstock.orders import _invalid, _manager
from smartstock.stock_reads import list_products


def customers(company_id, search=""):
    access = _manager(public_uuid(company_id, "company_id"))
    term = search.strip()
    conditions = {"display_name": ["like", f"%{term}%"]}
    digits = re.sub(r"\D", "", term)
    if digits:
        conditions["phone"] = ["like", f"%{digits}%"]
    return {
        "customers": frappe.get_all(
            quotes.CUSTOMER,
            filters={"company": access.company_id},
            or_filters=conditions,
            fields=["name as customer_id", "display_name", "phone"],
            order_by="modified desc",
            limit_page_length=12,
        )
    }


def products(company_id, currency, search=""):
    access = _manager(public_uuid(company_id, "company_id"))
    config = commerce.settings(access)
    fx = commerce.rate(config, currency)
    rows = list_products(company_id, search, active=1, page_size=12)["products"]
    shelves = orders._shelves(company_id)
    guarded = orders.rehearsal_movement_guard_enabled(company_id, orders.RESERVATION_GUARD_PROFILE)
    for row in rows:
        ident = row["product_id"]
        item, price = frappe.db.get_value(orders.PRODUCT, ident, ["item", "sales_rate"])
        eligible = shelves
        if guarded:
            from smartstock.blind_count_allocation import available_reservation_shelves

            eligible = available_reservation_shelves(company_id, ident, shelves)
        available, _ = orders._allocate(item, 10**15, eligible, {}, lock=False)
        row["shelves"] = [
            {"warehouse": warehouse, "code": eligible[warehouse]["code"], "available": qty}
            for warehouse, qty in available
        ]
        row["unit_price"] = str(commerce.money(Decimal(str(price)) / fx)) if price else None
    return {"products": rows, "rate": str(fx)}


def _customer(access, payload, config):
    if payload.get("customer_id"):
        if "customer" in payload:
            raise _invalid("customer", "Select or create one customer.")
        return quotes._scoped(quotes.CUSTOMER, access.company_id, payload["customer_id"], "customer_id")
    data = payload.get("customer")
    if not isinstance(data, dict) or set(data) - {"display_name", "phone", "shipping_address"}:
        raise _invalid("customer", "Enter a customer name and phone.")
    # Preserve explicit international dialing information for customer messages.
    raw = quotes._text(data, "phone", 32).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
    phone = re.sub(r"^00", "+", re.sub(r"[\s().-]", "", raw))
    if not re.fullmatch(r"(?:\+[1-9][0-9]{6,14}|[0-9]{7,15})", phone):
        raise _invalid("phone", "Use 7–15 phone digits.")
    digits = phone.removeprefix("+")
    variants = [digits, "+" + digits, "00" + digits]
    if frappe.db.get_value(
        quotes.CUSTOMER, {"company": access.company_id, "phone": ["in", variants]}, "name", for_update=True
    ):
        raise _invalid("phone", "Select the existing customer with this phone.")
    return quotes.insert_customer(
        access,
        quotes._text(data, "display_name", 140),
        quotes._text(data, "shipping_address", 600) if data.get("shipping_address") else "",
        config["country"] or "PS",
        "b2c",
        phone,
    )


def _lines(access, raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
        raise _invalid("lines", "Enter 1–100 items.")
    result = {}
    limit = int(frappe.db.get_value("SmartStock Company", access.company_id, "max_line_quantity") or 999999)
    for line in raw:
        if not isinstance(line, dict) or set(line) - {
            "product_id",
            "quantity",
            "unit_price",
            "discount_percent",
        }:
            raise _invalid("lines", "Invalid order item.")
        product = public_uuid(line.get("product_id"), "product_id")
        sku = frappe.db.get_value(
            orders.PRODUCT,
            {"name": product, "company": access.company_id, "active": 1},
            "sku",
            for_update=True,
        )
        qty = line.get("quantity")
        if not sku or type(qty) is not int or not 1 <= qty <= 999999:
            raise _invalid("lines", "Choose an active product and a positive whole quantity.")
        price = commerce.amount(line.get("unit_price"))
        discount = commerce.amount(line.get("discount_percent", 0), "discount_percent", Decimal(0))
        agreed = commerce.money(price * (100 - discount) / 100)
        if discount >= 100 or agreed <= 0:
            raise _invalid("discount_percent", "Discount must leave a positive unit price.")
        row = result.setdefault(
            product,
            dict(
                product=product,
                seller_sku=sku,
                quantity=0,
                unit_price=price,
                discount_percent=discount,
                agreed_rate=agreed,
            ),
        )
        row["quantity"] += qty
        if row["unit_price"] != price or row["discount_percent"] != discount or row["quantity"] > limit:
            raise _invalid("lines", "Use one price and discount per product and a valid total quantity.")
    return list(result.values())


def create(payload):
    access = quotes._access(
        payload,
        ("operation_reference", "currency", "source", "lines"),
        ("customer_id", "customer", "notes", "expected_rate"),
    )
    ref = public_uuid(payload.get("operation_reference"), "operation_reference")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    prior = frappe.db.get_value(
        orders.ORDER,
        {"company": access.company_id, "dedupe_key": f"direct:{ref}"},
        ["name", "portal_reference", "request_hash", "status", "sales_order", "shortage"],
        as_dict=True,
        for_update=True,
    )
    if prior:
        if prior.request_hash != digest:
            raise AccessError("idempotency_conflict", 409, "This order reference was already used.")
        return dict(
            order_id=prior.name, display_code=prior.portal_reference,
            status=prior.status,
            sales_order=prior.sales_order,
            shortages=frappe.parse_json(prior.shortage or "[]"),
        )
    source = payload.get("source")
    if source not in ("whatsapp", "store", "instagram", "website"):
        raise _invalid("source", "Choose an order source.")
    notes = payload.get("notes", "")
    if not isinstance(notes, str) or len(notes) > 2000:
        raise _invalid("notes", "Enter up to 2000 characters.")
    config = commerce.settings(access)
    currency = payload.get("currency")
    fx = commerce.rate(config, currency)
    if config["country"] == "PS" or config["tax_template"]:
        commerce.template(access, config["tax_template"])
    if "expected_rate" in payload and str(fx) != payload["expected_rate"]:
        raise AccessError("exchange_rate_changed", 409, "Refresh prices after the exchange rate change.")
    lines = _lines(access, payload.get("lines"))
    customer = _customer(access, payload, config)
    order = quotes._create(
        orders.ORDER,
        access,
        channel="direct",
        seller_account="SmartStock",
        marketplace="DIRECT",
        external_order_id=f"SO-{ref}",
        source_ref=ref,
        dedupe_key=f"direct:{ref}",
        request_hash=digest,
        purchased_at=frappe.utils.nowdate(),
        imported_by=access.actor,
        status="imported",
        sales_customer=customer.name,
        recipient_name=customer.display_name,
        customer_phone=customer.phone,
        shipping_address=customer.shipping_address,
        order_source=source,
        order_notes=notes.strip(),
        agreed_currency=currency,
        base_currency=config["base_currency"],
        locked_rate=fx,
        lines=lines,
    )
    quotes._audit(
        access, order, "direct_order_created", {"source": source, "currency": currency, "rate": str(fx)}
    )
    result = orders.confirm_order({"company_id": access.company_id, "order_id": order.name})
    return {"display_code": order.portal_reference, **{k: result.get(k) for k in ("order_id", "status", "sales_order", "shortages")}}
