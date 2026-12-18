"""Company membership administration: role and status changes with owner protection and audit."""

import json
from typing import Any

import frappe

from smartstock.access import (
    COMPANY,
    FULFILLMENT_GRANTS,
    MEMBERSHIP,
    ROLE_CAPABILITIES,
    AccessError,
    public_uuid,
    require_company_access,
)
from smartstock.approval_policy import READ_ONLY_ROLES

AUDIT = "SmartStock Membership Audit"
FLAGS = ("active", "can_receive", "configure_pc", "assemble_pc", *FULFILLMENT_GRANTS)
ALLOWED = {"company_id", "user", "role", *FLAGS}


def _manager(company_id: str):
    access = require_company_access(company_id)
    full = "manage_memberships" in access.capabilities
    if not full and "manage_non_owner_memberships" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Membership changes are not allowed.")
    return access, full


def _row(row) -> dict[str, Any]:
    return {
        "user": row.user,
        "name": row.full_name or row.user,
        "role": row.role,
        "active": bool(row.active),
        "can_receive": bool(row.can_receive),
        "enabled": bool(row.enabled),
        "configure_pc": bool(row.configure_pc), "assemble_pc": bool(row.assemble_pc),
        **{key: bool(row[key]) for key in FULFILLMENT_GRANTS},
    }


def _members(company_id: str, user: str | None = None, for_update: bool = False):
    table = frappe.qb.DocType(MEMBERSHIP)
    query = (
        frappe.qb.from_(table)
        .select(table.name, table.user, table.role, *(getattr(table, key) for key in FLAGS))
        .where(table.company == company_id)
        .orderby(table.user)
    )
    if user:
        query = query.where(table.user == user)
    if for_update:
        query = query.for_update()  # a locking read sees the latest committed rows
    rows = query.run(as_dict=True)
    users = {
        u.name: u
        for u in frappe.get_all(
            "User",
            {"name": ["in", [r.user for r in rows] or [""]]},
            ["name", "full_name", "enabled"],
        )
    }
    for r in rows:
        u = users.get(r.user)
        r.full_name = u.full_name if u else None
        # A disabled user cannot sign in, so such an owner does not count as an active owner.
        r.enabled = bool(u and u.enabled)
    return rows


def list_members(company_id: str) -> dict[str, Any]:
    access, _ = _manager(company_id)
    rows = _members(access.company_id)
    return {"members": [_row(r) for r in rows], "total": len(rows)}


def _flag(value: object, field: str) -> int:
    if value in (0, 1, True, False, "0", "1"):
        return int(value)
    raise AccessError("validation_error", 400, "Invalid request.", {field: "Use 0 or 1."})


