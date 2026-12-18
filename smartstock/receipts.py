"""post_receipt: one ERPNext Material Receipt per company and operation reference."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import frappe

from smartstock.access import AccessError, COMPANY, public_uuid
from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled
from smartstock.posting import POSTING_ENTRY_TYPE, POSTING_USER
from smartstock.receipt_rules import (
    batch_name,
    canonical_request,
    request_hash,
)
from smartstock.receiving import authorize_receiving, receiving_warehouse_scope

PRODUCT = "SmartStock Company Product"
LOCATION = "SmartStock Location"
RECEIPT = "SmartStock Receipt"
RECEIPT_GUARD_PROFILE = "smartstock_blind_count_receipt_guard"


def receipt_result(company_id: str, warehouse_id: str, operation_ref: str) -> dict[str, Any]:
    """Report this receiver's historical result; never treat absence as permission to start over."""
    company, warehouse_id, _warehouse = receiving_warehouse_scope(company_id, warehouse_id)
    operation_ref = public_uuid(operation_ref, "operation_ref")
    row = frappe.db.get_value(
        RECEIPT,
        {"company": company.company_id, "warehouse": warehouse_id, "actor": company.actor,
         "operation_ref": operation_ref},
        ["stock_entry", "response"],
        as_dict=True,
    )
    if not row or not row.stock_entry or not row.response:
        return {"status": "unconfirmed"}
    try:
        receipt = json.loads(row.response)
    except (TypeError, ValueError):
        return {"status": "unconfirmed"}
    keys = ("movement_id", "operation_ref", "product_id", "warehouse_id", "location_id", "quantity", "unit", "posted_at")
    if (not isinstance(receipt, dict) or any(not isinstance(receipt.get(key), str) or not receipt[key] for key in keys)
            or receipt["operation_ref"] != operation_ref or receipt["warehouse_id"] != warehouse_id):
        return {"status": "unconfirmed"}
    return {"status": "recorded", "receipt": {key: receipt[key] for key in keys}}


def count_rehearsal_receipts_enabled(company_id: str) -> bool:
    return rehearsal_movement_guard_enabled(company_id, RECEIPT_GUARD_PROFILE)


def post_receipt(payload: dict[str, Any], *, receiving_line=None) -> tuple[int, dict[str, str]]:
    """Return (HTTP status, body). Raise AccessError for a denial; the caller rolls back."""
    request = canonical_request(payload)
    access = authorize_receiving(
        request["company_id"], request["warehouse_id"], request["product_id"]
    )
    guarded = count_rehearsal_receipts_enabled(access.company_id)
    if guarded:
        frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
        access = authorize_receiving(request["company_id"], request["warehouse_id"], request["product_id"])
    location = _location(request["location_id"], access.warehouse_id)
    # A reference attached to shared work must go through its owner and revision checks.
    assigned = frappe.db.get_value("SmartStock Receiving Line", {"operation_ref": request["operation_ref"]},
                                   "name", for_update=True)
    if assigned != receiving_line:
        raise AccessError("idempotency_conflict", 409, "Reserved receiving reference.")

    # After the optional rehearsal company lock, serialize receipt and unit changes.
    product = frappe.db.get_value(
        PRODUCT,
        access.product.product_id,
        ["unit_code", "approved_rate", "sku"],
        as_dict=True,
        for_update=True,
    )
    digest = request_hash(request)
    saved = _saved_receipt(request["company_id"], request["operation_ref"])
    if saved is not None:
        if saved.request_hash != digest:
            raise AccessError(
                "idempotency_conflict",
                409,
                "This operation reference was used with different input.",
            )
        return 200, json.loads(saved.response)

    if guarded:
        from smartstock.blind_count_receipt_guard import require_stock_scope_clear

        require_stock_scope_clear(access.company_id, location.name, access.product.product_id)
    if product.unit_code != request["expected_unit_code"]:
        raise AccessError(
            "unit_mismatch",
            409,
            "The product unit changed. Review it and confirm a new operation.",
            {"expected_unit_code": "stale"},
        )
    from smartstock import receipt_cost

    rate, snapshot = receipt_cost.resolve(access, request, product.approved_rate)
    tracking = _tracking_fields(access.product.erpnext_item, request)
    receipt = frappe.get_doc(
        {
            "doctype": RECEIPT,
            "company": access.company_id,
            "operation_ref": request["operation_ref"],
            "request_hash": digest,
            "product": access.product.product_id,
            "warehouse": access.warehouse_id,
            "location": location.name,
            "quantity": request["quantity"],
            "unit_code": product.unit_code,
            "rate": format(rate, "f"),
            "cost_snapshot": json.dumps(snapshot),
            "purchase_order": request.get("purchase_order"),
            "actor": access.actor,
        }
    )
    try:
        receipt.insert(ignore_permissions=True)
    except frappe.DuplicateEntryError:
        # A parallel claim slipped past the lock. Retry as a replay or conflict.
        frappe.db.rollback()
        raise AccessError(
            "idempotency_conflict", 409, "This operation is already in progress."
        ) from None

    if "purchase_order" in request:
        entry = receipt_cost.purchase_receipt(request, location, tracking, rate)
        rate = Decimal(str(entry.items[0].valuation_rate))
        if rate < 0 or (not rate and not snapshot["zero_confirmed"]):
            raise AccessError("receipt_rate_missing", 409, "Check the purchase valuation.")
    else:
        entry = _submit_material_receipt(access, location, request, rate, tracking)
    ledger = frappe.db.get_value(
        "Stock Ledger Entry",
        {"voucher_type": entry.doctype, "voucher_no": entry.name, "is_cancelled": 0,
         "item_code": access.product.erpnext_item, "warehouse": location.erpnext_warehouse},
        ["name", "actual_qty", "stock_value_difference", "incoming_rate"], as_dict=True,
    )
    qty = Decimal(request["quantity"])
    precision = frappe.get_precision("Stock Ledger Entry", "stock_value_difference") or 2
    tolerance = Decimal(1).scaleb(-precision)
    if (not ledger or Decimal(str(ledger.actual_qty)) != qty
            or abs(Decimal(str(ledger.stock_value_difference)) - rate * qty) > tolerance
            or (rate > 0 and ledger.stock_value_difference <= 0)):
        raise AccessError("valuation_mismatch", 409, "ERPNext did not post the expected receipt value.")
    movement = ledger.name

    posted_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {
        "movement_id": movement,
        **({"sku": product.sku} if request.get("serial_numbers") else {}),
        "operation_ref": request["operation_ref"],
        "product_id": access.product.product_id,
        "warehouse_id": access.warehouse_id,
        "location_id": location.name,
        "quantity": request["quantity"],
        "unit": product.unit_code,
        "posted_at": posted_at,
        **{key: request[key] for key in ("serial_numbers", "batch_number") if key in request},
    }
    receipt.db_set(
        {
            "stock_entry" if entry.doctype == "Stock Entry" else "purchase_receipt": entry.name,
            "rate": str(ledger.incoming_rate),
            "posted_at": posted_at.replace("T", " ").rstrip("Z"),
            "response": json.dumps(body, sort_keys=True),
        },
        update_modified=False,
    )
    return 201, body


