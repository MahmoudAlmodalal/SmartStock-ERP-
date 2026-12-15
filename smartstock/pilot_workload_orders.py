"""Import the fixed synthetic order day into the dedicated performance fixture."""

import re
from collections import Counter
from datetime import date
from unittest.mock import patch

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A
from smartstock.pilot_workload_plan import MAX_BATCH, order_rows
from smartstock.pilot_workload_posting import _guard, _lock_fixture_company, _seal_plan

SELLER = "Synthetic Performance"
MARKETPLACE = "DE"

HEADER = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased"


def _payload(order_day):
    if not isinstance(order_day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", order_day):
        raise ValueError("Provide the ISO fixture order day.")
    orders = order_rows(date.fromisoformat(order_day))
    lines = [HEADER]
    for ref, day, sku, count in orders:
        lines.append(f"{ref}\tfixture-line-1\t{day}\t{sku}\t{count}")
    return {"company_id": COMPANY_A, "seller_account": SELLER, "marketplace": MARKETPLACE,
            "file_text": "\n".join(lines) + "\n"}, len(orders)


def _verified_counts(result, expected):
    new, duplicate = result["orders_new"], result["orders_duplicate"]
    if (result["rows"] != expected or new + duplicate != expected or result["lines_new"] != new
            or result["orders_review"] or result["problems_total"]):
        raise ValueError("Synthetic order import is missing products or has conflicting prior input.")
    return new, duplicate


def _verify_seeded_orders(frappe, planned_rows):
    """Reconcile exactly the seeded seller's orders and rows, not minimum aggregate counts."""
    expected = {ref: (day, sku, qty) for ref, day, sku, qty in planned_rows}
    parents = frappe.get_all("SmartStock Order", {
        "company": COMPANY_A, "seller_account": SELLER, "marketplace": MARKETPLACE,
    }, ["name", "external_order_id", "purchased_at", "status", "recipient_name", "shipping_address"])
    if Counter(o.external_order_id for o in parents) != Counter(expected.keys()):
        raise ValueError("Synthetic seller order references do not exactly match the pinned plan.")
    names = {}
    for order in parents:
        if (order.purchased_at != expected[order.external_order_id][0] or order.status != "imported"
                or order.recipient_name or order.shipping_address):
            raise ValueError("Synthetic order date, initial state, or recipient fields differ from the pinned plan.")
        names[order.name] = order.external_order_id

    skus = [sku for _, sku, _ in expected.values()]
    products = frappe.get_all("SmartStock Company Product", {
        "company": COMPANY_A, "sku": ["in", skus], "active": 1,
    }, ["name", "sku"])
    if Counter(p.sku for p in products) != Counter(skus):
        raise ValueError("Synthetic order products do not exactly match active fixture SKUs.")
    product_ids = {p.sku: p.name for p in products}
    lines = frappe.get_all("SmartStock Order Line", {
        "parenttype": "SmartStock Order", "parentfield": "lines", "parent": ["in", list(names)],
    }, ["parent", "seller_sku", "quantity", "product"])
    observed = Counter((names[line.parent], line.seller_sku, line.quantity, line.product) for line in lines)
    planned = Counter((ref, sku, qty, product_ids[sku]) for ref, (_, sku, qty) in expected.items())
    if observed != planned:
        raise ValueError("Persisted synthetic order lines do not exactly match the pinned plan.")


def seed_orders(order_day):
    """Bench-only; matching replays preview only, and changed inputs do not post."""
    import frappe
    from smartstock.orders import import_orders

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    payload, expected = _payload(order_day)
    db = frappe.db
    try:
        company = _lock_fixture_company(db)
        _seal_plan(frappe, company, order_day, MAX_BATCH, require_existing=True)
        with patch("smartstock.access._active_actor", return_value={"login": ADMINISTRATOR, "name": ADMINISTRATOR}):
            preview = _verified_counts(import_orders({**payload, "dry_run": True}), expected)
            if preview[0]:
                saved = _verified_counts(import_orders({**payload, "dry_run": False}), expected)
                if saved != preview:
                    raise ValueError("Saved synthetic rows differ from the verified preview.")
        _verify_seeded_orders(frappe, order_rows(date.fromisoformat(order_day)))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"created": preview[0], "reused": preview[1]}
