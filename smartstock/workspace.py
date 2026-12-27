"""Revisioned workspace settings, personal drafts and daily backlog measurements."""
import json
from datetime import UTC, datetime

import frappe

from smartstock.access import AccessError, COMPANY, require_company_access
from smartstock.operations_report import ORDER, WAITING, SUPPLIER_ORDER, _access

PREF = "SmartStock Workspace Preference"
SNAP = "SmartStock Metric Snapshot"
ADMIN = {"manage_memberships", "manage_non_owner_memberships"}
LAYOUTS = {f"{kind}-{tab}" for kind in ("personal", "template")
           for tab in ("overview", "inventory", "sales", "finance")}
CAPS = {"catalog-table": "manage_catalog", "movements-table": "view_stock", "repair": "manage_orders", "quote": "manage_orders", "product": "manage_catalog", "purchase": "manage_catalog",
        "finance": "manage_invoices", "alerts": "view_stock", "stock": "view_stock"}


def preference(company_id, category, change=None):
    access = require_company_access(company_id)
    if not isinstance(category, str) or (
        category not in LAYOUTS and CAPS.get(category) not in access.capabilities
    ):
        raise AccessError("permission_denied", 403, "Unavailable workspace.")
    shared = category.startswith("template-")
    if shared and change is not None and not ADMIN.intersection(access.capabilities):
        raise AccessError("permission_denied", 403, "Administration required.")
    member = "shared" if shared or category == "repair" else access.membership
    key = f"{access.company_id}:{member}:{category}"
    filters = {"company": access.company_id, "membership": member, "category": category, "preference_key": key}
    row = frappe.db.get_value(PREF, filters, ["name", "revision", "payload", "modified"],
                              as_dict=True, for_update=change is not None)
    if change is not None:
        value = change.get("value")
        if not isinstance(value, dict) or len(json.dumps(value)) > 60000:
            raise AccessError("validation_error", 400, "Invalid preference.")
        if category in LAYOUTS:
            if set(value) - {"hidden", "order", "wide"} or any(
                not isinstance(ids, list) or len(ids) > 16 or any(
                    i not in ("reportOpenOrders", "reportOpenPurchases", "reportStockValue",
                              "statAvailable", "statOnHand", "statReserved", "statShelves") for i in ids)
                for ids in value.values()
            ):
                raise AccessError("validation_error", 400, "Invalid widgets.")
        revision = row.revision if row else 0
        if change.get("revision") != revision:
            raise AccessError("idempotency_conflict", 409, "Workspace changed.")
        data = {"revision": revision + 1, "payload": json.dumps(value)}
        if row:
            frappe.db.set_value(PREF, row.name, data)
        else:
            try:
                frappe.get_doc({"doctype": PREF, **filters, **data}).insert(ignore_permissions=True)
            except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
                raise AccessError("idempotency_conflict", 409, "Workspace changed.") from None
        return {"value": value, "revision": revision + 1}
    return {"value": json.loads(row.payload), "revision": row.revision} if row else {"value": {}, "revision": 0}


def snapshot():
    day = frappe.utils.today()
    for company in frappe.get_all(COMPANY, {"active": 1}, pluck="name"):
        key = f"{company}:{day}:v1"
        if frappe.db.exists(SNAP, {"snapshot_key": key}):
            continue
        data = {"captured": datetime.now(UTC).isoformat(),
                "orders": frappe.db.count(ORDER, {"company": company, "status": ["in", list(WAITING)]}),
                "purchases": frappe.db.count(SUPPLIER_ORDER, {"company": company, "status": ["in", ["draft", "partial"]]})}
        frappe.get_doc({"doctype": SNAP, "company": company, "day": day, "snapshot_key": key,
                        "payload": json.dumps(data)}).insert(ignore_permissions=True)


def backlog(company_id):
    access = _access(company_id)
    rows = frappe.get_all(SNAP, {"company": access.company_id, "payload": ["is", "set"]}, ["day", "payload"],
                          order_by="day desc", limit_page_length=90)
    return {"company_id": access.company_id,
            "days": [{"day": str(row.day), **json.loads(row.payload)} for row in rows]}
