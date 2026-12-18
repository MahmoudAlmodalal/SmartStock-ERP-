"""Warehouse-scoped receiving. Every write locks the row and checks its revision."""

import hashlib
import json

import frappe

from smartstock import receipts
from smartstock.access import AccessError, MEMBERSHIP, public_uuid, require_company_access
from smartstock.approval_policy import RECEIVING_ROLES
from smartstock.members import _record_audit
from smartstock.receipt_rules import canonical_request
from smartstock.receiving import authorize_receiving

LINE = "SmartStock Receiving Line"
ASSIGN = "SmartStock Warehouse Assignment"
WAREHOUSE = "SmartStock Warehouse"


def _require(condition):
    if not condition:
        raise AccessError("permission_denied", 403, "Receiving access required.")


def _assignment(access, warehouse, user):
    member = frappe.db.get_value(
        MEMBERSHIP, {"company": access.company_id, "user": user, "active": 1},
        ["name", "role", "can_receive"], as_dict=True,
    )
    # Receiver/supervisor/manager roles carry receive_stock inherently;
    # legacy roles still need the explicit can_receive grant.
    _require(member and member.role in RECEIVING_ROLES and (
        member.can_receive or member.role in ("Receiver", "Warehouse Supervisor", "Branch Manager")))
    _require(frappe.db.get_value("User", user, "enabled"))
    assignment = frappe.db.get_value(
        ASSIGN, {"membership": member.name, "warehouse": warehouse},
        ["name", "receiving_supervisor"], as_dict=True,
    )
    _require(assignment)
    return member, assignment


def _scope(access, warehouse):
    public_uuid(warehouse, "warehouse")
    _require("receive_stock" in access.capabilities)
    wh = frappe.db.get_value(WAREHOUSE, {"name": warehouse, "company": access.company_id, "active": 1}, "warehouse")
    _require(wh and frappe.db.get_value("Warehouse", wh, "disabled") == 0)
    return _assignment(access, warehouse, access.actor)[1]


def supervisors(company_id, user, warehouse=None, enabled=None):
    access = require_company_access(company_id)
    owner = "manage_memberships" in access.capabilities
    _require(owner or "manage_non_owner_memberships" in access.capabilities)
    member = frappe.db.get_value(MEMBERSHIP, {"company": access.company_id, "user": user, "active": 1},
                                 ["name", "role", "can_receive"], as_dict=True)
    _require(member and (owner or (member.role != "Owner" and user != access.actor)))
    if warehouse:
        public_uuid(warehouse, "warehouse")
        _require(frappe.db.exists(WAREHOUSE, {"name": warehouse, "company": access.company_id, "active": 1}))
        row = frappe.db.get_value(ASSIGN, {"membership": member.name, "warehouse": warehouse},
                                  ["name", "receiving_supervisor"], as_dict=True, for_update=True)
        _require(row and enabled in (0, 1))
        if enabled:
            _assignment(access, warehouse, user)
        frappe.db.set_value(ASSIGN, row.name, "receiving_supervisor", enabled)
        _record_audit(access.company_id, member.name, user, access.actor, "receiving_supervisor",
                      {"warehouse": warehouse, "enabled": row.receiving_supervisor},
                      {"warehouse": warehouse, "enabled": enabled})
    assignments = frappe.get_all(ASSIGN, {"membership": member.name}, ["warehouse", "receiving_supervisor"])
    result = []
    for row in assignments:
        label = frappe.db.get_value(WAREHOUSE, {"name": row.warehouse, "company": access.company_id, "active": 1}, "warehouse")
        if label:
            result.append({"warehouse": row.warehouse, "label": label, "enabled": bool(row.receiving_supervisor)})
    return {"assignments": result}


def _public(row, supervisor):
    request = json.loads(row.payload)
    return {
        "id": row.name, "revision": row.revision, "assignee": row.assignee,
        "request": request, "result": json.loads(row.result) if row.get("result") else None,
        "history": json.loads(row.history) if supervisor else [],
    }


def read(company_id, warehouse, delivery):
    access = require_company_access(company_id)
    assignment = _scope(access, warehouse)
    filters = {"company": access.company_id, "warehouse": warehouse, "delivery": public_uuid(delivery, "delivery")}
    rows = frappe.get_all(LINE, filters, ["name", "revision", "assignee", "payload", "result", "history"],
                          order_by="creation asc, name asc")
    return {"supervisor": bool(assignment.receiving_supervisor),
            "lines": [_public(row, assignment.receiving_supervisor) for row in rows]}


RESERVATION = "SmartStock Serial Reservation"


def _reserve(request):
    # ERPNext serials are site-wide. Replacing the set and saving the line share a transaction.
    reference = request["operation_ref"]
    frappe.db.delete(RESERVATION, {"operation_ref": reference})
    for serial in request.get("serial_numbers", []):
        if frappe.db.exists("Serial No", serial):
            raise AccessError("validation_error", 400, "Serial unavailable.")
        digest = hashlib.sha256(serial.casefold().encode()).hexdigest()
        try:
            frappe.get_doc({"doctype": RESERVATION, "operation_ref": reference,
                            "serial_key": digest}).insert(ignore_permissions=True)
        except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
            raise AccessError("idempotency_conflict", 409, "Serial unavailable.") from None


