"""Read only aggregate workload counts from a disposable pilot fixture."""

import re
from datetime import date

from smartstock.fixture_data import COMPANY_A, COMPANY_B
from smartstock.pilot_performance import WORKLOAD


def _snapshot(site, allow_tests, db, order_day):
    if not allow_tests or not re.fullmatch(r"fixture-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?-a\.smartstock\.localhost", site or ""):
        raise ValueError("Pilot counts require a disposable test fixture.")
    if not isinstance(order_day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", order_day):
        raise ValueError("Provide an ISO order day.")
    try:
        day = date.fromisoformat(order_day)
    except ValueError:
        raise ValueError("Provide an ISO order day.") from None
    names = ((COMPANY_A, "Fixture Company A"), (COMPANY_B, "Fixture Company B"))
    if any(db.get_value("SmartStock Company", {"name": key, "active": 1}, "company") != native for key, native in names):
        raise ValueError("Expected both synthetic companies in the fixture.")

    primary = {"company": COMPANY_A}
    counts = {
        "skus": db.count("SmartStock Company Product", {**primary, "active": 1}),
        "orders_per_day": db.count("SmartStock Order", {
            **primary, "status": ["!=", "cancelled"], "purchased_at": ["like", day.isoformat() + "%"],
        }),
        "historical_movements": db.count("Stock Ledger Entry", {
            "company": names[0][1], "is_cancelled": 0, "posting_date": ["<", day.isoformat()],
        }),
        "warehouses": db.count("SmartStock Warehouse", {**primary, "active": 1}),
        "companies": db.count("SmartStock Company", {"name": ["in", [key for key, _ in names]], "active": 1}),
    }
    return {"workload_counts": counts, "below_minimum": [key for key, count in counts.items() if count < WORKLOAD[key]],
            "activity": "requires_browser_evidence"}


def snapshot(order_day):
    """Bench-only entry point. This does not seed records or measure response times."""
    import frappe

    return _snapshot(frappe.local.site, frappe.conf.get("allow_tests") in (1, True), frappe.db, order_day)


def require_complete(order_day):
    """Fail the seed runner when its final read-only preflight finds missing data."""
    report = snapshot(order_day)
    if report["below_minimum"]:
        raise ValueError("The synthetic fixture is missing required workload counts.")
    return report
