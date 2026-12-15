"""Fixture-only, read-only prototype for fresh assigned-warehouse picks."""

import re
from decimal import Decimal, InvalidOperation

from smartstock.fixture_data import COMPANY_A

SITE = r"fixture-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?-a\.smartstock\.localhost"
FLAG = "smartstock_assigned_pick_preview"


def _eligible_site(site, allow_tests, enabled):
    return (re.fullmatch(SITE, site or "") is not None and allow_tests in (1, True)
            and enabled in (1, True))



def enabled(company_id, role):
    """Advertise the prototype only to the opted-in fixture's warehouse employees."""
    import frappe

    return (company_id == COMPANY_A and role == "Warehouse Employee"
            and _eligible_site(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get(FLAG)))


def _project(sources, locations, products):
    """Reject the entire preview if any line is outside scope or not supported."""
    if not sources or len(sources) > 100:
        raise ValueError("Unexpected reserved line count.")
    visible, parents = [], set()
    for source in sources:
        location = locations.get(source.warehouse)
        product = products.get(source.item_code)
        try:
            qty = Decimal(str(source.reserved_qty))
        except InvalidOperation:
            raise ValueError("Unexpected native reserved quantity.") from None
        if (not location or not location.warehouse or not product or not qty.is_finite()
                or qty <= 0 or qty != qty.to_integral_value()):
            raise ValueError("Unexpected reserved line.")
        parents.add(location.warehouse)
        # The phone shows shelf codes only; the same code may exist in a different warehouse.
        if len(parents) != 1:
            raise ValueError("The phone preview requires one parent warehouse.")
        visible.append({"sku": product.sku, "shelf": location.location_code, "quantity": int(qty)})
    return visible


def preview(company_id, order_id):
    """Return only SKU, shelf code and quantity for an assigned fresh fixture pick."""
    import frappe
    from smartstock.access import AccessError, public_uuid, require_company_access
    from smartstock.orders import require_marketplace_clearance

    if (not _eligible_site(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get(FLAG))
            or company_id != COMPANY_A):
        raise AccessError("permission_denied", 403, "Assigned pick preview is not enabled.")
    company = require_company_access(company_id)
    db = frappe.db
    if db.get_value("SmartStock Company", {"name": company_id, "active": 1}, "company",
                    for_update=True) != company.erpnext_company:
        raise AccessError("permission_denied", 403, "Assigned pick preview is not enabled.")
    if db.get_value("SmartStock Company Membership", {"name": company.membership, "company": company_id,
                                                       "user": company.actor, "active": 1},
                    "role", for_update=True) != "Warehouse Employee":
        raise AccessError("permission_denied", 403, "Assigned pick preview is not enabled.")

    def unavailable():
        return AccessError("not_found", 404, "No assigned fresh pick was found.")

    order = db.get_value("SmartStock Order", {"name": public_uuid(order_id, "order_id"), "company": company_id,
                                              "status": "confirmed"},
                         ["name", "company", "sales_order", "dedupe_key", "marketplace_hold"], as_dict=True, for_update=True)
    if not order or not order.sales_order or not db.exists(
        "Sales Order", {"name": order.sales_order, "company": company.erpnext_company, "docstatus": 1}
    ):
        raise unavailable()
    try:
        require_marketplace_clearance(order)
    except AccessError:
        raise unavailable() from None

    assignment = frappe.qb.DocType("SmartStock Warehouse Assignment")
    assigned = {row.warehouse for row in frappe.qb.from_(assignment).select(assignment.warehouse)
                .where(assignment.membership == company.membership).for_update().run(as_dict=True)}
    if not assigned:
        raise unavailable()

    reservation = frappe.qb.DocType("Stock Reservation Entry")
    rows = frappe.qb.from_(reservation).select(reservation.warehouse, reservation.item_code, reservation.reserved_qty,
                                              reservation.company).where(
        (reservation.voucher_type == "Sales Order") & (reservation.voucher_no == order.sales_order)
        & (reservation.docstatus == 1)
    ).orderby(reservation.name).limit(101).for_update().run(as_dict=True)
    if not rows or len(rows) > 100 or any(row.company != company.erpnext_company for row in rows):
        raise unavailable()

    locations, products = {}, {}
    for leaf in {row.warehouse for row in rows}:
        location = db.get_value("SmartStock Location", {"erpnext_warehouse": leaf, "active": 1},
                                ["warehouse", "location_code"], as_dict=True, for_update=True)
        if not location or location.warehouse not in assigned:
            raise unavailable()
        parent = db.get_value("SmartStock Warehouse", {"name": location.warehouse, "company": company_id, "active": 1},
                              "warehouse", for_update=True)
        if not parent or db.get_value("Warehouse", {"name": leaf, "company": company.erpnext_company,
                                                     "disabled": 0, "is_group": 0},
                                      "parent_warehouse", for_update=True) != parent:
            raise unavailable()
        locations[leaf] = location
    for item in {row.item_code for row in rows}:
        product = db.get_value("SmartStock Company Product", {"company": company_id, "item": item, "active": 1},
                               ["sku"], as_dict=True, for_update=True)
        if not product:
            raise unavailable()
        products[item] = product

    try:
        lines = _project(rows, locations, products)
    except ValueError:
        raise unavailable() from None
    return {"order_id": order.name, "lines": lines}
