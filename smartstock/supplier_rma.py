"""Supplier follow-up only. ERPNext remains responsible for stock and credits."""
from collections import defaultdict, deque
from hashlib import sha256

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.members import _record_audit
from smartstock.stock_reads import QUARANTINE
from smartstock.suppliers import _manager

RMA = "SmartStock Supplier RMA"


def _identity(row):
    return row.item_code, row.serial_no, row.batch_no


def _isolated(access):
    # Consume indistinguishable units FIFO within each item/batch. A returned
    # serial gets a new ledger identity each time it enters quarantine.
    balances = defaultdict(deque)
    for row in frappe.db.sql("""
        select l.name, l.item_code, e.serial_no, e.batch_no, l.posting_datetime,
               coalesce(e.qty, l.actual_qty) as qty
        from `tabStock Ledger Entry` l
        join `tabWarehouse` w on w.name=l.warehouse and w.company=l.company
        left join `tabSerial and Batch Entry` e on e.parent=l.serial_and_batch_bundle
            and e.parenttype='Serial and Batch Bundle'
        where l.company=%s and w.warehouse_name=%s and l.is_cancelled=0
        order by l.posting_datetime, l.creation, l.name
    """, (access.erpnext_company, QUARANTINE), as_dict=True):
        queue = balances[_identity(row)]
        if row.qty > 0:
            queue.append(row)
        else:
            remaining = -row.qty
            while queue and remaining > 0:
                used = min(queue[0].qty, remaining)
                remaining -= used
                queue[0].qty -= used
                if not queue[0].qty:
                    queue.popleft()
    return [row for queue in balances.values() for row in queue]


def _sources(access, items):
    sources = defaultdict(list)
    if not items:
        return sources
    # Supplier orders post a Material Receipt. Direct purchasing posts a
    # Purchase Receipt. Only submitted inward movements establish provenance.
    for row in frappe.db.sql("""
        select l.item_code, e.serial_no, e.batch_no, l.posting_datetime,
               l.voucher_type as receipt_type, l.voucher_no as receipt,
               p.supplier as native_supplier, s.name as local_supplier,
               coalesce(p.supplier_name,s.supplier_name) as supplier_name,
               coalesce(e.qty,l.actual_qty) as qty
        from `tabStock Ledger Entry` l
        left join `tabSerial and Batch Entry` e on e.parent=l.serial_and_batch_bundle
            and e.parenttype='Serial and Batch Bundle'
        left join `tabPurchase Receipt` p on l.voucher_type='Purchase Receipt'
            and p.name=l.voucher_no and p.company=l.company and p.docstatus=1 and p.is_return=0
        left join `tabSmartStock Supplier Receipt` r on l.voucher_type='Stock Entry'
            and r.stock_entry=l.voucher_no
        left join `tabSmartStock Supplier Order` o on o.name=r.`order` and o.company=%s
        left join `tabSmartStock Supplier` s on s.name=o.supplier and s.company=o.company
        where l.company=%s and l.item_code in %s and l.actual_qty>0 and l.is_cancelled=0
            and (p.name is not null or s.name is not null)
        order by l.posting_datetime desc
    """, (access.company_id, access.erpnext_company, tuple(items)), as_dict=True):
        row.supplier = row.native_supplier or row.local_supplier
        sources[_identity(row)].append(row)
    return sources


def cases(access):
    saved = frappe.get_all(RMA, {"company": access.company_id},
                           ["name", "unit_key", "item", "serial_no", "batch_no", "quantity",
                            "receipt_type", "receipt", "supplier_type", "supplier", "status"])
    existing = {row.unit_key for row in saved}
    isolated = _isolated(access)
    for kind in ("Supplier", "SmartStock Supplier"):
        rows = [row for row in saved if row.supplier_type == kind]
        if rows:
            names = dict(frappe.get_all(kind, {"name": ["in", [r.supplier for r in rows]]},
                                        ["name", "supplier_name"], as_list=True))
            for row in rows:
                row.supplier_name = names.get(row.supplier) or row.supplier
    pending = {}
    for row in isolated:
        key = sha256(repr((access.company_id, row.name, _identity(row))).encode()).hexdigest()
        if key not in existing:
            pending[key] = row
    sources = _sources(access, {row.item_code for row in pending.values()})
    for key, row in pending.items():
        options = [{"receipt_type": source.receipt_type, "receipt": source.receipt,
                    "supplier_type": "Supplier" if source.receipt_type == "Purchase Receipt" else "SmartStock Supplier",
                    "supplier": source.supplier, "supplier_name": source.supplier_name}
                   for source in sources[_identity(row)]
                   if source.posting_datetime <= row.posting_datetime and source.qty >= row.qty]
        saved.append(frappe._dict(unit_key=key, item=row.item_code, serial_no=row.serial_no,
                                  batch_no=row.batch_no, quantity=row.qty, quarantine_entry=row.name,
                                  status="isolated", options=options))
    return saved


def listing(access, products, search):
    needle = (search or "").strip().casefold()
    result = []
    for row in cases(access):
        if row.item not in products:
            continue
        sku = products[row.item].sku
        if needle not in " ".join([sku, row.serial_no or "", row.batch_no or "", QUARANTINE]).casefold():
            continue
        result.append({"sku": sku, **{key: row.get(key) for key in (
            "unit_key", "serial_no", "batch_no", "quantity", "receipt", "supplier_name", "status", "options"
        )}})
    return result


def advance(company_id, unit_key, status, receipt=None):
    access = _manager(public_uuid(company_id, "company_id"))
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    row = next((r for r in cases(access) if r.unit_key == unit_key), None)
    if not row:
        raise AccessError("rma_not_found", 404, "Quarantine item not found.")
    previous = row.status
    if previous == "isolated" and status == "sent":
        if frappe.db.get_value(RMA, {"unit_key": unit_key}, "name", for_update=True):
            raise AccessError("rma_state", 409, "RMA already sent.")
        source = next((s for s in row.pop("options") if s["receipt"] == receipt), None)
        if not source:
            raise AccessError("validation_error", 400, "Select the original supplier receipt.")
        source.pop("supplier_name")
        doc = frappe.get_doc({"doctype": RMA, "company": access.company_id, **row, **source, "status": status})
        doc.insert(ignore_permissions=True)
        name = doc.name
    elif previous == "sent" and status in ("replaced", "credited"):
        name = row.name
        current = frappe.db.get_value(RMA, name, "status", for_update=True)
        if current != previous:
            raise AccessError("rma_state", 409, "RMA already resolved.")
        frappe.db.set_value(RMA, name, "status", status)
    else:
        raise AccessError("rma_state", 409, "Invalid supplier RMA transition.")
    _record_audit(access.company_id, access.membership, name, access.actor, "supplier_rma",
                  {"status": previous}, {"status": status})
    return {"status": status}
