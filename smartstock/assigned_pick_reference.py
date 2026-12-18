"""Fixture-only short references to existing assigned read-only pick previews."""

import base64
import re
import secrets
import time

from smartstock.assigned_pick_preview import FLAG, _eligible_site, preview
from smartstock.fixture_data import COMPANY_A

TTL_SECONDS = 15 * 60
PREFIX = "smartstock:fixture-pick-reference:v1:"


def _normalize(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z2-7-]{13,16}", value.strip(), re.ASCII):
        return None
    compact = value.strip().replace("-", "").upper()
    return compact if len(compact) == 13 else None


def _display(compact):
    return "-".join(compact[i : i + 4] for i in range(0, len(compact), 4))


def _key(company_id, token):
    return f"{PREFIX}{company_id}:{token}"


def _fixture_enabled(frappe, company_id):
    return company_id == COMPANY_A and _eligible_site(
        frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get(FLAG))


def issuance_enabled(access):
    """Advertise the supervisor control using the same scope as issuance."""
    import frappe

    return "manage_orders" in access.capabilities and _fixture_enabled(frappe, access.company_id)


def _fixture_guard(frappe, company_id):
    from smartstock.access import AccessError

    if not _fixture_enabled(frappe, company_id):
        raise AccessError("permission_denied", 403, "Assigned pick preview is not enabled.")


def _available_record(record, company_id, now):
    return (isinstance(record, dict) and record.get("company") == company_id
            and type(record.get("expires_at")) is int and now < record["expires_at"]
            and isinstance(record.get("order_id"), str))


def issue(payload):
    """Fixture supervisor mints a short reference, not a grant of warehouse access."""
    import frappe
    from smartstock.access import AccessError, public_uuid
    from smartstock.orders import _manager, require_marketplace_clearance

    if set(payload) != {"company_id", "order_id"}:
        raise AccessError("validation_error", 400, "Provide one order reference.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    _fixture_guard(frappe, company_id)
    access = _manager(company_id)
    order_id = public_uuid(payload.get("order_id"), "order_id")
    order = frappe.db.get_value("SmartStock Order", {"name": order_id, "company": access.company_id, "status": "confirmed"},
                                ["name", "company", "sales_order", "dedupe_key", "marketplace_hold"], as_dict=True)
    if not order or not order.sales_order:
        raise AccessError("not_found", 404, "No fresh assigned pick was found.")
    require_marketplace_clearance(order)

    for _ in range(3):
        token = base64.b32encode(secrets.token_bytes(8)).decode("ascii").rstrip("=")
        key = _key(company_id, token)
        if frappe.cache.get_value(key) is None:
            frappe.cache.set_value(key, {"company": company_id, "order_id": order.name,
                                          "expires_at": int(time.time()) + TTL_SECONDS}, expires_in_sec=TTL_SECONDS)
            return {"reference": _display(token), "expires_in": TTL_SECONDS}
    raise AccessError("unavailable", 503, "A fixture reference could not be issued.")


def read(company_id, reference):
    """Resolve the short code and recheck actual assignment before showing any lines."""
    import frappe
    from smartstock.access import AccessError, public_uuid, require_company_access

    company_id = public_uuid(company_id, "company_id")
    _fixture_guard(frappe, company_id)
    access = require_company_access(company_id)
    role = frappe.db.get_value("SmartStock Company Membership", {"name": access.membership, "company": company_id,
                                                                  "user": access.actor, "active": 1}, "role")
    if role != "Warehouse Employee":
        raise AccessError("permission_denied", 403, "Assigned pick preview is not enabled.")

    def unavailable():
        return AccessError("not_found", 404, "No fresh assigned pick was found.")

    token = _normalize(reference)
    if not token:
        raise unavailable()
    cached = frappe.cache.get_value(_key(company_id, token))
    if not _available_record(cached, company_id, int(time.time())):
        raise unavailable()
    try:
        data = preview(company_id, cached["order_id"])
    except AccessError as error:
        if error.status == 404 and error.code == "not_found":
            raise unavailable() from None
        raise
    return {"reference": _display(token), "lines": data["lines"]}
