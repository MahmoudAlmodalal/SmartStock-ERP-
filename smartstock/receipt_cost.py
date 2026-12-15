"""Resolve purchase terms on the server, in stock units."""
from decimal import Decimal
from re import fullmatch

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.receiving import authorize_receiving
from smartstock.receipt_rules import parse_rate

CLOSED = ["Closed", "Completed", "Cancelled", "On Hold"]


def terms(company_id, warehouse_id, product_id, currency=None):
    access = authorize_receiving(company_id, warehouse_id, product_id)
    base = frappe.get_cached_value("Company", access.erpnext_company, "default_currency")
    currency = currency or base
    if not isinstance(currency, str) or not fullmatch("[A-Z]{3}", currency):
        raise AccessError("validation_error", 400, "Invalid purchase currency.")
    rate = buying_rate(currency, base)
    po, line = frappe.qb.DocType("Purchase Order"), frappe.qb.DocType("Purchase Order Item")
    orders = (frappe.qb.from_(po).join(line).on(line.parent == po.name)
              .select(po.name, po.supplier, po.currency, po.conversion_rate, line.name.as_("row_id"),
                      line.rate, line.conversion_factor, line.qty, line.received_qty)
              .where((po.company == access.erpnext_company) & (po.docstatus == 1) & po.status.notin(CLOSED)
                     & (line.item_code == access.product.erpnext_item) & (line.qty > line.received_qty)
                     & (line.delivered_by_supplier == 0))
              .orderby(po.name, line.idx).run(as_dict=True))
    for row in orders:
        row.remaining = (row.qty - row.received_qty) * row.conversion_factor
        row.unit_cost = row.rate / row.conversion_factor
    return {"base": base, "exchange_rate": str(rate), "orders": orders,
            "can_confirm": manager(company_id)}


def manager(company_id):
    access = require_company_access(company_id)
    return bool({"manage_catalog", "manage_memberships"} & set(access.capabilities))


def buying_rate(currency, base):
    if currency == base:
        return Decimal(1)
    from erpnext.setup.utils import get_exchange_rate

    if not frappe.db.exists("Currency", {"name": currency, "enabled": 1}):
        raise AccessError("exchange_rate_missing", 409, "Currency is unavailable.")
    rate = parse_rate(get_exchange_rate(currency, base, frappe.utils.today(), args="for_buying"))
    if not rate:
        raise AccessError("exchange_rate_missing", 409, "No buying rate for the posting date.")
    return rate


def resolve(access, request, approved):
    base = frappe.get_cached_value("Company", access.erpnext_company, "default_currency")
    if "purchase_order" in request:
        po = frappe.db.get_value("Purchase Order", {"name": request["purchase_order"], "company": access.erpnext_company,
                                 "docstatus": 1}, ["status", "currency", "conversion_rate"], as_dict=True, for_update=True)
        line = frappe.db.get_value("Purchase Order Item", {"parent": request["purchase_order"],
                                   "name": request["purchase_order_item"], "item_code": access.product.erpnext_item,
                                   "delivered_by_supplier": 0}, ["rate", "qty", "received_qty", "conversion_factor"],
                                   as_dict=True, for_update=True)
        if not po or po.status in CLOSED or not line or not parse_rate(line.conversion_factor):
            raise AccessError("order_state", 409, "Select an open Purchase Order row.")
        factor = Decimal(str(line.conversion_factor))
        if Decimal(request["quantity"]) > (Decimal(str(line.qty)) - Decimal(str(line.received_qty))) * factor:
            raise AccessError("receipt_exceeds_order", 409, "Quantity exceeds the open purchase quantity.")
        currency, exchange = po.currency, parse_rate(po.conversion_rate)
        cost = Decimal(str(line.rate)) / factor
    elif "unit_cost" in request:
        currency = request["purchase_currency"]
        exchange = buying_rate(currency, base)
        cost = Decimal(request["unit_cost"])
    else:
        currency, exchange, cost = base, Decimal(1), parse_rate(approved)
    if cost is None or cost < 0 or not exchange:
        raise AccessError("receipt_rate_missing", 400, "A valid receipt cost and exchange rate are required.", {"product_id": "no_rate"})
    if not cost and not (request.get("confirm_zero_cost") and manager(access.company_id)):
        raise AccessError("zero_cost_forbidden", 403, "Zero cost requires manager confirmation.")
    return cost * exchange, {"currency": currency, "base": base, "unit_cost": str(cost),
                             "exchange_rate": str(exchange), "zero_confirmed": cost == 0,
                             "purchase_order_item": request.get("purchase_order_item")}


def purchase_receipt(request, location, tracking, rate):
    from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt
    from smartstock.orders import _as_erpnext

    with _as_erpnext():
        doc = make_purchase_receipt(request["purchase_order"], args={"filtered_children": [request["purchase_order_item"]]})
        if len(doc.items) != 1 or doc.items[0].purchase_order_item != request["purchase_order_item"]:
            raise AccessError("order_state", 409, "Purchase Order changed. Refresh and retry.")
        row = doc.items[0]
        row.qty = row.received_qty = float(Decimal(request["quantity"]) / Decimal(str(row.conversion_factor)))
        row.stock_qty = float(request["quantity"])
        row.warehouse = location.erpnext_warehouse
        row.update(tracking)
        row.allow_zero_valuation_rate = int(not rate)
        doc.insert()
        doc.submit()
        return doc
