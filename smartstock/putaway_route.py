"""Read-only, default-off route check for prospective supplier put-away."""

from dataclasses import dataclass

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.receiving import ReceivingAccess, authorize_receiving

ROUTE_PROFILE = "smartstock_incoming_hold_rehearsal"


@dataclass(frozen=True)
class PutAwayRoute:
    access: ReceivingAccess
    incoming_hold: str
    location_id: str
    shelf: str


def _unavailable():
    return AccessError("putaway_route_unavailable", 409, "The incoming hold and shelf could not be verified.")


def _native_warehouse(name, company):
    row = frappe.db.get_value(
        "Warehouse", {"name": name, "company": company},
        ["name", "warehouse_name", "parent_warehouse", "disabled", "is_group"], as_dict=True,
    )
    if not row or row.name != name or row.disabled != 0:
        raise _unavailable()
    return row


def resolve_putaway_route(company_id, warehouse_id, product_id, location_id, *, profile_key=ROUTE_PROFILE) -> PutAwayRoute:
    """Resolve the selected product and shelf to an isolated hold in the same assigned warehouse.

    The hold name comes only from site configuration, not from the request.
    A future write must revalidate this scope under lock before stock changes.
    """
    access = authorize_receiving(company_id, warehouse_id, product_id)
    location_id = public_uuid(location_id, "location_id")
    profile = frappe.conf.get(profile_key)
    company_profile = profile.get(access.company_id) if isinstance(profile, dict) else None
    hold = company_profile.get(access.warehouse_id) if isinstance(company_profile, dict) else None
    if not isinstance(hold, str) or not hold or hold.strip() != hold:
        raise _unavailable()

    location = frappe.db.get_value(
        "SmartStock Location", {"name": location_id, "warehouse": access.warehouse_id},
        ["name", "active", "erpnext_warehouse"], as_dict=True,
    )
    if not location or location.name != location_id or location.active != 1 or not location.erpnext_warehouse:
        raise _unavailable()
    if hold in (access.erpnext_warehouse, location.erpnext_warehouse):
        raise _unavailable()
    parent = _native_warehouse(access.erpnext_warehouse, access.erpnext_company)
    incoming = _native_warehouse(hold, access.erpnext_company)
    target = _native_warehouse(location.erpnext_warehouse, access.erpnext_company)
    if (parent.is_group != 1 or not parent.warehouse_name or incoming.is_group != 0 or target.is_group != 0
        or incoming.parent_warehouse != parent.name or target.parent_warehouse != parent.name
        or incoming.warehouse_name != f"{parent.warehouse_name} Incoming Hold"):
        raise _unavailable()
    # Reject even an inactive mapping: inventory reads can include previously mapped locations.
    if (frappe.db.exists("SmartStock Location", {"erpnext_warehouse": hold})
        or frappe.db.exists("SmartStock Warehouse", {"warehouse": hold})):
        raise _unavailable()
    return PutAwayRoute(access, hold, location.name, target.name)