def _notify(row):
    # A notice carries no line data. Clients must reauthorize before loading the change.
    members = frappe.get_all(ASSIGN, {"warehouse": row.warehouse}, pluck="membership")
    if not members:
        return
    recipients = frappe.get_all(MEMBERSHIP, {
        "company": row.company, "name": ["in", members], "active": 1, "can_receive": 1,
        "role": ["in", sorted(RECEIVING_ROLES)],
    }, pluck="user")
    for user in set(recipients):
        if user:
            frappe.publish_realtime("smartstock_delivery_changed", {"delivery": row.delivery},
                                    user=user, after_commit=True)


def submit(body):
    """Run at the HTTP transaction boundary. Retry only a rolled-back database race."""
    for attempt in range(3):
        try:
            return change(body)
        except frappe.QueryDeadlockError:
            frappe.db.rollback()
            if attempt == 2:
                raise AccessError("idempotency_conflict", 409, "Refresh the delivery.") from None


def change(body):
    access = require_company_access(body.get("company_id"))
    warehouse = public_uuid(body.get("warehouse"), "warehouse")
    delivery = public_uuid(body.get("delivery"), "delivery")
    assignment = _scope(access, warehouse)
    if "expected_actor" in body:
        _require(body["expected_actor"] == access.actor)
    action = body.get("action")
    creating = action == "add"
    if creating:
        row = frappe.new_doc(LINE)
        row.update({"company": access.company_id, "warehouse": warehouse, "delivery": delivery,
                    "assignee": access.actor, "revision": 0, "history": "[]"})
    else:
        name = public_uuid(body.get("id"), "id")
        _require(frappe.db.get_value(LINE, {"name": name, "company": access.company_id,
                                            "warehouse": warehouse, "delivery": delivery}, "name", for_update=True))
        row = frappe.get_doc(LINE, name, for_update=True)
        _require(row.assignee == access.actor or (action == "transfer" and assignment.receiving_supervisor))
        if row.result and action == "confirm":
            return _public(row, assignment.receiving_supervisor)
        if row.result or row.revision != body.get("revision"):
            raise AccessError("idempotency_conflict", 409, "Refresh the delivery.")
    reason = ""
    previous = row.assignee
    if action in ("add", "edit"):
        if not isinstance(body.get("request"), dict):
            raise AccessError("validation_error", 400, "Expected a receiving line.")
        request = dict(body["request"])
        reference = public_uuid(body.get("reference"), "reference") if creating else row.operation_ref
        request.update(company_id=access.company_id, warehouse_id=warehouse, operation_ref=reference)
        request = canonical_request(request)
        authorize_receiving(access.company_id, warehouse, request["product_id"])
        receipts._location(request["location_id"], warehouse)
        if creating:
            prior = frappe.db.get_value(LINE, {"operation_ref": reference}, "name", for_update=True)
            if prior:
                saved = frappe.get_doc(LINE, prior, for_update=True)
                if (saved.company == access.company_id and saved.delivery == delivery
                        and saved.assignee == access.actor and json.loads(saved.payload) == request):
                    return _public(saved, assignment.receiving_supervisor)
                raise AccessError("idempotency_conflict", 409, "Reference already used.")
        if frappe.db.exists(receipts.RECEIPT, {"company": access.company_id, "operation_ref": reference}):
            raise AccessError("idempotency_conflict", 409, "Reference already used.")
        if request.get("serial_numbers"):
            item_code = frappe.db.get_value(receipts.PRODUCT, request["product_id"], "item")
            if not frappe.db.get_value("Item", item_code, "has_serial_no"):
                raise AccessError("validation_error", 400, "Serial tracking is disabled.")
        _reserve(request)
        row.operation_ref = reference
        row.payload = json.dumps(request)
    elif action == "transfer":
        target = body.get("target")
        _require(isinstance(target, str) and target and target != previous)
        _assignment(access, warehouse, target)
        reason = str(body.get("reason") or "").strip()[:250]
        _require(previous == access.actor or reason)
        row.assignee = target
    elif action == "confirm":
        _, result = receipts.post_receipt(json.loads(row.payload), receiving_line=row.name)
        row.result = json.dumps(result)
        frappe.db.delete(RESERVATION, {"operation_ref": row.operation_ref})
    else:
        raise AccessError("validation_error", 400, "Unknown action.")
    history = json.loads(row.history)
    history.append({"action": action, "actor": access.actor, "previous": previous,
                    "target": row.assignee, "reason": reason, "time": str(frappe.utils.now()),
                    "quantity": json.loads(row.payload)["quantity"]})
    row.history = json.dumps(history)
    row.revision += 1
    if creating:
        try:
            row.insert(ignore_permissions=True)
        except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
            raise AccessError("idempotency_conflict", 409, "Refresh the delivery.") from None
    else:
        row.save(ignore_permissions=True)
    _notify(row)
    return _public(row, assignment.receiving_supervisor)


def draft_key(company_id, warehouse):
    """Derive a key only after rechecking the current receiver and assignment."""
    import base64
    import hmac
    from frappe.utils.password import get_encryption_key

    access = require_company_access(company_id)
    assignment = _scope(access, public_uuid(warehouse, "warehouse"))
    context = json.dumps(["smartstock-draft-v1", frappe.local.site, access.company_id, access.membership,
                          access.actor, assignment.name, warehouse], separators=(",", ":")).encode()
    key = hmac.digest(get_encryption_key().encode(), context, "sha256")
    return {"key": base64.b64encode(key).decode(), "partition": hashlib.sha256(context).hexdigest()}
