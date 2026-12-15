"""Import the fixed synthetic order day into the dedicated performance fixture."""

import re
from datetime import date
from unittest.mock import patch

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A
from smartstock.pilot_workload_plan import order_rows
from smartstock.pilot_workload_posting import _guard

HEADER = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased"


def _payload(order_day):
    if not isinstance(order_day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", order_day):
        raise ValueError("Provide the ISO fixture order day.")
    orders = order_rows(date.fromisoformat(order_day))
    lines = [HEADER]
    for ref, day, sku, count in orders:
        lines.append(f"{ref}\tfixture-line-1\t{day}\t{sku}\t{count}")
    return {"company_id": COMPANY_A, "seller_account": "Synthetic Performance", "marketplace": "DE",
            "file_text": "\n".join(lines) + "\n"}, len(orders)


def _verified_counts(result, expected):
    new, duplicate = result["orders_new"], result["orders_duplicate"]
    if (result["rows"] != expected or new + duplicate != expected or result["lines_new"] != new
            or result["orders_review"] or result["problems_total"]):
        raise ValueError("Synthetic order import is missing products or has conflicting prior input.")
    return new, duplicate


def seed_orders(order_day):
    """Bench-only; matching replays preview only, and changed inputs do not post."""
    import frappe
    from smartstock.orders import import_orders

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    payload, expected = _payload(order_day)
    db = frappe.db
    try:
        if db.get_value("SmartStock Company", {"name": COMPANY_A, "active": 1}, "company",
                        for_update=True) != "Fixture Company A":
            raise ValueError("The synthetic performance company is missing.")
        with patch("smartstock.access._active_actor", return_value={"login": ADMINISTRATOR, "name": ADMINISTRATOR}):
            preview = _verified_counts(import_orders({**payload, "dry_run": True}), expected)
            if preview[0]:
                saved = _verified_counts(import_orders({**payload, "dry_run": False}), expected)
                if saved != preview:
                    raise ValueError("Saved synthetic rows differ from the verified preview.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"created": preview[0], "reused": preview[1]}