def _location(location_id: str, warehouse_id: str):
    location = frappe.db.get_value(
        LOCATION,
        {"name": location_id, "warehouse": warehouse_id},
        ["name", "erpnext_warehouse", "active"],
        as_dict=True,
    )
    if location is None:
        raise AccessError(
            "location_not_found",
            404,
            "The location was not found in the selected warehouse.",
        )
    disabled = frappe.db.get_value("Warehouse", location.erpnext_warehouse, "disabled")
    if not location.active or disabled != 0:
        raise AccessError(
            "validation_error",
            400,
            "The location is unavailable.",
            {"location_id": "unavailable"},
        )
    return location


def _saved_receipt(company_id: str, operation_ref: str):
    return frappe.db.get_value(
        RECEIPT,
        {"company": company_id, "operation_ref": operation_ref},
        ["name", "request_hash", "response"],
        as_dict=True,
        for_update=True,
    )


def _tracking_fields(item, request):
    details = frappe.db.get_value("Item", item, ["has_serial_no", "has_batch_no"], as_dict=True)
    serials = request.get("serial_numbers")
    batch = request.get("batch_number")
    if bool(serials) != bool(details.has_serial_no) or (serials and len(serials) != Decimal(request["quantity"])):
        raise AccessError("validation_error", 400, "Serials must match the received units.", {"serial_numbers": "invalid"})
    if bool(batch) != bool(details.has_batch_no):
        raise AccessError("validation_error", 400, "Check the product's batch requirements.", {"batch_number": "invalid"})
    fields = {}
    if serials:
        if frappe.db.exists("Serial No", {"name": ["in", serials]}):
            raise AccessError("validation_error", 400, "A serial number is already registered.", {"serial_numbers": "already_registered"})
        fields["serial_no"] = "\n".join(serials)
    if batch:
        name = batch_name(item, batch)
        if not frappe.db.exists("Batch", {"name": name, "item": item}):
            frappe.get_doc({"doctype": "Batch", "batch_id": name, "item": item}).insert(ignore_permissions=True)
        fields["batch_no"] = name
    if fields:
        fields["use_serial_batch_fields"] = 1
    return fields


def _submit_material_receipt(access, location, request, rate, tracking):
    # frappe.set_user also replaces the session ID and clears form_dict. Restore both so
    # the browser session check still passes for the rest of the request.
    previous = (
        frappe.session.user,
        frappe.session.sid,
        frappe.session.data,
        frappe.local.form_dict,
    )
    stock_uom = frappe.db.get_value("Item", access.product.erpnext_item, "stock_uom")
    frappe.set_user(POSTING_USER)
    try:
        entry = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": POSTING_ENTRY_TYPE,
                "purpose": POSTING_ENTRY_TYPE,
                "company": access.erpnext_company,
                "remarks": f"SmartStock receipt {request['operation_ref']} by {access.actor}",
                "items": [
                    {
                        "item_code": access.product.erpnext_item,
                        "qty": float(request["quantity"]),
                        "uom": stock_uom,
                        "stock_uom": stock_uom,
                        "conversion_factor": 1,
                        "transfer_qty": float(request["quantity"]),
                        "t_warehouse": location.erpnext_warehouse,
                        "basic_rate": float(rate),
                        "allow_zero_valuation_rate": int(not rate),
                        # Without this flag ERPNext replaces the rate with its own valuation.
                        "set_basic_rate_manually": 1,
                        **tracking,
                    }
                ],
            }
        )
        entry.insert()
        entry.submit()
        return entry
    finally:
        user, sid, data, form_dict = previous
        frappe.set_user(user)
        frappe.session.sid = sid
        frappe.session.data = data
        frappe.local.form_dict = form_dict
