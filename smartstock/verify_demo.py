"""Integration check for a freshly seeded site. Run with bench execute."""

from collections import Counter
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import frappe

from smartstock import (
    demo,
    exports,
    invoice,
    operations_report,
    orders,
    repairs,
    stock_reads,
    suppliers,
    workspace,
)


def _counts():
    return {
        doctype: frappe.db.count(doctype)
        for doctype in (
            "Company",
            "User",
            "Warehouse",
            "SmartStock Company Membership",
            "SmartStock Location",
            "SmartStock Company Product",
            "SmartStock Order",
            "Work Order",
            "Stock Entry",
            "Serial No",
            "Stock Ledger Entry",
            "Delivery Note",
            "Sales Invoice",
            "Purchase Invoice",
            "GL Entry",
            invoice.TRANSFER,
            exports.BATCH,
            repairs.REPAIR,
            suppliers.SUPPLIER_ORDER,
            workspace.SNAP,
        )
    }


def verify_palestine_pilot():
    """Verify a replay and check the same projections used by the Arabic workspace."""
    company = demo.COMPANY_ID
    if not frappe.db.exists("SmartStock Company", company):
        raise ValueError("Seed the Palestine pilot first.")
    before = _counts()
    replay = demo.seed_palestine_pilot()
    assert replay["created"] is False
    assert before == _counts()
    assert before["SmartStock Company Membership"] == 5
    with patch("smartstock.access._active_actor", return_value={"login": "manager@ufq.example"}):
        assert stock_reads.list_products(company)["total"] == 15
        warehouse = stock_reads.list_shelf_contents(company)
        assert warehouse["total"] == 4 and warehouse["staging"]["items"]
        rows = orders.list_orders(company, page_size=50)["orders"]
        states = Counter(row["status"] for row in rows)
        assert states["confirmed"] == 2 and states["picked"] == states["return_inspection"] == 1
        assert all(row["order_source"] == "whatsapp" for row in rows if row["status"] == "confirmed")
        assert states["assembling"] == 1
        build = next(row["build"] for row in rows if row["status"] == "assembling")
        assert len(set(build["reserved_serials"])) == len(build["required_parts"]) == 6
        transfers = [
            invoice.get_invoice(company, row["order_id"])["synchronization"]
            for row in rows
            if row["status"] == "dispatched"
        ]
        assert any(sync["status"] == "confirmed" for sync in transfers)
        assert sum(sync.get("last_failure_code") == "missing_account_mapping" for sync in transfers) == 1
        assert exports.list_batches(company)["batches"][0]["summary"]["invoice_count"] > 0
        assert {row["status"] for row in repairs.list_repairs(company)["repairs"]} == {"received", "in_repair"}
        current = operations_report.summary(company)
        assert current["supplier_orders_waiting"] == 1
        assert workspace.backlog(company)["days"][0]["orders"] == current["orders_waiting"]
        today = frappe.utils.getdate()
        prior = operations_report.summary(
            company, str(today - timedelta(days=2 * today.day - 1)), str(today - timedelta(days=today.day))
        )
        for report in (current, prior):
            assert report["sales"] and report["purchases"]
        for age in (0, 30):
            end = today - timedelta(days=age)
            month = operations_report.summary(company, str(end - timedelta(days=29)), str(end))
            assert month["sales"], f"No posted sales for the 30 days ending {end}"
        assert {row["currency"] for row in current["sales"]} == {"USD", "ILS"}
        assert current["stock"]["unavailable"] == "1"
        assert Decimal(current["stock"]["value"]) > 40000
        return {"orders": dict(states), "stock": current["stock"], "invoices": before["Sales Invoice"]}
