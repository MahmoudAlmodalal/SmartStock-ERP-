"""Customer-owned device custody, repair labor, inventory use and service invoicing."""

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from re import fullmatch

import frappe
from frappe.query_builder.functions import Sum

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.catalog import PRODUCT, _rate
from smartstock.members import _record_audit
from smartstock.orders import LOCATION, WAREHOUSE, _as_erpnext, _invalid, _manager, _shelves
from smartstock.quotes import CUSTOMER
from smartstock.repair_approval_rules import ApprovedPart, RepairApproval, RepairScope, allows_charge, allows_replacement
from smartstock.receipt_rules import page_window, stock_identity

REPAIR = "SmartStock Repair"
ACTIVITY = "SmartStock Repair Activity"
APPROVAL = "SmartStock Repair Approval"
INSTALLATION = "SmartStock Repair Installation"
STEPS = {"received": "in_repair", "in_repair": "ready", "ready": "returned"}
REPAIR_FIELDS = ["name", "portal_reference", "customer", "device", "serial_number", "intake_condition", "diagnosis", "status", "sales_invoice", "billing_snapshot"]


def _fields(payload, required, extra=()):
    if unknown := sorted(set(payload) - {"company_id", *required, *extra}):
        raise _invalid(unknown[0], "Not accepted.")


def _text(value, field, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise _invalid(field, f"Enter 1 to {limit} characters.")
    return value.strip()


def _staff(company, *, lock=False):
    access = _manager(public_uuid(company, "company_id"))
    if lock:
        frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    return access


def _repair_profile(company_id):
    settings = frappe.conf.get("smartstock_repairs")
    profile = settings.get(company_id) if isinstance(settings, dict) else None
    return profile if isinstance(profile, dict) else {}


def _require_repair_posting(profile):
    if profile.get("diagnosis_only") is True:
        raise AccessError("repair_diagnosis_only", 409, "Only diagnosis is enabled; new repair part issues and invoices are disabled.")


def _repair(access, value, *, write=False):
    name = public_uuid(value, "repair_id")
    if not frappe.db.get_value(REPAIR, {"company": access.company_id, "name": name}, "name", for_update=write):
        raise AccessError("repair_not_found", 404, "The repair was not found in this company.")
    return frappe.get_doc(REPAIR, name)


def _audit(access, repair, action, after):
    _record_audit(access.company_id, repair.name, repair.name, access.actor, action, {}, after)


def intake(payload):
    _fields(payload, {"customer_id", "device", "serial_number", "intake_condition", "operation_reference"})
    access = _staff(payload.get("company_id"), lock=True)
    customer = public_uuid(payload.get("customer_id"), "customer_id")
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    fields = {
        "customer": customer, "device": _text(payload.get("device"), "device", 140),
        "serial_number": stock_identity(payload.get("serial_number"), "serial_number"),
        "intake_condition": _text(payload.get("intake_condition"), "intake_condition", 500),
    }
    if prior := frappe.db.get_value(REPAIR, {"company": access.company_id, "operation_reference": reference}, REPAIR_FIELDS, as_dict=True, for_update=True):
        if any(prior[key] != value for key, value in fields.items()):
            raise AccessError("idempotency_conflict", 409, "A different repair uses this intake reference.")
        return _view(prior)
    if not frappe.db.exists(CUSTOMER, {"company": access.company_id, "name": customer}):
        raise _invalid("customer_id", "Choose a company customer.")
    if frappe.db.exists(REPAIR, {"company": access.company_id, "serial_number": fields["serial_number"],
                                 "status": ["in", list(STEPS)]}):
        raise AccessError("repair_state", 409, "There is already an open repair for this device.")
    row = frappe.get_doc({"doctype": REPAIR, "company": access.company_id, "operation_reference": reference,
                          **fields, "status": "received"}).insert(ignore_permissions=True)
    _audit(access, row, "repair_received", {"customer": customer, "serial_number": row.serial_number})
    return _view(row)


def _view(row):
    return {"repair_id": row.name, "display_code": row.portal_reference, "customer_id": row.customer, "device": row.device, "serial_number": row.serial_number,
            "intake_condition": row.intake_condition, "diagnosis": row.diagnosis or None,
            "status": row.status, "invoice": row.sales_invoice or None}


def _approval_request(payload):
    channel = payload.get("channel")
    if channel not in ("in_person", "phone", "email", "written"):
        raise _invalid("channel", "Choose how the approval was received.")
    evidence = payload.get("evidence_reference")
    if not isinstance(evidence, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", evidence):
        raise _invalid("evidence_reference", "Enter an opaque reference, not contact details or a message.")
    received_at = payload.get("approved_at")
    if not isinstance(received_at, str) or not fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})", received_at):
        raise _invalid("approved_at", "Enter the approval time with its UTC offset.")
    try:
        approved_at = datetime.fromisoformat(received_at).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise _invalid("approved_at", "Enter a valid approval time with its UTC offset.") from None
    if approved_at > datetime.now(timezone.utc):
        raise _invalid("approved_at", "The approval time cannot be in the future.")

    gross = payload.get("max_gross")
    if not isinstance(gross, str) or not fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,6})?", gross):
        raise _invalid("max_gross", "Enter the approved nonnegative gross amount as a decimal.")
    amount = Decimal(gross)
    currency = payload.get("currency")
    if not isinstance(currency, str) or not fullmatch(r"[A-Z]{3}", currency):
        raise _invalid("currency", "Use the company currency.")
    lines = payload.get("parts")
    if not isinstance(lines, list) or len(lines) > 50:
        raise _invalid("parts", "Supply up to 50 approved products.")
    quantities = {}
    for line in lines:
        if not isinstance(line, dict) or set(line) != {"product_id", "quantity"}:
            raise _invalid("parts", "Each part must have a product and whole quantity.")
        product = public_uuid(line["product_id"], "product_id")
        quantity = line["quantity"]
        if product in quantities or type(quantity) is not int or not 1 <= quantity <= 10000:
            raise _invalid("parts", "Each product may appear once with a positive whole quantity.")
        quantities[product] = quantity
    if not quantities and amount == 0:
        raise _invalid("parts", "An approval must identify a replacement or a positive approved charge.")
    return {
        "channel": channel, "evidence_reference": evidence, "approved_at": approved_at.isoformat(),
        "currency": currency, "max_gross": format(amount.normalize(), "f"),
        "parts": [{"product_id": product, "quantity": quantity} for product, quantity in sorted(quantities.items())],
    }


