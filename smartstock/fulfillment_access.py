"""Explicit warehouse grants for order work, without access to the sales workspace."""

from collections import Counter

import frappe

from smartstock.access import (
    COMPANY,
    FULFILLMENT_GRANTS,
    AccessError,
    _require_company_access,
    require_company_access,
)


def _denied():
    return AccessError("permission_denied", 403, "This order action is not assigned to you.")


def operator(company_id, action=None):
    """Writes serialize with membership changes and re-read the grant under that lock."""
    access = require_company_access(company_id)
    grants = (action,) if action else FULFILLMENT_GRANTS
    if not {"manage_orders", *grants}.intersection(access.capabilities):
        raise _denied()
    if action:
        frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
        access = _require_company_access(access.actor, access.company_id, for_update=True)
        if not {"manage_orders", action}.intersection(access.capabilities):
            raise _denied()
    return access


def _assigned_shelves(access, sources):
    assignment = frappe.qb.DocType("SmartStock Warehouse Assignment")
    warehouse = frappe.qb.DocType("SmartStock Warehouse")
    location = frappe.qb.DocType("SmartStock Location")
    rows = (
        frappe.qb.from_(assignment)
        .join(warehouse).on(warehouse.name == assignment.warehouse)
        .join(location).on(location.warehouse == warehouse.name)
        .where((assignment.membership == access.membership) & (warehouse.company == access.company_id)
               & (warehouse.active == 1) & (location.active == 1)
               & location.erpnext_warehouse.isin(sorted(sources)))
        .select(location.erpnext_warehouse, location.name)
        .for_update()
        .run()
    )
    return dict(rows)


def check_assignment(access, order, record, reservations, staging):
    """Authorize the entire job, including shelves already moved to common staging."""
    if order.status in ("confirmed", "picking"):
        if "pick_orders" not in access.capabilities:
            raise _denied()
    elif order.status not in ("picked", "dispatched"):
        raise _denied()
    if not order.sales_order or order.company != access.company_id:
        raise _denied()

    sources = {row.warehouse for row in reservations if row.warehouse != staging}
    sources.update(row.get("shelf") for row in record)
    if not sources or not all(sources) or staging in sources:
        # A finished build staged directly has no assigned source shelf to prove.
        raise _denied()
    shelves = _assigned_shelves(access, sources)
    if sources != shelves.keys():
        raise _denied()
    for row in record:
        if shelves[row["shelf"]] != row.get("location_id"):
            raise _denied()
    if order.status == "dispatched":
        if not order.delivery_note:
            raise _denied()
        return
    staged = Counter()
    for entry in reservations:
        if entry.company != access.erpnext_company or entry.delivered_qty or entry.reserved_qty <= 0:
            raise _denied()
        if entry.warehouse == staging:
            staged[entry.item_code] += entry.reserved_qty
        elif order.status == "picked":
            raise _denied()
    picked = Counter()
    for row in record:
        picked[row["item_code"]] += row["quantity"]
    if (not reservations or staged != picked
            or sum(row.reserved_qty for row in reservations) != sum(line.quantity for line in order.lines)):
        raise _denied()
