"""Live stock and accounting alerts for authorized inbox users."""

from collections import defaultdict, deque
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256

import frappe
from frappe.utils import now_datetime

from smartstock.receipt_rules import format_quantity
from smartstock.stock_reads import PRODUCT, quarantine_stock


def _id(kind, key, version):
    return kind + ":" + sha256(f"{key}:{version}".encode()).hexdigest()[:32]


def low_stock(access):
    from smartstock.replenishment import shelf_availability

    products = frappe.get_all(PRODUCT, {"company": access.company_id, "active": 1, "reorder_target": [">", 0]},
                              ["name", "item", "sku", "reorder_minimum", "modified"])
    if not products:
        return
    available, updated = shelf_availability(access.company_id, products)
    for product in products:
        quantity = available[product.item]
        if quantity >= product.reorder_minimum:
            continue
        changed = max(product.modified, updated.get(product.item, product.modified))
        yield {"kind": "lowStock", "view": "catalog", "id": _id("lowStock", product.name, changed),
               "time": changed, "label": product.sku, "product": product.name,
               "available": format_quantity(quantity), "minimum": product.reorder_minimum}


def aged_stock(movements, cutoff):
    """Consume oldest receipts within each item, serial and batch in posting order."""
    lots = defaultdict(deque)
    for row in movements:
        queue = lots[row.item_code, row.serial_no, row.batch_no]
        qty = Decimal(str(row.actual_qty))
        if row.qty is not None:
            qty = Decimal(str(row.qty)).copy_sign(qty)
        while queue and qty < 0:
            received, units = queue.popleft()
            qty += units
            if qty > 0:
                queue.appendleft((received, qty))
                qty = Decimal(0)
        if qty > 0:
            queue.append((row.posting_datetime, qty))
    aged = {}
    for (item, _, _), queue in lots.items():
        for received, qty in queue:
            if received >= cutoff:
                break
            oldest, total = aged.get(item, (received, Decimal(0)))
            aged[item] = min(oldest, received), total + qty
    return aged


def _movements(access, warehouse, items):
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    identity = frappe.qb.DocType("Serial and Batch Entry")
    query = (frappe.qb.from_(ledger).left_join(identity).on(identity.parent == ledger.serial_and_batch_bundle)
             .select(ledger.item_code, ledger.actual_qty, ledger.posting_datetime,
                     identity.serial_no, identity.batch_no, identity.qty)
             .where((ledger.company == access.erpnext_company) & (ledger.warehouse == warehouse)
                    & (ledger.is_cancelled == 0) & ledger.item_code.isin(items))
             .orderby(ledger.posting_datetime, ledger.creation, ledger.name, identity.idx))
    offset = 0
    while True:
        rows = query.limit(1000).offset(offset).run(as_dict=True)
        yield from rows
        if len(rows) < 1000:
            break
        offset += len(rows)


def quarantine(access):
    balances = quarantine_stock(access)
    if not balances:
        return
    products = frappe.get_all(PRODUCT, {"company": access.company_id, "item": ["in", [b.item_code for b in balances]]},
                              ["item", "sku"])
    if not products:
        return
    movements = _movements(access, balances[0].warehouse, [p.item for p in products])
    aged = aged_stock(movements, now_datetime() - timedelta(days=7))
    for product in products:
        if product.item in aged:
            since, units = aged[product.item]
            yield {"kind": "quarantine", "view": "warehouse", "id": _id("quarantine", product.item, since),
                   "label": product.sku, "query": product.sku, "time": since, "quantity": format_quantity(units)}


def finance(access):
    from smartstock import datev, exports, shipments
    from smartstock.invoice import TRANSFER
    from smartstock.orders import ORDER
    from smartstock.repairs import REPAIR

    company = access.company_id
    for table, provider in ((datev.BATCH, "DATEV"), (exports.BATCH, "generic")):
        batches = frappe.get_all(table, {"company": company},
                                 ["name", "status", "period_start", "period_end", "modified"],
                                 order_by="creation desc, name asc", limit=100)
        for row in batches:
            if row.status == "rejected" or (provider == "DATEV" and row.status == "prepared"):
                yield {"kind": "sync" if row.status == "rejected" else "export", "provider": provider,
                       "id": row.name + ":" + row.status, "view": "finance", "record": row.name,
                       "label": provider, "start": str(row.period_start), "end": str(row.period_end), "time": row.modified}
    failed = []
    for condition in ({"status": "pending", "last_failure_code": ["is", "set"]}, {"status": "needs_reconciliation"}):
        failed.extend(frappe.get_all(TRANSFER, {"company": company, **condition},
                                     ["invoice", "status", "last_failure_code", "modified"],
                                     order_by="modified desc", limit=100))
    if not failed:
        return
    filters = {"company": company, "sales_invoice": ["in", [f.invoice for f in failed]]}
    orders = {r.sales_invoice: r.name for r in frappe.get_all(ORDER, filters, ["sales_invoice", "name"])}
    orders.update({r.sales_invoice: r.order for r in frappe.get_all(shipments.SHIPMENT, filters, ["sales_invoice", "order"])})
    codes = {row.name: row.portal_reference for row in frappe.get_all(
        ORDER, {"company": company, "name": ["in", list(set(orders.values()))]}, ["name", "portal_reference"],
    )} if orders and "manage_orders" in access.capabilities else {}
    repairs = {row.sales_invoice: row.portal_reference for row in frappe.get_all(
        REPAIR, filters, ["sales_invoice", "portal_reference"],
    )} if "manage_orders" in access.capabilities else {}
    for row in failed:
        if not row.last_failure_code and row.status == "pending":
            continue
        order = codes.get(orders.get(row.invoice))
        repair = repairs.get(row.invoice)
        view = "orders" if order else "repairs" if repair else "finance"
        yield {"kind": "sync", "id": _id("sync", row.invoice, row.modified), "time": row.modified,
               "status": row.status, "view": view, "query": order or repair,
               "invoice": row.invoice, "label": row.invoice,
               "reason": row.last_failure_code if row.last_failure_code in ("missing_account_mapping", "closed_period") else None}
