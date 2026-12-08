"""Company settings: one approval-style rule per change, with validation and audit."""

from typing import Any

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.orders import _invalid

MAX_LIMIT = 100000


def set_order_limit(payload: dict[str, Any]) -> dict[str, Any]:
    """Owners and administrators set the maximum pieces per order line. 0 means no limit."""
    unknown = sorted(set(payload) - {"company_id", "max_line_quantity"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = require_company_access(public_uuid(payload.get("company_id"), "company_id"))
    if "manage_company_profile" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Settings changes are not allowed.")
    limit = payload.get("max_line_quantity")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0 or limit > MAX_LIMIT:
        raise _invalid("max_line_quantity", f"Send a whole number from 0 to {MAX_LIMIT}.")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    before = int(frappe.db.get_value(COMPANY, access.company_id, "max_line_quantity") or 0)
    frappe.db.set_value(COMPANY, access.company_id, "max_line_quantity", limit)
    _record_audit(access.company_id, access.company_id, "settings", access.actor, "order_limit", {"max_line_quantity": before}, {"max_line_quantity": limit})
    return {"company_id": access.company_id, "max_line_quantity": limit}