def _approval_rows(scope, *, for_update):
    return frappe.db.get_values(
        APPROVAL, {"company": scope.company_id, "repair": scope.repair_id, "customer": scope.customer_id},
        ["name", "request_json"], as_dict=True, for_update=for_update,
    ) or []


def record_approval(payload):
    """Append a customer's externally documented repair approval without posting work."""
    _fields(payload, {"repair_id", "operation_reference", "channel", "approved_at",
                      "evidence_reference", "parts", "max_gross", "currency"})
    access = _staff(payload.get("company_id"), lock=True)
    repair = _repair(access, payload.get("repair_id"), write=True)
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    request = _approval_request(payload)
    snapshot = json.dumps(request, sort_keys=True, separators=(",", ":"))
    scope = {"company": access.company_id, "reference": reference}
    saved = frappe.db.get_value(APPROVAL, scope, ["name", "repair", "customer", "request_json"], as_dict=True, for_update=True)
    if saved:
        if saved.repair != repair.name or saved.customer != repair.customer or saved.request_json != snapshot:
            raise AccessError("idempotency_conflict", 409, "This repair approval reference already has different details.")
        return {"approval_id": saved.name}

    # A reloaded tab can lose its operation reference. Match a complete,
    # canonical approval for this same visit before treating it as a renewal.
    visit = RepairScope(access.company_id, repair.name, repair.customer)
    approval_history = _approval_rows(visit, for_update=True)
    existing = [row for row in approval_history if row.request_json == snapshot]
    if len(existing) == 1:
        return {"approval_id": existing[0].name}
    if len(existing) > 1:
        raise AccessError("repair_approval_chronology", 409, "Review duplicate approval records before recording a renewal.")
    if repair.status not in STEPS or repair.sales_invoice:
        raise AccessError("repair_state", 409, "Record approval for an open repair before its invoice.")
    for row in approval_history:
        try:
            previous = _approval_request(json.loads(row.request_json))
        except (AccessError, TypeError, ValueError, AttributeError):
            raise AccessError("repair_approval_chronology", 409, "Review the existing approval before recording a renewal.") from None
        if previous["approved_at"] >= request["approved_at"]:
            raise AccessError("repair_approval_chronology", 409, "A renewal needs a later approval time than the existing record.")
    if request["currency"] != frappe.get_cached_value("Company", access.erpnext_company, "default_currency"):
        raise _invalid("currency", "Use the company currency.")
    for line in request["parts"]:
        if not frappe.db.exists(PRODUCT, {"company": access.company_id, "name": line["product_id"], "active": 1}):
            raise _invalid("parts", "Choose active company products.")
    approval = frappe.get_doc({"doctype": APPROVAL, **scope, "repair": repair.name, "customer": repair.customer,
                               "request_json": snapshot}).insert(ignore_permissions=True)
    _audit(access, repair, "repair_approval_recorded", {"approval": approval.name})
    return {"approval_id": approval.name}


