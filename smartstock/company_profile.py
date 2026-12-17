"""Company profile: legal name, contact email and address, edited by owners and administrators."""

import re
from typing import Any

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.settings import MAX_LIMIT

FIELDS = {"legal_name": 140, "contact_email": 140, "address": 500}
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")


def _manager(company_id: str):
    access = require_company_access(company_id)
    if "manage_company_profile" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Profile changes are not allowed.")
    return access


def _profile(company_id: str) -> dict[str, Any]:
    row = frappe.db.get_value(COMPANY, company_id, ["company", "notify_dispatch", "max_line_quantity", *FIELDS], as_dict=True)
    return {"company_id": company_id, "name": row.company, "notify_dispatch": bool(row.notify_dispatch), "max_line_quantity": int(row.max_line_quantity or 0), **{f: row[f] or "" for f in FIELDS}}


def get_company_profile(company_id: str) -> dict[str, Any]:
    return _profile(_manager(company_id).company_id)


def update_company_profile(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", *FIELDS, "notify_dispatch", "max_line_quantity"})
    if unknown:
        raise AccessError("validation_error", 400, "Invalid request.", {unknown[0]: "Not accepted."})
    company_id = public_uuid(payload.get("company_id"), "company_id")
    changes: dict[str, Any] = {}
    for field, limit in FIELDS.items():
        if field in payload:
            value = payload[field]
            if not isinstance(value, str) or len(value.strip()) > limit:
                raise AccessError("validation_error", 400, "Invalid request.", {field: f"Use up to {limit} characters."})
            value = value.strip()
            if field == "contact_email" and value and not EMAIL.match(value):
                raise AccessError("validation_error", 400, "Invalid request.", {field: "Enter an email address."})
            changes[field] = value
    if "notify_dispatch" in payload:
        flag = payload["notify_dispatch"]
        if not isinstance(flag, bool):
            raise AccessError("validation_error", 400, "Invalid request.", {"notify_dispatch": "Send true or false."})
        changes["notify_dispatch"] = int(flag)
    if "max_line_quantity" in payload:
        quantity = payload["max_line_quantity"]
        if type(quantity) is not int or not 0 <= quantity <= MAX_LIMIT:
            raise AccessError("validation_error", 400, "Invalid request.",
                              {"max_line_quantity": f"Send a whole number from 0 to {MAX_LIMIT}."})
        changes["max_line_quantity"] = quantity
    if not changes:
        raise AccessError("validation_error", 400, "Invalid request.", {"legal_name": "Send a change."})
    access = _manager(company_id)
    # Profile saves take turns per company. The access check above is not repeated under
    # the lock, so a revocation committed in the last instant may not be seen.
    frappe.db.get_value(COMPANY, company_id, "name", for_update=True)
    before = _profile(company_id)
    frappe.db.set_value(COMPANY, company_id, dict(changes))
    after = _profile(company_id)
    profile_fields = [key for key in changes if key in FIELDS]
    if profile_fields:
        _record_audit(company_id, company_id, "company profile", access.actor, "profile",
                      {key: before[key] for key in profile_fields}, {key: after[key] for key in profile_fields})
    # Keep established audit categories, in the same transaction as the profile.
    for field, label, action in (("notify_dispatch", "notifications", "notifications"),
                                 ("max_line_quantity", "settings", "order_limit")):
        if field in changes and before[field] != after[field]:
            _record_audit(company_id, company_id, label, access.actor, action,
                          {field: before[field]}, {field: after[field]})
    return after
