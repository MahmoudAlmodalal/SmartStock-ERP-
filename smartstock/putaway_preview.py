"""Private read-only bridge for the SmartStock put-away fixture preview.

Only a server-owned synthetic receipt mapping can select native evidence.
The native test entry and explicitly enabled disposable HTTP entry are
separately guarded. Neither authorizes or creates a transfer.
"""

from dataclasses import asdict
from decimal import Decimal, InvalidOperation
import re

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.fixture_data import COMPANY_A
from smartstock.putaway_register import DOCTYPE, recover_registered_putaway
from smartstock.putaway_route import resolve_putaway_route
from smartstock.receiving import receiving_warehouse_scope
from smartstock.supplier_purchase_receipt_evidence import (
    ExpectedReceiptLine, TrackedDeliveryObservation, TrackedPurchaseOrderLine, review_native_tracked_purchase_line,
    verified_native_receipt_lines,
)
from smartstock.tracked_putaway_match import IdentityReviewRequired


SOURCE_PROFILE = "smartstock_putaway_preview_sources"
TRACKED_COUNT_PROFILE = "smartstock_tracked_receiving_fixture_counts"
TRACKED_COUNT_READ_FLAG = "smartstock_tracked_receiving_fixture_read_api"
READ_API_FLAG = "smartstock_putaway_fixture_read_api"
MAX_SAFE_UNITS = 9_007_199_254_740_991
MAX_FIXTURE_SOURCES = 32


def _unavailable():
    return AccessError("putaway_preview_unavailable", 409, "The incoming receipt and stock evidence could not be verified.")


def _fixture_only():
    if not frappe.in_test or not re.fullmatch(r"fixture-[a-z0-9-]+-a\.smartstock\.localhost", frappe.local.site):
        raise AccessError("permission_denied", 403, "This preview requires a disposable test site.")


def _operator_fixture_only(company_id, flag=READ_API_FLAG):
    settings = (frappe.conf.get("allow_tests"), frappe.conf.get(flag))
    if (not re.fullmatch(r"fixture-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?-a\.smartstock\.localhost", frappe.local.site or "")
        or company_id != COMPANY_A or any(type(value) not in (bool, int) or value != 1 for value in settings)):
        raise AccessError("permission_denied", 403, "The receiving bench preview is not enabled.")


def _units(value):
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise _unavailable() from None
    if not quantity.is_finite() or not 0 <= quantity <= MAX_SAFE_UNITS or quantity != quantity.to_integral_value():
        raise _unavailable()
    return int(quantity)


def _bin(company_item, warehouse):
    row = frappe.db.get_value("Bin", {"item_code": company_item, "warehouse": warehouse},
                              ["actual_qty", "reserved_stock"], as_dict=True)
    if not row:
        return 0, 0
    return _units(row.actual_qty), _units(row.reserved_stock or 0)


def _expected_line(mapping):
    if (not isinstance(mapping, dict) or not isinstance(mapping.get("product"), str) or not mapping["product"].strip()
        or type(mapping.get("accepted_quantity")) is not int or mapping["accepted_quantity"] < 1):
        raise _unavailable()
    try:
        rate = Decimal(str(mapping.get("unit_rate")))
    except (InvalidOperation, ValueError):
        raise _unavailable() from None
    if not rate.is_finite() or rate <= 0:
        raise _unavailable()
    return ExpectedReceiptLine(mapping["product"], mapping["accepted_quantity"], rate)


def _source_profile(access):
    def child(mapping, key):
        return mapping.get(key) if isinstance(mapping, dict) else None

    if access.erpnext_company != "Fixture Company A":
        raise _unavailable()
    configured = child(child(frappe.conf.get(SOURCE_PROFILE), access.company_id), access.warehouse_id)
    if not isinstance(configured, dict) or len(configured) > MAX_FIXTURE_SOURCES:
        raise _unavailable()
    return configured