def _latest_approval(access, repair, *, for_update=True):
    scope = RepairScope(access.company_id, repair.name, repair.customer)
    rows = _approval_rows(scope, for_update=for_update)
    latest = None
    ambiguous = False
    for row in rows:
        try:
            request = _approval_request(json.loads(row.request_json))
        except (AccessError, TypeError, ValueError, AttributeError):
            return None, None
        timestamp = request["approved_at"]  # Canonical UTC strings have the same width.
        if latest is None or timestamp > latest[0]:
            latest = (timestamp, request, row.name)
            ambiguous = False
        elif timestamp == latest[0]:
            ambiguous = True
    if latest is None or ambiguous:
        return None, None
    _, request, approval_id = latest
    parts = tuple(ApprovedPart(part["product_id"], part["quantity"]) for part in request["parts"])
    return approval_id, RepairApproval(scope, parts, request["currency"], Decimal(request["max_gross"]))


def _approved_part_issue(access, repair, product_id, quantity):
    scope = RepairScope(access.company_id, repair.name, repair.customer)
    approval_id, approval = _latest_approval(access, repair)
    earlier = frappe.db.get_values(ACTIVITY, {"company": scope.company_id, "repair": scope.repair_id, "kind": "parts"},
                                   "request_json", as_dict=True, for_update=True) or []
    used = 0
    for row in earlier:
        try:
            saved = json.loads(row.request_json)
            if saved["product_id"] == product_id:
                already_issued = saved["quantity"]
                if type(already_issued) is not int or already_issued <= 0:
                    raise ValueError("Invalid prior issue quantity.")
                used += already_issued
        except (KeyError, TypeError, ValueError):
            raise AccessError("repair_approval_required", 409, "Review the repair's previous stock issues before continuing.") from None
    if not allows_replacement(approval, scope, product_id, quantity, used):
        raise AccessError("repair_approval_required", 409, "Record the customer's approval for this replacement and cumulative quantity.")
    return approval_id


def status_update(payload):
    _fields(payload, {"repair_id", "status"}, {"diagnosis"})
    access = _staff(payload.get("company_id"), lock=True)
    row = _repair(access, payload.get("repair_id"), write=True)
    status = payload.get("status")
    diagnosis = _text(payload["diagnosis"], "diagnosis", 1000) if "diagnosis" in payload else row.diagnosis
    if status == row.status and diagnosis == row.diagnosis:
        return _view(row)
    if STEPS.get(row.status) != status or not status or (status == "ready" and not diagnosis):
        raise AccessError("repair_state", 409, "Use the next repair status and record a diagnosis before finishing.")
    frappe.db.set_value(REPAIR, row.name, {"status": status, "diagnosis": diagnosis})
    row.reload()
    _audit(access, row, "repair_status_changed", {"status": status})
    return _view(row)


def _activity(access, repair, payload, request, values, kind):
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    scope = {"company": access.company_id, "repair": repair.name, "reference": reference}
    saved = frappe.db.get_value(ACTIVITY, scope, ["name", "request_json", "kind", "stock_entry"], as_dict=True, for_update=True)
    if saved:
        if saved.kind != kind or frappe.parse_json(saved.request_json) != request:
            raise AccessError("idempotency_conflict", 409, "A different repair activity uses this reference.")
        return saved, False
    if repair.status != "in_repair":
        raise AccessError("repair_state", 409, "Record parts and labor while the repair is in progress.")
    row = frappe.get_doc({"doctype": ACTIVITY, **scope, **values, "kind": kind,
                          "request_json": frappe.as_json(request)})
    return row, True


def record_labor(payload):
    _fields(payload, {"repair_id", "operation_reference", "minutes", "hourly_cost"})
    access = _staff(payload.get("company_id"), lock=True)
    repair = _repair(access, payload.get("repair_id"), write=True)
    minutes = payload.get("minutes")
    if type(minutes) is not int or not 1 <= minutes <= 10080:
        raise _invalid("minutes", "Enter whole minutes from 1 to 10080.")
    cost = _rate(payload.get("hourly_cost"), "hourly_cost")
    values = {"minutes": minutes, "hourly_cost": str(cost)}
    row, new = _activity(access, repair, payload, values, values, "labor")
    if new:
        row.insert(ignore_permissions=True)
        _audit(access, repair, "repair_labor_recorded", {"activity": row.name, "minutes": minutes})
    return {"activity_id": row.name}


def _issued_serial_matches(company, voucher, item, shelf, serial):
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    identity = frappe.qb.DocType("Serial and Batch Entry")
    rows = (
        frappe.qb.from_(ledger).join(identity).on(identity.parent == ledger.serial_and_batch_bundle)
        .select(identity.serial_no, identity.qty, ledger.actual_qty)
        .where((ledger.company == company) & (ledger.voucher_type == "Stock Entry") & (ledger.voucher_no == voucher)
               & (ledger.item_code == item) & (ledger.warehouse == shelf) & (ledger.is_cancelled == 0)
               & (identity.parenttype == "Serial and Batch Bundle"))
        .limit(2).run()
    )
    return len(rows) == 1 and tuple(rows[0]) == (serial, -1, -1)


