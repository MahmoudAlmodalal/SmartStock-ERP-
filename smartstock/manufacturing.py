"""Manufacturing schedule and costs using posted ERPNext work orders and job cards."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal

import frappe
from frappe.query_builder.functions import Sum

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.assembly import _release
from smartstock.datev import _date
from smartstock.orders import _invalid, _manager
from smartstock.receipt_rules import format_quantity

WORK_ORDER_FIELDS = [
    "name", "bom_no", "production_item", "status", "qty", "produced_qty",
    "planned_start_date", "planned_end_date", "actual_start_date", "actual_end_date",
    "planned_operating_cost", "actual_operating_cost", "additional_operating_cost",
]
SCHEDULE = "SmartStock Build Schedule"


def list_boms(company_id, search=None):
    access = _manager(public_uuid(company_id, "company_id"))
    filters = {"company": access.erpnext_company, "docstatus": 1, "is_active": 1}
    if search:
        if not isinstance(search, str) or len(search) > 100:
            raise _invalid("search", "Use up to 100 characters.")
        search = search.strip()
        if search:
            exact = frappe.get_all("BOM", {**filters, "name": search}, ["name", "item_name"], limit=1)
            if exact:
                return {"boms": exact}
            filters["item_name"] = ["like", f"%{search}%"]
    return {"boms": frappe.get_all("BOM", filters, ["name", "item_name"], order_by="item_name asc, name asc", limit=50)}


def schedule_build(payload):
    unknown = sorted(set(payload) - {"company_id", "bom", "quantity", "planned_start", "operation_reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    start = payload.get("planned_start")
    if not isinstance(start, str) or len(start) != 16:
        raise _invalid("planned_start", "Enter the local date and time.")
    try:
        planned = datetime.strptime(start, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise _invalid("planned_start", "Enter the local date and time.") from None
    bom, quantity = payload.get("bom"), payload.get("quantity")
    snapshot = {"bom": bom, "quantity": quantity, "planned_start": planned.isoformat(timespec="minutes")}
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    scope = {"company": access.company_id, "operation_reference": reference}
    acknowledgement = {"company_id": access.company_id, "operation_reference": reference, **snapshot}
    saved = frappe.db.get_value(SCHEDULE, scope, ["work_order", "request_snapshot"], as_dict=True, for_update=True)
    if saved:
        if frappe.parse_json(saved.request_snapshot) != snapshot:
            raise AccessError("idempotency_conflict", 409, "Another scheduled build uses this reference.")
        return {**acknowledgement, "work_order": saved.work_order, "status": "released", "shortages": []}
    result = _release(access, bom, quantity, planned_start=planned)
    if result["work_order"]:
        frappe.get_doc({"doctype": SCHEDULE, **scope, "work_order": result["work_order"],
                        "request_snapshot": frappe.as_json(snapshot)}).insert(ignore_permissions=True)
    return {**acknowledgement, **{key: result[key] for key in ("work_order", "status", "shortages")}}


def _number(value):
    return Decimal(str(value or 0))


def _amount(value):
    return format_quantity(value.quantize(Decimal("0.01")))


def overview(company_id, period_start, period_end):
    access = _manager(public_uuid(company_id, "company_id"))
    start, end = _date(period_start, "period_start"), _date(period_end, "period_end")
    if end < start or (end - start).days > 90:
        raise _invalid("period_end", "Choose a period of at most 91 days.")
    lower = datetime.combine(start, time.min)
    upper = datetime.combine(end + timedelta(days=1), time.min)
    orders = _orders(access.erpnext_company, lower, upper)
    currency = frappe.get_cached_value("Company", access.erpnext_company, "default_currency")
    scope = {"company_id": access.company_id, "period_start": str(start), "period_end": str(end), "currency": currency}
    if not orders:
        return {**scope, "work_orders": [], "capacity": []}
    order_ids = [row.name for row in orders]
    boms = {row.name: row for row in frappe.get_all("BOM", {"name": ["in", list({row.bom_no for row in orders})], "company": access.erpnext_company},
                                                    ["name", "quantity", "base_raw_material_cost"])}
    products = {row.item: row.sku for row in frappe.get_all("SmartStock Company Product", {
        "company": access.company_id, "item": ["in", list({row.production_item for row in orders})],
    }, ["item", "sku"])}
    consumed = _consumed_material(access.erpnext_company, order_ids)
    slots = _slots(access.erpnext_company, order_ids, lower, upper)
    operations = defaultdict(list)
    for row in slots:
        operations[row.work_order].append({
            "job_card": row.job_card, "operation": row.operation, "workstation": row.workstation,
            "from_time": str(row.from_time), "to_time": str(row.to_time),
        })
    result = []
    for row in orders:
        bom = boms.get(row.bom_no)
        planned_material = _number(bom.base_raw_material_cost) * _number(row.qty) / _number(bom.quantity) if bom and bom.quantity else None
        actual_material = consumed.get(row.name)
        planned_labor = _number(row.planned_operating_cost)
        actual_labor = _number(row.actual_operating_cost)
        result.append({
            "work_order": row.name, "sku": products.get(row.production_item, row.production_item), "status": row.status,
            "quantity": format_quantity(_number(row.qty)), "produced_quantity": format_quantity(_number(row.produced_qty)),
            "planned_start": str(row.planned_start_date) if row.planned_start_date else None,
            "planned_end": str(row.planned_end_date) if row.planned_end_date else None,
            "planned_material": _amount(planned_material) if planned_material is not None else None,
            "actual_material": _amount(actual_material) if actual_material is not None else None,
            "planned_labor": _amount(planned_labor), "actual_labor": _amount(actual_labor),
            "additional_cost": _amount(_number(row.additional_operating_cost)), "operations": operations[row.name],
        })
    return {**scope, "work_orders": result, "capacity": _capacity(slots, start, end)}


def _orders(company, lower, upper):
    work = frappe.qb.DocType("Work Order")
    job = frappe.qb.DocType("Job Card")
    slot = frappe.qb.DocType("Job Card Scheduled Time")
    overlapping = (
        frappe.qb.from_(job).join(slot).on(slot.parent == job.name)
        .select(job.work_order).where((job.company == company) & (job.docstatus < 2)
                                     & (slot.from_time < upper) & (slot.to_time > lower))
    )
    return (
        frappe.qb.from_(work).select(*(work[field] for field in WORK_ORDER_FIELDS))
        .where((work.company == company) & (work.docstatus == 1)
               & (((work.planned_start_date < upper) & ((work.planned_end_date >= lower) | (work.planned_start_date >= lower)))
                  | ((work.actual_start_date < upper) & ((work.actual_end_date >= lower) | (work.actual_start_date >= lower)))
                  | work.name.isin(overlapping)))
        .orderby(work.planned_start_date, work.name).run(as_dict=True)
    )


def _consumed_material(company, orders):
    stock = frappe.qb.DocType("Stock Entry")
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    rows = (
        frappe.qb.from_(stock).join(ledger).on(ledger.voucher_no == stock.name)
        .select(stock.work_order, Sum(ledger.stock_value_difference).as_("value"))
        .where((stock.company == company) & (stock.work_order.isin(orders)) & (stock.docstatus == 1)
               & (stock.purpose == "Manufacture") & (ledger.voucher_type == "Stock Entry")
               & (ledger.company == company) & (ledger.is_cancelled == 0) & (ledger.actual_qty < 0))
        .groupby(stock.work_order).run(as_dict=True)
    )
    return {row.work_order: -_number(row.value) for row in rows}


def _slots(company, orders, lower, upper):
    job = frappe.qb.DocType("Job Card")
    slot = frappe.qb.DocType("Job Card Scheduled Time")
    return (
        frappe.qb.from_(job).join(slot).on(slot.parent == job.name)
        .select(job.name.as_("job_card"), job.work_order, job.operation, job.workstation, slot.from_time, slot.to_time)
        .where((job.company == company) & (job.work_order.isin(orders)) & (job.docstatus < 2)
               & (slot.from_time < upper) & (slot.to_time > lower))
        .orderby(slot.from_time, job.name).run(as_dict=True)
    )


def _capacity(slots, start, end):
    names = {row.workstation for row in slots if row.workstation}
    if not names:
        return []
    workstations = {row.name: row for row in frappe.get_all(
        "Workstation", {"name": ["in", sorted(names)]}, ["name", "production_capacity", "holiday_list", "total_working_hours"],
    )}
    holiday_lists = sorted({row.holiday_list for row in workstations.values() if row.holiday_list})
    holidays = {(row.parent, row.holiday_date) for row in frappe.get_all(
        "Holiday", {"parent": ["in", holiday_lists], "holiday_date": ["between", [start, end]]}, ["parent", "holiday_date"],
    )} if holiday_lists else set()
    load = Counter()
    for row in slots:
        if row.workstation not in workstations:
            continue
        begin, finish = row.from_time, row.to_time
        day = max(start, begin.date())
        while day <= min(end, finish.date()):
            opening = datetime.combine(day, time.min)
            elapsed = min(finish, opening + timedelta(days=1)) - max(begin, opening)
            if elapsed.total_seconds() > 0:
                load[(row.workstation, day)] += _number(elapsed.total_seconds()) / 60
            day += timedelta(days=1)
    return [{
        "workstation": name, "date": str(day), "scheduled_minutes": _amount(minutes),
        "capacity_minutes": _amount(
            Decimal(0) if (workstations[name].holiday_list, day) in holidays
            else _number(workstations[name].total_working_hours) * 60 * max(1, workstations[name].production_capacity or 1)
        ),
    } for (name, day), minutes in sorted(load.items())]