def _read_route(company_id, warehouse_id, product_id, location_id):
    route = resolve_putaway_route(company_id, warehouse_id, product_id, location_id)
    item = frappe.db.get_value("Item", {"name": route.access.product.erpnext_item, "is_stock_item": 1},
                               ["has_serial_no", "has_batch_no"], as_dict=True)
    if not item or any(type(value) not in (int, bool) or value not in (0, 1)
                       for value in (item.has_serial_no, item.has_batch_no)):
        raise _unavailable()
    if item.has_serial_no or item.has_batch_no:
        raise AccessError("putaway_identity_review_required", 409,
                          "This product needs a separate serial or batch review before put-away.")
    return route


def _verified_source(route, configured):
    access = route.access
    if (not isinstance(configured, dict) or configured.get("product") != access.product.product_id
        or not all(isinstance(configured.get(k), str) and configured[k].strip() for k in ("receipt", "detail", "supplier"))):
        raise _unavailable()

    expected = _expected_line(configured)
    manifest = [expected]
    if "manifest" in configured:
        raw_manifest = configured["manifest"]
        if not isinstance(raw_manifest, list) or not raw_manifest:
            raise _unavailable()
        manifest = [_expected_line(line) for line in raw_manifest]
        if expected not in manifest:
            raise _unavailable()
    sources = verified_native_receipt_lines(access, configured["receipt"], configured["supplier"], route.incoming_hold, manifest)
    selected = [line for line in sources if line.receipt_line_id == configured["detail"]
                and line.product_id == access.product.product_id]
    if len(selected) != 1:
        raise _unavailable()
    return selected[0]


def list_putaway_fixture_sources(company_id, warehouse_id, product_id, location_id):
    """List selectable opaque keys for a private warehouse rehearsal, not available quantities.

    A listed key is not authority to post. A fresh preview must still verify the
    exact source, current native quantities, and destination when it is selected.
    """
    _fixture_only()
    return _read_source_choices(company_id, warehouse_id, product_id, location_id)


def list_putaway_operator_fixture_sources(company_id, warehouse_id, product_id, location_id):
    _operator_fixture_only(company_id)
    return _read_source_choices(company_id, warehouse_id, product_id, location_id)


def _read_source_choices(company_id, warehouse_id, product_id, location_id):
    route = _read_route(company_id, warehouse_id, product_id, location_id)
    access = route.access
    config = _source_profile(access)
    choices = []
    seen_native = set()
    for key, configured in config.items():
        if not isinstance(configured, dict) or not isinstance(configured.get("product"), str):
            raise _unavailable()
        if configured["product"] != access.product.product_id:
            continue
        source_key = public_uuid(key, "source_key")
        if key != source_key:
            raise _unavailable()
        source = _verified_source(route, configured)
        identity = (source.receipt, source.receipt_line_id)
        if identity in seen_native:
            raise _unavailable()
        seen_native.add(identity)
        choices.append({"receiptLineKey": source_key, "productId": access.product.product_id, "sku": access.product.sku})
    return {"companyId": access.company_id, "warehouseId": access.warehouse_id, "locationId": route.location_id,
            "viewerKey": access.actor, "choices": choices}


def putaway_fixture_preview(company_id, warehouse_id, product_id, location_id, *, source_key, review_key):
    _fixture_only()
    return _read_preview(company_id, warehouse_id, product_id, location_id, source_key=source_key, review_key=review_key)


def putaway_operator_fixture_preview(company_id, warehouse_id, product_id, location_id, *, source_key, review_key):
    _operator_fixture_only(company_id)
    return _read_preview(company_id, warehouse_id, product_id, location_id, source_key=source_key, review_key=review_key)