def issue_part(payload):
    _fields(payload, {"repair_id", "operation_reference", "product_id", "location_id", "quantity"}, {"part_serial"})
    access = _staff(payload.get("company_id"), lock=True)
    repair = _repair(access, payload.get("repair_id"), write=True)
    product_id = public_uuid(payload.get("product_id"), "product_id")
    location_id = public_uuid(payload.get("location_id"), "location_id")
    qty = payload.get("quantity")
    if type(qty) is not int or not 1 <= qty <= 10000:
        raise _invalid("quantity", "Enter a positive whole quantity from 1 to 10000.")
    serial = stock_identity(payload["part_serial"], "part_serial") if "part_serial" in payload else None
    request = {"product_id": product_id, "location_id": location_id, "quantity": qty}
    if serial:
        request["part_serial"] = serial
    row, new = _activity(access, repair, payload, request, {}, "parts")
    if new:
        profile = _repair_profile(access.company_id)
        _require_repair_posting(profile)
        approval_id = _approved_part_issue(access, repair, product_id, qty) if serial or profile.get("require_approval") is True else None
        item = frappe.db.get_value(PRODUCT, {"name": product_id, "company": access.company_id, "active": 1}, "item")
        shelf = next((key for key, value in _shelves(access.company_id).items() if value["location_id"] == location_id), None)
        if not item or not shelf:
            raise _invalid("product_id", "Choose an active company product and shelf.")
        has_serial, has_batch = frappe.db.get_value("Item", item, ["has_serial_no", "has_batch_no"])
        if (has_serial or serial) and (not has_serial or has_batch or qty != 1 or not serial):
            raise _invalid("part_serial", "Scan one serial for a single serial-only part; batches are not supported.")
        stock = frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": item}, ["actual_qty", "reserved_stock"], as_dict=True, for_update=True)
        if not stock or qty > (stock.actual_qty or 0) - (stock.reserved_stock or 0):
            raise AccessError("repair_parts_available", 409, "The shelf does not have enough unreserved stock for this repair.")
        line = {"item_code": item, "s_warehouse": shelf, "qty": qty}
        if serial:
            from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import get_available_serial_nos_to_reserve

            available = get_available_serial_nos_to_reserve(item, shelf, False) or []
            if not any(unit[0] == serial for unit in available):
                raise _invalid("part_serial", "The scanned part is not available on this shelf or is reserved.")
            line.update({"serial_no": serial, "use_serial_batch_fields": 1})
        frappe.db.savepoint("smartstock_repair_issue")
        try:
            with _as_erpnext():
                entry = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Issue", "company": access.erpnext_company,
                                        "remarks": f"SmartStock repair {repair.name} by {access.actor}", "items": [line]})
                entry.flags.ignore_permissions = True
                entry.insert()
                entry.submit()
            if serial and not _issued_serial_matches(access.erpnext_company, entry.name, item, shelf, serial):
                raise AccessError("repair_parts_available", 409, "ERPNext did not post the exact scanned serial.")
            row.stock_entry = entry.name
            row.insert(ignore_permissions=True)
            evidence = {"activity": row.name, "stock_entry": entry.name}
            if approval_id:
                evidence["approval"] = approval_id
            if serial:
                evidence["part_serial"] = serial
            _audit(access, repair, "repair_part_used", evidence)
        except Exception:
            frappe.db.rollback(save_point="smartstock_repair_issue")
            raise
    stored = frappe.parse_json(row.request_json)
    return {"activity_id": row.name, "stock_entry": row.stock_entry, **({"part_serial": stored["part_serial"]} if stored.get("part_serial") else {})}


