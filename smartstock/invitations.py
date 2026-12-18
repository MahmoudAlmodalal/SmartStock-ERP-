"""Company invitations: time-limited, single-use, tied to one email address and one company."""

import hashlib
import json
import re
import secrets
from datetime import timedelta
from typing import Any

import frappe
from frappe.utils import now_datetime

from smartstock.access import (
    COMPANY,
    MEMBERSHIP,
    ROLE_CAPABILITIES,
    AccessError,
    _active_actor,
    public_uuid,
)
from smartstock.approval_policy import READ_ONLY_ROLES
from smartstock.members import AUDIT, _manager, _members

INVITATION = "SmartStock Invitation"
LIFETIME = timedelta(days=7)
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")
INVALID = AccessError("invitation_invalid", 404, "This invitation is not valid.")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _audit(company, membership, target, actor, action, before, after) -> None:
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


def create_invitation(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {"company_id", "email", "role", "can_receive"}
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise AccessError("validation_error", 400, "Invalid request.", {unknown[0]: "Not accepted."})
    company_id = public_uuid(payload.get("company_id"), "company_id")
    email = payload.get("email")
    if not isinstance(email, str) or not EMAIL.match(email.strip()):
        raise AccessError("validation_error", 400, "Invalid request.", {"email": "Enter an email address."})
    email = email.strip().lower()
    role = payload.get("role")
    if role not in ROLE_CAPABILITIES:
        raise AccessError("validation_error", 400, "Invalid request.", {"role": "Unknown role."})
    can_receive = payload.get("can_receive", 0)
    if can_receive not in (0, 1, True, False, "0", "1"):
        raise AccessError("validation_error", 400, "Invalid request.", {"can_receive": "Use 0 or 1."})

    initial, _ = _manager(company_id)
    frappe.db.get_value(COMPANY, company_id, "name", for_update=True)
    rows = _members(company_id, for_update=True)
    me = next((r for r in rows if r.user == initial.actor and r.active), None)
    if me is None or me.role not in ("Owner", "Administrator"):
        raise AccessError("permission_denied", 403, "Invitations are not allowed.")
    if role == "Owner" and me.role != "Owner":
        raise AccessError("permission_denied", 403, "Only an owner can invite an owner.")
    if any(r.user.lower() == email and r.active for r in rows):
        raise AccessError("already_member", 409, "This person is already a member.")

    # A new invitation replaces an earlier pending one for the same address.
    for old in frappe.get_all(INVITATION, {"company": company_id, "email": email, "status": "pending"}, pluck="name"):
        frappe.db.set_value(INVITATION, old, "status", "revoked")

    token = secrets.token_urlsafe(32)
    expires = now_datetime() + LIFETIME
    invitation = frappe.get_doc(
        {
            "doctype": INVITATION,
            "company": company_id,
            "email": email,
            "role": role,
            "can_receive": int(can_receive) if role not in READ_ONLY_ROLES else 0,
            "status": "pending",
            "expires_at": expires,
            "token_hash": _hash(token),
            "invited_by": initial.actor,
        }
    ).insert(ignore_permissions=True)
    _audit(company_id, invitation.name, email, initial.actor, "invite", {}, {"role": role})
    path = f"/smartstock#/invite/{token}"
    return {
        "invitation_id": invitation.name,
        "email": email,
        "role": role,
        "expires_at": str(expires),
        # The only time the link is shown. Only its hash is stored.
        "accept_path": path,
    }


def list_invitations(company_id: str) -> dict[str, Any]:
    access, _ = _manager(company_id)
    rows = frappe.get_all(
        INVITATION,
        {"company": access.company_id, "status": "pending", "expires_at": [">", now_datetime()]},
        ["name", "email", "role", "can_receive", "expires_at"],
        order_by="creation desc",
    )
    return {
        "invitations": [
            {
                "invitation_id": r.name,
                "email": r.email,
                "role": r.role,
                "can_receive": bool(r.can_receive),
                "expires_at": str(r.expires_at),
            }
            for r in rows
        ]
    }


def revoke_invitation(payload: dict[str, Any]) -> dict[str, Any]:
    company_id = public_uuid(payload.get("company_id"), "company_id")
    invitation_id = payload.get("invitation_id")
    if not isinstance(invitation_id, str) or not invitation_id:
        raise AccessError("validation_error", 400, "Invalid request.", {"invitation_id": "Required."})
    initial, _ = _manager(company_id)
    row = frappe.db.get_value(
        INVITATION, {"name": invitation_id, "company": company_id}, ["name", "email", "role", "status"],
        as_dict=True, for_update=True,
    )
    if row is None:
        raise AccessError("invitation_not_found", 404, "The invitation was not found.")
    if row.role == "Owner" and "manage_memberships" not in initial.capabilities:
        raise AccessError("permission_denied", 403, "Only an owner can revoke an owner invitation.")
    if row.status == "pending":
        frappe.db.set_value(INVITATION, row.name, "status", "revoked")
        _audit(company_id, row.name, row.email, initial.actor, "revoke_invite", {"status": "pending"}, {"status": "revoked"})
    return {"invitation_id": row.name, "status": "revoked" if row.status == "pending" else row.status}


def accept_invitation(payload: dict[str, Any]) -> dict[str, Any]:
    token = payload.get("token")
    if not isinstance(token, str) or not 20 <= len(token) <= 100:
        raise INVALID
    user = _active_actor()["login"]
    row = frappe.db.get_value(
        INVITATION,
        {"token_hash": _hash(token)},
        ["name", "company", "email", "role", "can_receive", "status", "expires_at", "invited_by"],
        as_dict=True,
        for_update=True,
    )
    # One answer for unknown, used, revoked, expired and someone else's invitation.
    if (
        row is None
        or row.status != "pending"
        or row.expires_at <= now_datetime()
        or row.email.lower() != user.lower()
    ):
        raise INVALID
    frappe.db.get_value(COMPANY, row.company, "name", for_update=True)
    company = frappe.db.get_value(COMPANY, row.company, "active")
    if company != 1:
        raise AccessError("company_inactive", 403, "The selected company is inactive.")
    members = _members(row.company, for_update=True)
    # The inviter must still hold the right to invite for this role, or the invitation is void.
    inviter = next((m for m in members if m.user == row.invited_by and m.active and m.enabled), None)
    if inviter is None or inviter.role not in ("Owner", "Administrator") or (
        row.role == "Owner" and inviter.role != "Owner"
    ):
        raise INVALID
    existing = next((m for m in members if m.user == user), None)
    after = {"role": row.role, "active": 1, "can_receive": int(row.can_receive)}
    if existing is not None and existing.active:
        raise AccessError("already_member", 409, "This person is already a member.")
    if existing is not None:
        before = {k: existing[k] for k in ("role", "active", "can_receive")}
        frappe.db.set_value(MEMBERSHIP, existing.name, after)
        membership = existing.name
    else:
        before = {}
        membership = frappe.get_doc(
            {"doctype": MEMBERSHIP, "company": row.company, "user": user, **after}
        ).insert(ignore_permissions=True).name
    frappe.db.set_value(INVITATION, row.name, {"status": "accepted", "accepted_by": user})
    _audit(row.company, membership, user, user, "accept_invite", before, after)
    return {"company_id": row.company, "role": row.role}