def update_member(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - ALLOWED)
    if unknown:
        raise AccessError(
            "validation_error", 400, "Invalid request.", {unknown[0]: "Not accepted."}
        )
    company_id = public_uuid(payload.get("company_id"), "company_id")
    user = payload.get("user")
    if not isinstance(user, str) or not user:
        raise AccessError("validation_error", 400, "Invalid request.", {"user": "Required."})
    changes: dict[str, Any] = {}
    if "role" in payload:
        if payload["role"] not in ROLE_CAPABILITIES:
            raise AccessError(
                "validation_error", 400, "Invalid request.", {"role": "Unknown role."}
            )
        changes["role"] = payload["role"]
    for flag in FLAGS:
        if flag in payload:
            changes[flag] = _flag(payload[flag], flag)
    if not changes:
        raise AccessError(
            "validation_error", 400, "Invalid request.", {"role": "Send a change."}
        )

    initial, _ = _manager(company_id)
    # One change at a time per company. Everything below is read again with locking reads
    # under the lock (not from an older snapshot), so a revoked actor or a concurrent
    # owner change is seen before anything is written.
    frappe.db.get_value(COMPANY, company_id, "name", for_update=True)
    rows = _members(company_id, for_update=True)
    me = next((r for r in rows if r.user == initial.actor and r.active), None)
    if me is None or me.role not in ("Owner", "Administrator"):
        raise AccessError("permission_denied", 403, "Membership changes are not allowed.")
    full = me.role == "Owner"

    target = next((r for r in rows if r.user == user), None)
    if target is None:
        raise AccessError("member_not_found", 404, "The member was not found in this company.")
    before = {k: target[k] for k in ("role", *FLAGS)}
    after = {**before, **changes}
    if not full and "Owner" in (before["role"], after["role"]):
        raise AccessError("permission_denied", 403, "Only an owner can change owner assignments.")
    for key in FULFILLMENT_GRANTS:
        if not after["active"] or after["role"] in ("Administrator", *READ_ONLY_ROLES):
            if changes.get(key):
                raise AccessError("validation_error", 400, "Invalid request.", {key: "Choose an active operator."})
            after[key] = 0
        elif before["role"] != after["role"] and key not in changes:
            after[key] = 0

    if before["role"] == "Owner" and before["active"] and not (
        after["role"] == "Owner" and after["active"]
    ):
        others = [r for r in rows if r.user != user and r.role == "Owner" and r.active and r.enabled]
        if not others:
            raise AccessError(
                "last_owner", 409, "A company must keep at least one active owner."
            )

    if after == before:
        return _row(target)
    frappe.db.set_value(MEMBERSHIP, target.name, after, update_modified=True)
    frappe.get_doc(
        {
            "doctype": AUDIT,
            "company": company_id,
            "membership": target.name,
            "target_user": user,
            "actor": initial.actor,
            "action": "update",
            "before": json.dumps(before, sort_keys=True),
            "after": json.dumps(after, sort_keys=True),
        }
    ).insert(ignore_permissions=True)
    target.update(after)
    return _row(target)


def transfer_ownership(payload: dict[str, Any]) -> dict[str, Any]:
    """Make another active member the owner and demote the caller, in one locked step."""
    unknown = sorted(set(payload) - {"company_id", "user"})
    if unknown:
        raise AccessError("validation_error", 400, "Invalid request.", {unknown[0]: "Not accepted."})
    company_id = public_uuid(payload.get("company_id"), "company_id")
    user = payload.get("user")
    if not isinstance(user, str) or not user:
        raise AccessError("validation_error", 400, "Invalid request.", {"user": "Required."})
    initial, full = _manager(company_id)
    if not full:
        raise AccessError("permission_denied", 403, "Only an owner can transfer ownership.")
    frappe.db.get_value(COMPANY, company_id, "name", for_update=True)
    rows = _members(company_id, for_update=True)
    me = next((r for r in rows if r.user == initial.actor and r.active and r.role == "Owner"), None)
    if me is None:
        raise AccessError("permission_denied", 403, "Only an owner can transfer ownership.")
    target = next((r for r in rows if r.user == user), None)
    if target is None:
        raise AccessError("member_not_found", 404, "The member was not found in this company.")
    if target.user == me.user or not target.active or not target.enabled:
        raise AccessError("member_not_active", 409, "Choose another active member.")
    for row, role in ((target, "Owner"), (me, "Administrator")):
        before = {k: row[k] for k in ("role", *FLAGS)}
        after = {**before, "role": role, **dict.fromkeys(FULFILLMENT_GRANTS, 0)}
        frappe.db.set_value(MEMBERSHIP, row.name, after, update_modified=True)
        _record_audit(company_id, row.name, row.user, me.user, "transfer_ownership", before, after)
    return {"company_id": company_id, "owner": target.user, "previous_owner": me.user}


def _record_audit(company, membership, target, actor, action, before, after) -> None:
    frappe.get_doc(
        {
            "doctype": AUDIT,
            "company": company,
            "membership": membership,
            "target_user": target,
            "actor": actor,
            "action": action,
            "before": json.dumps(before, sort_keys=True),
            "after": json.dumps(after, sort_keys=True),
        }
    ).insert(ignore_permissions=True)