def _read_preview(company_id, warehouse_id, product_id, location_id, *, source_key, review_key):
    route = _read_route(company_id, warehouse_id, product_id, location_id)
    access = route.access
    source_key = public_uuid(source_key, "source_key")
    review_key = public_uuid(review_key, "review_key")
    configured = _source_profile(access).get(source_key)
    source = _verified_source(route, configured)
    received = _units(source.quantity)

    saved = frappe.get_all(DOCTYPE, filters={"company": access.company_id, "source_receipt": source.receipt,
                                            "source_detail": source.receipt_line_id},
                           fields=["location", "operation_ref", "quantity"])
    moved = 0
    for row in saved:
        saved_route = resolve_putaway_route(company_id, warehouse_id, product_id, row.location)
        if saved_route.incoming_hold != route.incoming_hold:
            raise _unavailable()
        checked = recover_registered_putaway(saved_route, row.operation_ref, source.receipt,
                                             source.receipt_line_id, row.quantity)
        if not checked:
            raise _unavailable()
        moved += _units(checked.quantity)
    if moved > received:
        raise _unavailable()

    item = access.product.erpnext_item
    held, hold_reservations = _bin(item, route.incoming_hold)
    shelf, shelf_reservations = _bin(item, route.shelf)
    code = frappe.db.get_value("SmartStock Location", {"name": route.location_id, "warehouse": access.warehouse_id,
                                                      "active": 1}, "location_code")
    warehouse_name = frappe.db.get_value(
        "Warehouse", {"name": access.erpnext_warehouse, "company": access.erpnext_company, "disabled": 0, "is_group": 1},
        "warehouse_name",
    )
    if (not isinstance(code, str) or not code.strip() or not isinstance(warehouse_name, str)
        or not warehouse_name.strip() or hold_reservations or shelf < shelf_reservations):
        raise _unavailable()
    return {"companyId": access.company_id, "warehouseId": access.warehouse_id, "locationId": route.location_id,
            "productId": access.product.product_id, "viewerKey": access.actor, "receiptLineKey": source_key,
            "reviewKey": review_key, "heldQuantity": held, "receiptRemaining": received - moved,
            "shelfAvailable": shelf - shelf_reservations, "sku": access.product.sku, "shelfCode": code,
            "warehouseName": warehouse_name}


def tracked_receiving_fixture_counts(company_id, warehouse_id, *, review_key):
    """Return only counts from a server-owned observation on a disposable Frappe test.

    The caller chooses an opaque key, not a native order, hold or serial.
    This internal test entry cannot open or resolve a supervisor exception.
    """
    _fixture_only()
    return _tracked_receiving_fixture_counts(company_id, warehouse_id, review_key=review_key)


def tracked_receiving_operator_fixture_counts(company_id, warehouse_id, *, review_key):
    """Synthetic GET entry that is disabled unless explicitly enabled on the test site."""
    _operator_fixture_only(company_id, TRACKED_COUNT_READ_FLAG)
    return _tracked_receiving_fixture_counts(company_id, warehouse_id, review_key=review_key)


def _tracked_receiving_fixture_counts(company_id, warehouse_id, *, review_key):
    company, warehouse_id, warehouse = receiving_warehouse_scope(company_id, warehouse_id)
    if not warehouse.active or company.company_id != COMPANY_A or company.erpnext_company != "Fixture Company A":
        raise _unavailable()
    key = public_uuid(review_key, "review_key")
    profile = frappe.conf.get(TRACKED_COUNT_PROFILE)
    company_profile = profile.get(company.company_id) if isinstance(profile, dict) else None
    reviews = company_profile.get(warehouse_id) if isinstance(company_profile, dict) else None
    configured = reviews.get(key) if isinstance(reviews, dict) and len(reviews) <= MAX_FIXTURE_SOURCES else None
    fields = ("hold", "order", "line", "product", "supplier")
    if (not isinstance(configured, dict) or not isinstance(configured.get("verified"), list)
        or not all(isinstance(configured.get(field), str) and configured[field] for field in fields)):
        raise _unavailable()
    scope = TrackedPurchaseOrderLine(company.company_id, warehouse_id, configured["hold"], configured["order"],
                                     configured["line"], configured["product"])
    try:
        counts = review_native_tracked_purchase_line(
            scope, configured["supplier"],
            TrackedDeliveryObservation(scope, configured.get("physically_seen"), tuple(configured["verified"])),
        )
    except (IdentityReviewRequired, AccessError):
        raise _unavailable() from None
    return asdict(counts)
