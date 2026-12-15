"""Submit one planned stock batch through ERPNext on an opted-in performance fixture."""

import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from itertools import islice

from smartstock.fixture_data import COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_workload_plan import MAX_BATCH, SKU_COUNT, order_rows, stock_batches

FIXTURE_SITE = r"fixture-perf-[a-z0-9](?:[a-z0-9-]{0,32}[a-z0-9])?-a\.smartstock\.localhost"
RECEIPT = "Material Receipt"
TRANSFER = "Material Transfer"
PLAN_KEY = "smartstock_perf_seed_plan_v1"
REMARK_PREFIX = "SmartStock performance fixture ["


def _guard(site, allow_tests, enabled):
    if (not re.fullmatch(FIXTURE_SITE, site or "") or allow_tests not in (1, True) or enabled not in (1, True)):
        raise ValueError("Posting requires a dedicated opted-in disposable performance fixture.")



def _seal_plan(frappe, company, order_day, batch_size, *, require_existing=False):
    """Persist one stock/order manifest per disposable site while the company is locked."""
    if not isinstance(order_day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", order_day):
        raise ValueError("Provide the ISO fixture order day.")
    day = date.fromisoformat(order_day)
    digest = hashlib.sha256()
    for row in stock_batches(day, batch_size):
        digest.update(json.dumps(asdict(row), sort_keys=True, separators=(",", ":")).encode() + b"\n")
    digest.update(json.dumps(order_rows(day), separators=(",", ":")).encode())
    manifest = json.dumps({
        "site": frappe.local.site,
        "order_day": order_day,
        "stock_batch_size": batch_size,
        "catalog_size": SKU_COUNT,
        "digest": digest.hexdigest(),
        "version": 1,
    }, sort_keys=True, separators=(",", ":"))
    db = frappe.db
    existing = db.get_value("DefaultValue", {"parent": "__default", "defkey": PLAN_KEY},
                            "defvalue", cache=False, for_update=True)
    if existing is None:
        if require_existing:
            raise ValueError("The synthetic seed manifest is missing.")
        # Never silently adopt a fixture touched by an earlier, unsealed seeder.
        if db.exists("Stock Entry", {"company": company, "remarks": ["like", REMARK_PREFIX + "%"]}):
            raise ValueError("Existing synthetic stock has no pinned plan; use a fresh fixture.")
        db.set_default(PLAN_KEY, manifest)
    elif existing != manifest:
        raise ValueError("Synthetic seed plan differs from the pinned manifest; use a fresh fixture.")


def _lock_fixture_company(db):
    company = db.get_value("SmartStock Company", {"name": COMPANY_A, "active": 1}, "company", for_update=True)
    if company != "Fixture Company A":
        raise ValueError("The synthetic company is missing.")
    return company


def _select(order_day, batch_index, batch_size):
    if not isinstance(order_day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", order_day):
        raise ValueError("Provide the ISO fixture order day.")
    if type(batch_index) is not int or not 0 <= batch_index < 27500:
        raise ValueError("Provide a valid zero-based batch index.")
    batch = next(islice(stock_batches(date.fromisoformat(order_day), batch_size), batch_index, None), None)
    if batch is None:
        raise ValueError("The batch index does not exist for this plan.")
    return batch


def _native_lines(batch, items, source, target):
    if not target or (batch.source is not None and (not source or source == target)):
        raise ValueError("The synthetic shelves could not be resolved independently.")
    if set(items) != set(batch.skus) or len(set(items.values())) != len(batch.skus):
        raise ValueError("Create all distinct synthetic products for this batch first.")
    lines = []
    expected = Counter()
    for sku in batch.skus:
        code = items[sku]
        line = {"item_code": code, "qty": batch.quantity, "t_warehouse": target}
        expected[code, target, Decimal(batch.quantity)] += 1
        if batch.source is None:
            line.update({"basic_rate": 10, "set_basic_rate_manually": 1})
        else:
            line["s_warehouse"] = source
            expected[code, source, Decimal(-batch.quantity)] += 1
        lines.append(line)
    return lines, expected


def _shelf(db, location, parent, company):
    if location is None:
        return None
    leaf = db.get_value("SmartStock Location", {"name": location, "warehouse": WAREHOUSE_A1, "active": 1}, "erpnext_warehouse")
    if not leaf or db.get_value("Warehouse", {"name": leaf, "company": company,
                                             "is_group": 0, "disabled": 0}, "parent_warehouse") != parent:
        raise ValueError("A synthetic shelf is missing or outside the fixture warehouse.")
    return leaf


def _verify(frappe, name, company, batch, entry_type, expected):
    db = frappe.db
    header = db.get_value("Stock Entry", {"name": name, "company": company, "docstatus": 1},
                          ["stock_entry_type", "posting_date"], as_dict=True)
    if not header or header.stock_entry_type != entry_type or str(header.posting_date) != batch.posting_day:
        raise ValueError("The existing synthetic reference does not match this stock batch.")
    rows = frappe.get_all("Stock Ledger Entry", {
        "company": company, "voucher_type": "Stock Entry", "voucher_no": name, "is_cancelled": 0,
    }, ["item_code", "warehouse", "actual_qty"])
    actual = Counter((row.item_code, row.warehouse, Decimal(str(row.actual_qty))) for row in rows)
    if actual != expected:
        raise ValueError("The stock batch did not produce the expected native ledger rows.")


def post_batch(order_day, batch_index, batch_size=MAX_BATCH):
    """Bench only: commit one exact planned batch or roll it back on a mismatch."""
    import frappe

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    db = frappe.db
    try:
        company = _lock_fixture_company(db)
        _seal_plan(frappe, company, order_day, batch_size)
        batch = _select(order_day, batch_index, batch_size)
        parent = db.get_value("SmartStock Warehouse", {"name": WAREHOUSE_A1, "company": COMPANY_A, "active": 1}, "warehouse")
        if not parent:
            raise ValueError("The synthetic company and warehouse are missing.")
        source, target = (_shelf(db, location, parent, company) for location in (batch.source, batch.destination))
        items = {}
        for row in frappe.get_all("SmartStock Company Product", {
            "company": COMPANY_A, "sku": ["in", batch.skus], "active": 1,
        }, ["sku", "item"]):
            if row.sku in items or not db.exists("Item", {
                "name": row.item, "item_name": f"Synthetic workload {row.sku}", "disabled": 0, "is_stock_item": 1,
                "has_serial_no": 0, "has_batch_no": 0,
            }):
                raise ValueError("Only active ordinary synthetic products can be seeded.")
            items[row.sku] = row.item
        lines, expected = _native_lines(batch, items, source, target)
        entry_type = TRANSFER if batch.source is not None else RECEIPT
        remark = f"{REMARK_PREFIX}{batch.operation_ref}]"
        existing = frappe.get_all("Stock Entry", {"company": company, "remarks": remark}, pluck="name", limit_page_length=2)
        if len(existing) > 1:
            raise ValueError("More than one fixture voucher has this reference.")
        if existing:
            name = existing[0]
        else:
            entry = frappe.get_doc({
                "doctype": "Stock Entry", "stock_entry_type": entry_type, "company": company, "remarks": remark,
                "set_posting_time": 1, "posting_date": batch.posting_day, "posting_time": "12:00:00", "items": lines,
            })
            entry.flags.ignore_permissions = True
            entry.insert()
            entry.submit()
            name = entry.name
        _verify(frappe, name, company, batch, entry_type, expected)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"batch_index": batch_index, "ledger_rows": sum(expected.values()), "replayed": bool(existing)}