def _costs(access, repair):
    activities = frappe.get_all(ACTIVITY, {"company": access.company_id, "repair": repair.name},
                               ["name", "kind", "request_json", "stock_entry", "minutes", "hourly_cost"], order_by="creation asc, name asc")
    entries = [row.stock_entry for row in activities if row.stock_entry]
    parts = Decimal(0)
    if entries:
        ledger = frappe.qb.DocType("Stock Ledger Entry")
        total = (frappe.qb.from_(ledger).select(Sum(ledger.stock_value_difference))
                 .where((ledger.company == access.erpnext_company) & (ledger.is_cancelled == 0)
                        & (ledger.voucher_type == "Stock Entry") & ledger.voucher_no.isin(entries)).run())[0][0]
        parts = -Decimal(str(total or 0))
    labor = sum((Decimal(row.minutes) * Decimal(str(row.hourly_cost)) / 60 for row in activities if row.kind == "labor"), Decimal(0))
    return {"parts_cost": str(parts.quantize(Decimal("0.01"))), "labor_cost": str(labor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "currency": frappe.get_cached_value("Company", access.erpnext_company, "default_currency"),
            "activities": [{"activity_id": row.name, "kind": row.kind, "stock_entry": row.stock_entry, **frappe.parse_json(row.request_json)}
                           for row in activities]}


def list_repairs(company_id, page=None, serial_number=None, search=None):
    access = _staff(company_id)
    page, size, offset = page_window(page, None)
    filters = {"company": access.company_id}
    if serial_number is not None and serial_number != "":
        filters["serial_number"] = stock_identity(serial_number, "serial_number")
    pattern = "%" + str(search or "").strip()[:140] + "%"
    matches = {field: ["like", pattern] for field in ("portal_reference", "device", "serial_number", "status", "sales_invoice")}
    if search:
        customers = frappe.get_all(CUSTOMER, {"company": access.company_id, "display_name": ["like", pattern]}, pluck="name")
        if customers:
            matches["customer"] = ["in", customers]
    rows = frappe.get_all(REPAIR, filters, REPAIR_FIELDS, order_by="creation desc, name desc",
                          or_filters=matches if search else None, limit_start=offset, limit_page_length=size+1)
    return {"repairs": [_view(row) for row in rows[:size]], "page": page, "has_more": len(rows)>size,
            "diagnosis_only": _repair_profile(access.company_id).get("diagnosis_only") is True}


def device_trace_summary(access, serial):
    """Return only recent custody milestones, not customer records or proof of installation."""
    if "manage_orders" not in access.capabilities:
        return None
    limit = 5
    # MariaDB's default collation can match differently cased labels. Keep the indexed
    # equality for narrowing the query, but require the same complete label byte-for-byte.
    rows = frappe.db.sql(
        """
        select name, portal_reference, creation, status from `tabSmartStock Repair`
        where company = %s and serial_number = %s and binary serial_number = binary %s
        order by creation desc, name desc limit %s
        """,
        (access.company_id, serial, serial, limit + 1), as_dict=True,
    )
    return {"visits": [
        {"repair_id": row.name, "display_code": row.portal_reference, "received_date": row.creation.date().isoformat(), "status": row.status}
        for row in rows[:limit]
    ], "has_more": len(rows) > limit}


def device_installation_summary(access, serial):
    """Expose historical attestations without notes, staff details or a current-parts claim."""
    if "manage_orders" not in access.capabilities:
        return None
    limit = 5
    rows = frappe.db.sql(
        """
        select i.name, r.portal_reference, i.repair, i.issue_activity, i.stock_entry, i.part_serial, i.creation
        from `tabSmartStock Repair Installation` i
        join `tabSmartStock Repair` r on r.name = i.repair and r.company = i.company
        where i.company = %s and i.device_serial = %s and binary i.device_serial = binary %s
          and binary r.serial_number = binary %s
        order by i.creation desc, i.name desc limit %s
        """,
        (access.company_id, serial, serial, serial, limit + 1), as_dict=True,
    )
    visible = rows[:limit]
    activities = {value.name: value for value in frappe.get_all(ACTIVITY, {
        "company": access.company_id, "kind": "parts", "name": ["in", [row.issue_activity for row in visible]],
    }, ["name", "repair", "stock_entry", "request_json"])} if visible else {}
    parts = []
    for row in visible:
        issue = activities.get(row.issue_activity)
        if not issue or issue.repair != row.repair or issue.stock_entry != row.stock_entry:
            continue
        try:
            recorded = frappe.parse_json(issue.request_json)
        except (TypeError, ValueError):
            continue
        if isinstance(recorded, dict) and recorded.get("part_serial") == row.part_serial and recorded.get("quantity") == 1:
            parts.append({**recorded, "activity_id": issue.name, "stock_entry": issue.stock_entry})
    product_ids = sorted({part["product_id"] for part in parts if part.get("product_id")})
    products = {part.name: part.item for part in frappe.get_all(PRODUCT, {
        "company": access.company_id, "name": ["in", product_ids],
    }, ["name", "item"])} if product_ids else {}
    states = _part_issue_states(access, parts, products)
    return {"checks": [{
        "installation_id": row.name, "repair_id": row.repair, "display_code": row.portal_reference, "part_serial": row.part_serial,
        "stock_entry": row.stock_entry, "recorded_date": row.creation.date().isoformat(),
        "stock_issue_state": states.get(row.issue_activity, "unverified"),
    } for row in visible], "has_more": len(rows) > limit}


def repair_intake_result(company_id, operation_reference):
    """Resolve one intake from the caller's original submission reference."""
    access = _staff(company_id)
    reference = public_uuid(operation_reference, "operation_reference")
    intake_row = frappe.db.get_value(REPAIR, {
        "company": access.company_id, "owner": access.actor, "operation_reference": reference,
    }, ["name", "portal_reference"], as_dict=True)
    return {"repair_id": intake_row.name, "display_code": intake_row.portal_reference} if intake_row else {"repair_id": None}


def _part_issue_states(access, parts, products):
    """Check the posted issue, without claiming that a technician installed anything."""
    entries = sorted({part["stock_entry"] for part in parts if part.get("stock_entry")})
    locations = sorted({part["location_id"] for part in parts if part.get("location_id")})
    if not entries:
        return {}
    vouchers = {row.name: row.docstatus for row in frappe.get_all("Stock Entry", {
        "name": ["in", entries], "company": access.erpnext_company, "purpose": "Material Issue",
    }, ["name", "docstatus"])}
    ledger = defaultdict(list)
    for row in frappe.get_all("Stock Ledger Entry", {
        "company": access.erpnext_company, "voucher_type": "Stock Entry", "voucher_no": ["in", entries], "is_cancelled": 0,
    }, ["voucher_no", "item_code", "warehouse", "actual_qty"]):
        ledger[row.voucher_no].append(row)

    # Use the historical location even if it has since been archived.
    location = frappe.qb.DocType(LOCATION)
    warehouse = frappe.qb.DocType(WAREHOUSE)
    shelves = {row.name: row.erpnext_warehouse for row in (
        frappe.qb.from_(location).join(warehouse).on(warehouse.name == location.warehouse)
        .select(location.name, location.erpnext_warehouse)
        .where((warehouse.company == access.company_id) & location.name.isin(locations)).run(as_dict=True)
    )} if locations else {}
    states = {}
    for part in parts:
        voucher = part.get("stock_entry")
        status = vouchers.get(voucher)
        states[part["activity_id"]] = "cancelled" if status == 2 else "unverified"
        item = products.get(part.get("product_id"))
        shelf = shelves.get(part.get("location_id"))
        rows = ledger.get(voucher, [])
        if status == 1 and item and shelf and rows and all(
            row.item_code == item and row.warehouse == shelf and row.actual_qty < 0 for row in rows
        ) and sum(-Decimal(str(row.actual_qty)) for row in rows) == part.get("quantity"):
            states[part["activity_id"]] = "posted"
    return states


def record_installation(payload):
    """Append the operator's physical attestation, not another inventory transaction."""
    _fields(payload, {"repair_id", "issue_activity_id", "operation_reference", "part_serial", "evidence_reference",
                      "physical_check_confirmed"})
    access = _staff(payload.get("company_id"), lock=True)
    repair = _repair(access, payload.get("repair_id"), write=True)
    if payload.get("physical_check_confirmed") is not True:
        raise _invalid("physical_check_confirmed", "Confirm that you physically checked the installed part.")
    activity_id = public_uuid(payload.get("issue_activity_id"), "issue_activity_id")
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    serial = stock_identity(payload.get("part_serial"), "part_serial")
    evidence = payload.get("evidence_reference")
    if not isinstance(evidence, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", evidence):
        raise _invalid("evidence_reference", "Enter an opaque installation evidence reference, not a note.")
    scope = {"company": access.company_id, "reference": reference}
    prior = frappe.db.get_value(INSTALLATION, scope, ["name", "repair", "issue_activity", "part_serial", "evidence_reference"],
                                as_dict=True, for_update=True)
    if prior:
        if (prior.repair, prior.issue_activity, prior.part_serial, prior.evidence_reference) != (repair.name, activity_id, serial, evidence):
            raise AccessError("idempotency_conflict", 409, "This installation reference already has different evidence.")
        return {"installation_id": prior.name}
    _require_repair_posting(_repair_profile(access.company_id))
    if repair.status != "in_repair":
        raise AccessError("repair_state", 409, "Record installation while the repair is in progress.")
    if frappe.db.exists(INSTALLATION, {"company": access.company_id, "issue_activity": activity_id}):
        raise AccessError("repair_state", 409, "This issued part already has installation evidence.")
    issue = frappe.db.get_value(ACTIVITY, {
        "company": access.company_id, "repair": repair.name, "name": activity_id, "kind": "parts",
    }, ["stock_entry", "request_json"], as_dict=True, for_update=True)
    if not issue or not issue.stock_entry:
        raise _invalid("issue_activity_id", "Choose a verified part issue from this repair.")
    recorded = frappe.parse_json(issue.request_json)
    if not isinstance(recorded, dict) or recorded.get("quantity") != 1 or recorded.get("part_serial") != serial:
        raise _invalid("part_serial", "Scan the exact serial on the verified single-unit issue.")
    voucher = frappe.db.get_value("Stock Entry", {
        "company": access.erpnext_company, "name": issue.stock_entry, "purpose": "Material Issue", "docstatus": 1,
    }, "name", for_update=True)
    item = frappe.db.get_value(PRODUCT, {"company": access.company_id, "name": recorded.get("product_id")}, "item")
    part = {**recorded, "activity_id": activity_id, "stock_entry": issue.stock_entry}
    if not voucher or not item or _part_issue_states(access, [part], {recorded["product_id"]: item}).get(activity_id) != "posted":
        raise _invalid("issue_activity_id", "The original stock issue is cancelled or unverified.")
    shelf = frappe.db.get_value("Stock Entry Detail", {
        "parent": voucher, "parenttype": "Stock Entry", "item_code": item,
    }, "s_warehouse")
    if not shelf or not _issued_serial_matches(access.erpnext_company, voucher, item, shelf, serial):
        raise _invalid("part_serial", "ERPNext does not confirm this exact part on the stock issue.")
    entry = frappe.get_doc({
        "doctype": INSTALLATION, **scope, "repair": repair.name, "issue_activity": activity_id,
        "stock_entry": voucher, "device_serial": repair.serial_number, "part_serial": serial,
        "evidence_reference": evidence,
    }).insert(ignore_permissions=True)
    _audit(access, repair, "repair_installation_recorded", {
        "installation": entry.name, "issue_activity": activity_id, "stock_entry": voucher, "part_serial": serial,
    })
    return {"installation_id": entry.name}


def repair_detail(company_id, repair_id):
    access = _staff(company_id)
    row = _repair(access, repair_id)
    costs = _costs(access, row)
    parts = [activity for activity in costs["activities"] if activity["kind"] == "parts"]
    profile = _repair_profile(access.company_id)
    requires_approval = profile.get("require_approval") is True and profile.get("diagnosis_only") is not True
    approval_id, approval = _latest_approval(access, row, for_update=False) if requires_approval else (None, None)
    approved_ids = {part.product_id for part in approval.parts} if approval else set()
    product_ids = sorted(approved_ids | {activity["product_id"] for activity in parts})
    # Previously used or approved parts stay identifiable after they leave the active catalog.
    products = frappe.get_all(PRODUCT, filters={"company": access.company_id, "name": ["in", product_ids]},
                              fields=["name", "sku", "item"]) if product_ids else []
    skus = {product.name: product.sku for product in products}
    issue_states = _part_issue_states(access, parts, {product.name: product.item for product in products})
    for activity in parts:
        activity["sku"] = skus.get(activity["product_id"])
        activity["stock_issue_state"] = issue_states.get(activity["activity_id"], "unverified")
    summary = None
    if approval:
        summary = {"approval_id": approval_id, "max_gross": format(approval.max_gross, "f"), "currency": approval.currency,
                   "parts": [{"product_id": part.product_id, "sku": skus.get(part.product_id), "quantity": part.quantity}
                             for part in approval.parts]}
    recorded = frappe.get_all(INSTALLATION, {"company": access.company_id, "repair": row.name},
                              ["name", "issue_activity", "stock_entry", "device_serial", "part_serial", "evidence_reference", "owner", "creation"],
                              order_by="creation asc, name asc")
    installations = [{
        "installation_id": evidence.name, "issue_activity_id": evidence.issue_activity,
        "stock_entry": evidence.stock_entry, "device_serial": evidence.device_serial, "part_serial": evidence.part_serial,
        "evidence_reference": evidence.evidence_reference, "recorded_by": evidence.owner, "recorded_at": str(evidence.creation),
        "stock_issue_state": issue_states.get(evidence.issue_activity, "unverified"),
    } for evidence in recorded]
    from smartstock.repair_replacements import history as replacement_history

    replacements = replacement_history(access, row, {
        record["installation_id"]: record["stock_issue_state"] for record in installations
    })
    invoice_summary = None
    if row.sales_invoice and frappe.db.exists("Sales Invoice", {
        "name": row.sales_invoice, "company": access.erpnext_company, "docstatus": 1,
    }):
        invoice = frappe.get_doc("Sales Invoice", row.sales_invoice)
        if invoice.grand_total is not None and invoice.currency:
            invoice_summary = {
                "total": f"{invoice.grand_total:.2f}", "currency": invoice.currency,
                "items": [{"name": line.item_name or line.item_code, "quantity": line.qty} for line in invoice.items],
            }
    phone = frappe.db.get_value(CUSTOMER, {"company": access.company_id, "name": row.customer}, "phone")
    return {**_view(row), "customer_phone": phone, "invoice_summary": invoice_summary, **costs, "requires_approval": requires_approval,
            "current_approval": summary, "installations": installations, "replacements": replacements}


def financial_rows(company_id):
    return frappe.get_all(REPAIR, {"company": company_id}, ["name", "sales_invoice", "billing_snapshot"])


def _financial_view(access, repair, invoice):
    from smartstock.invoice import _sync

    return {
        "order_id": repair.name, "invoice": invoice.name, "delivery_note": repair.portal_reference, "currency": invoice.currency,
        "total": str(invoice.grand_total), "net_total": str(invoice.net_total), "tax_total": str(invoice.total_taxes_and_charges),
        "synchronization": _sync(access.company_id, invoice.name),
        "billing": frappe.parse_json(repair.billing_snapshot) if repair.billing_snapshot else None,
        "lines": [{"item_code": line.item_code, "quantity": int(line.qty), "rate": str(line.rate), "amount": str(line.amount)}
                  for line in invoice.items],
    }


def _check_charge_limit(invoice, approval, scope):
    try:
        gross = Decimal(str(invoice.grand_total))
        rounded = Decimal(str(invoice.rounded_total or 0)) if not invoice.disable_rounded_total else Decimal(0)
        allowed = allows_charge(approval, scope, invoice.currency, gross)
        if rounded:
            allowed = allowed and allows_charge(approval, scope, invoice.currency, rounded)
    except (InvalidOperation, TypeError, ValueError):
        allowed = False
    if not allowed:
        raise AccessError("repair_charge_approval_required", 409, "The final total or currency is not covered by customer approval.")


def issue_invoice(payload):
    from smartstock.invoice import _finance, _queue, apply_billing, billing_profile

    _fields(payload, {"repair_id", "fee"}, {"billing"})
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    repair = _repair(access, payload.get("repair_id"), write=True)
    fee = _rate(payload.get("fee"), "fee")
    if repair.sales_invoice:
        if fee != Decimal(str(repair.invoice_rate)):
            raise AccessError("idempotency_conflict", 409, "The issued repair invoice has a different service fee.")
        return _financial_view(access, repair, frappe.get_doc("Sales Invoice", repair.sales_invoice))
    if repair.status not in ("ready", "returned"):
        raise AccessError("repair_state", 409, "Finish the repair before issuing its service invoice.")
    profile = _repair_profile(access.company_id)
    _require_repair_posting(profile)
    scope = RepairScope(access.company_id, repair.name, repair.customer)
    approval_id = None
    approval = None
    if profile.get("require_approval") is True:
        approval_id, approval = _latest_approval(access, repair)
        if approval is None or approval.max_gross <= 0:
            raise AccessError("repair_charge_approval_required", 409, "Record the customer's approval for a positive charge first.")
    item = profile.get("service_item")
    if not isinstance(item, str) or not frappe.db.exists(
        "Item", {"name": item, "is_stock_item": 0, "is_sales_item": 1, "disabled": 0},
    ):
        raise AccessError("repair_invoice_setup", 409, "Configure an active non-stock sales item for repair invoices.")
    customer = frappe.db.get_value(CUSTOMER, {"name": repair.customer, "company": access.company_id}, "erp_customer")
    if not customer:
        raise AccessError("repair_not_found", 404, "The repair customer is unavailable.")
    billing, uses_datev = billing_profile(access, payload)
    with _as_erpnext():
        invoice = frappe.get_doc({"doctype": "Sales Invoice", "company": access.erpnext_company,
                                  "customer": customer, "update_stock": 0,
                                  "remarks": f"SmartStock repair {repair.name} by {access.actor}",
                                  "items": [{"item_code": item, "qty": 1, "rate": float(fee)}]})
        invoice.flags.ignore_permissions = True
        invoice.run_method("set_missing_values")
        apply_billing(invoice, billing)
        invoice.items[0].rate = float(fee)
        if approval is None:
            invoice.insert()
            invoice.submit()
        else:
            # ERPNext can recalculate amounts during insert/submit. Keep all native
            # writes provisional until the amount actually posted is checked.
            frappe.db.savepoint("repair_approved_invoice")
            try:
                invoice.insert()
                _check_charge_limit(invoice, approval, scope)
                invoice.submit()
                _check_charge_limit(invoice, approval, scope)
            except Exception:
                frappe.db.rollback(save_point="repair_approved_invoice")
                raise
    frappe.db.set_value(REPAIR, repair.name, {"sales_invoice": invoice.name, "invoice_rate": fee,
                                             "billing_snapshot": frappe.as_json(billing) if billing else None})
    repair.reload()
    data = _financial_view(access, repair, invoice)
    if not uses_datev:
        _queue(access, repair, invoice, {k: v for k, v in data.items() if k not in ("synchronization", "billing")}
               | {"external_order_id": repair.name, "customer": invoice.customer, "company_id": access.company_id})
    evidence = {"invoice": invoice.name}
    if approval_id:
        evidence["approval"] = approval_id
    _audit(access, repair, "repair_invoiced", evidence)
    return _financial_view(access, repair, invoice)


def print_invoice(company_id, repair_id, format="html", locale="de"):
    from smartstock.invoice import _finance, render_invoice

    access = _finance(public_uuid(company_id, "company_id"))
    repair = _repair(access, repair_id)
    if not repair.sales_invoice:
        raise AccessError("invoice_not_found", 404, "This repair has no invoice.")
    posted = frappe.get_doc("Sales Invoice", repair.sales_invoice)
    return render_invoice(_financial_view(access, repair, posted), None, format, locale=locale, reference_kind="repair")
