"""Verify new pick/dispatch effects and harmless replays on the dedicated CI site."""

from collections import Counter
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_native_fixture_check import _expect
from smartstock.pilot_workload_orders import HEADER, _payload, _verified_counts, _verify_seeded_orders
from smartstock.pilot_workload_plan import OTHER_SHELF, order_rows
from smartstock.pilot_workload_posting import _guard, _shelf


def verify():
    """Bench only, after the two-SKU seed proof. No live seller or timing capture."""
    import frappe
    from frappe.utils import getdate

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    from smartstock.orders import confirm_order, import_orders
    from smartstock.picking import _staging, confirm_pick, dispatch_order

    db = frappe.db
    company = db.get_value("SmartStock Company", {"name": COMPANY_A, "active": 1}, "company")
    _expect(company, "Fixture Company A", "Expected the performance fixture company.")
    if db.get_value("SmartStock Company", COMPANY_A, "notify_dispatch"):
        raise ValueError("Notifications must be disabled on the dedicated sale fixture.")
    parent = db.get_value("SmartStock Warehouse", {"name": WAREHOUSE_A1, "company": COMPANY_A, "active": 1}, "warehouse")
    shelf = _shelf(db, OTHER_SHELF, parent, company)
    order_day = getdate().isoformat()
    payload, _ = _payload(order_day)
    row = payload["file_text"].splitlines()[1]
    external_ref, _, _, sku, _ = row.split("\t")
    payload["file_text"] = HEADER + "\n" + row + "\n"
    item = db.get_value("SmartStock Company Product", {"company": COMPANY_A, "sku": sku, "active": 1}, "item")
    if not shelf or not item:
        raise ValueError("Run the dedicated two-SKU stock seed before the sale proof.")

    def ledger():
        rows = frappe.get_all("Stock Ledger Entry", filters={"company": company, "item_code": item, "is_cancelled": 0},
                              fields=["name", "voucher_type", "voucher_no", "warehouse", "actual_qty"])
        return {r.name: (r.voucher_type, r.voucher_no, r.warehouse, Decimal(str(r.actual_qty))) for r in rows}

    def new_rows(before, after):
        if any(after.get(key) != row for key, row in before.items()):
            raise ValueError("Persisted stock evidence changed unexpectedly.")
        return [row for key, row in after.items() if key not in before]

    def owned_balance(warehouse):
        amount = db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty")
        return Decimal(str(amount or 0))

    try:
        _expect(owned_balance(shelf), Decimal(1), "Expected exactly one synthetic unit on the opening shelf.")
        db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
        with patch("smartstock.access._active_actor", return_value={"login": ADMINISTRATOR, "name": ADMINISTRATOR}):
            _expect(_verified_counts(import_orders(payload), 1), (1, 0), "Expected one fresh synthetic order.")
            _verify_seeded_orders(frappe, order_rows(date.fromisoformat(order_day))[:1])
            print("PASS dedicated pilot order reconciliation: exact saved reference and product line")
            order = db.get_value("SmartStock Order", {"company": COMPANY_A, "seller_account": payload["seller_account"],
                                                      "marketplace": payload["marketplace"], "external_order_id": external_ref})
            if not order:
                raise ValueError("The imported synthetic order was not found.")
            request = {"company_id": COMPANY_A, "order_id": order}
            _expect(confirm_order(request)["status"], "confirmed", "Expected the synthetic order to reserve stock.")
            staging = _staging(company)
            before_pick = ledger()
            _expect(confirm_pick(request)["status"], "picked", "The first pick did not finish.")
            picked = ledger()
            transfers = new_rows(before_pick, picked)
            vouchers = {row[1] for row in transfers}
            if len(vouchers) != 1:
                raise ValueError("Expected exactly one new transfer voucher after the first pick.")
            voucher = next(iter(vouchers))
            _expect(Counter(transfers), Counter([("Stock Entry", voucher, shelf, Decimal(-1)),
                                                 ("Stock Entry", voucher, staging, Decimal(1))]),
                    "The first pick did not transfer one unit to staging.")
            _expect(confirm_pick(request)["status"], "picked", "Picked-state replay was not idempotent.")
            _expect(ledger(), picked, "Pick replay added or modified native ledger rows.")

            sent = dispatch_order(request)
            _expect(sent["status"], "dispatched", "The first shipment did not finish.")
            shipped = ledger()
            _expect(new_rows(picked, shipped), [("Delivery Note", sent["delivery_note"], staging, Decimal(-1))],
                    "The first shipment did not consume exactly one staged unit.")
            _expect(dispatch_order(request), sent, "Dispatch replay did not return the original shipment.")
            _expect(ledger(), shipped, "Dispatch replay added or modified native ledger rows.")
            _expect(owned_balance(shelf) + owned_balance(staging), Decimal(0), "The synthetic unit was not fully shipped.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    print("PASS dedicated pilot sale: fresh pick posted two rows, fresh dispatch posted one, replays posted none")
