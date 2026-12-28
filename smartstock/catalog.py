"""Catalog management: products with company-unique SKUs, barcode lookup, archive and unit lock."""

import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.catalog_policy import PackagingUnit, convert_to_base
from smartstock.members import _record_audit

PRODUCT = "SmartStock Company Product"
UNIT_UOM = {"pcs": "Nos"}  # approved pilot units and the ERPNext UOM each one maps to
SKU_LIMIT = 64
NAME_LIMIT = 140
BARCODE = re.compile(r"^[0-9A-Za-z\-._/]{1,64}$")
ALLOWED = {"company_id", "sku", "name", "unit_code", "approved_rate", "sales_rate", "barcode", "tracking"}
TRACKING = {"none": (0, 0), "serial": (1, 0), "batch": (0, 1), "serial_batch": (1, 1)}


def _invalid(field: str, message: str) -> AccessError:
    return AccessError("validation_error", 400, "Invalid request.", {field: message})


def _manager(company_id: str):
    access = require_company_access(company_id)
    if "manage_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Catalog changes are not allowed.")
    return access


def canonical_sku(value: Any) -> str:
    if not isinstance(value, str):
        raise _invalid("sku", "Enter a SKU.")
    sku = value.strip().upper()
    if not sku or len(sku) > SKU_LIMIT:
        raise _invalid("sku", f"Use 1 to {SKU_LIMIT} characters.")
    return sku


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > NAME_LIMIT:
        raise _invalid("name", f"Use 1 to {NAME_LIMIT} characters.")
    return value.strip()


def _unit(value: Any) -> str:
    if not isinstance(value, str) or value not in UNIT_UOM:
        raise _invalid("unit_code", "Choose an approved unit.")
    return value


def _tracking(value: Any) -> str:
    if not isinstance(value, str) or value not in TRACKING:
        raise _invalid("tracking", "Choose a supported tracking mode.")
    return value


def _rate(value: Any, field: str = "approved_rate") -> Decimal:
    try:
        rate = Decimal(str(value))
    except InvalidOperation:
        raise _invalid(field, "Enter a number.") from None
    if not rate.is_finite() or rate <= 0 or rate >= Decimal("1000000000") or rate != rate.quantize(Decimal("0.01")):
        raise _invalid(field, "Use a positive amount with at most two decimals.")
    return rate.quantize(Decimal("0.01"))


def _barcode(value: Any) -> str:
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or not BARCODE.match(value.strip()):
        raise _invalid("barcode", "Use letters, digits and - . _ / up to 64 characters.")
    return value.strip()


def _lock_company(company_id: str) -> None:
    # Catalog writes take turns per company, so SKU and barcode checks cannot race.
    frappe.db.get_value(COMPANY, company_id, "name", for_update=True)


def _view(name: str, *, with_rate: bool, with_revision: bool = False) -> dict[str, Any]:
    row = frappe.db.get_value(PRODUCT, name, ["company", "sku", "barcode", "carton_barcode", "carton_units",
                                              "item", "unit_code", "approved_rate", "sales_rate", "active", "modified"], as_dict=True)
    item = frappe.db.get_value("Item", row.item, ["item_name", "has_serial_no", "has_batch_no"], as_dict=True)
    out = {
        "product_id": name,
        "sku": row.sku,
        "barcode": row.barcode or "",
        "name": item.item_name,
        "unit_code": row.unit_code,
        "active": bool(row.active),
        "tracking": tracking_mode(item),
        "has_movements": _has_movements(row.item),
    }
    if with_revision:
        out["revision"] = str(row.modified)
    if with_rate:
        if _cartons_enabled(row.company) and out["tracking"] == "none" and row.unit_code == "pcs":
            out["carton"] = {"barcode": row.carton_barcode or "", "units": row.carton_units or 0}
        out["approved_rate"] = None if not row.approved_rate else f"{Decimal(str(row.approved_rate)):.2f}"
        out["sales_rate"] = None if not row.sales_rate else f"{Decimal(str(row.sales_rate)):.2f}"
    return out


def tracking_mode(item):
    return next(mode for mode, flags in TRACKING.items() if flags == (int(item.has_serial_no or 0), int(item.has_batch_no or 0)))


def _has_movements(item: str) -> bool:
    return bool(frappe.db.exists("Stock Ledger Entry", {"item_code": item}))


def _check_unique(company: str, field: str, value: str, ignore: str | None) -> None:
    if not value:
        return
    # Use a current read after waiting for the company lock, including archived identities.
    scope = {"company": company}
    if ignore:
        scope["name"] = ["!=", ignore]
    for column in (("barcode", "carton_barcode") if field == "barcode" else (field,)):
        if frappe.db.get_value(PRODUCT, {**scope, column: value}, "name", for_update=True):
            raise AccessError("duplicate_product", 409, "Already used in this company.", {field: "Already used in this company, including archived products."})


def _audit(access, product: str, sku: str, action: str, before: dict, after: dict) -> None:
    _record_audit(access.company_id, product, sku, access.actor, action, before, after)


def create_product(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - ALLOWED)
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    sku, name, unit = canonical_sku(payload.get("sku")), _name(payload.get("name")), _unit(payload.get("unit_code"))
    rate = _rate(payload["approved_rate"]) if payload.get("approved_rate") not in (None, "") else None
    sales_rate = _rate(payload["sales_rate"], "sales_rate") if payload.get("sales_rate") not in (None, "") else None
    barcode = _barcode(payload.get("barcode"))
    tracking = _tracking(payload.get("tracking", "none"))
    serial, batch = TRACKING[tracking]
    access = _manager(company_id)
    _lock_company(access.company_id)
    if tracking != "none" and not frappe.db.get_single_value("Stock Settings", "enable_serial_and_batch_no_for_item"):
        raise AccessError("tracking_setup", 409, "Activate serial and batch numbers in ERPNext Stock Settings.")
    _check_unique(access.company_id, "sku", sku, None)
    _check_unique(access.company_id, "barcode", barcode, None)
    item = str(uuid.uuid4())
    frappe.get_doc(
        {
            "doctype": "Item",
            "item_code": item,
            "item_name": name,
            "item_group": frappe.db.get_value("Item Group", {"is_group": 0}),
            "stock_uom": UNIT_UOM[unit],
            "is_stock_item": 1,
            "has_serial_no": serial,
            "has_batch_no": batch,
            "disabled": 0,
        }
    ).insert(ignore_permissions=True)
    doc = frappe.get_doc(
        {"doctype": PRODUCT, "company": access.company_id, "sku": sku, "barcode": barcode or None, "item": item, "unit_code": unit, "approved_rate": rate, "sales_rate": sales_rate, "active": 1}
    ).insert(ignore_permissions=True)
    result = _view(doc.name, with_rate=True)
    _audit(access, doc.name, sku, "product_created", {}, {k: v for k, v in result.items() if k != "has_movements"})
    return result


def _carton_change(value):
    if not isinstance(value, dict) or set(value) != {"barcode", "units"}:
        raise _invalid("carton", "Supply both the carton barcode and units.")
    units = value["units"]
    if type(units) is int and units == 0 and value["barcode"] == "":
        return {"carton_barcode": None, "carton_units": 0}
    if type(units) is not int or not 2 <= units <= 999999 or not _barcode(value["barcode"]):
        raise _invalid("carton", "Enter a barcode and 2 to 999999 units.")
    return {"carton_barcode": _barcode(value["barcode"]), "carton_units": units}


def update_product(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {"company_id", "product_id", "name", "unit_code", "approved_rate", "sales_rate", "barcode", "active", "revision", "carton"}
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    product_id = public_uuid(payload.get("product_id"), "product_id")
    changes: dict[str, Any] = {}
    if "name" in payload:
        changes["name"] = _name(payload["name"])
    if "unit_code" in payload:
        changes["unit_code"] = _unit(payload["unit_code"])
    if "approved_rate" in payload:
        changes["approved_rate"] = _rate(payload["approved_rate"])
    if "sales_rate" in payload:
        changes["sales_rate"] = _rate(payload["sales_rate"], "sales_rate") if payload["sales_rate"] not in ("", None) else None
    if "barcode" in payload:
        changes["barcode"] = _barcode(payload["barcode"])
    if "carton" in payload:
        changes.update(_carton_change(payload["carton"]))
    if "active" in payload:
        if str(payload["active"]) not in ("0", "1"):
            raise _invalid("active", "Use 0 or 1.")
        changes["active"] = int(payload["active"])
    if not changes:
        raise _invalid("name", "Send a change.")
    access = _manager(company_id)
    _lock_company(access.company_id)
    row = frappe.db.get_value(PRODUCT, {"name": product_id, "company": access.company_id},
                              ["name", "barcode", "carton_barcode", "item", "unit_code", "sku", "modified"],
                              as_dict=True, for_update=True)
    if not row:
        raise AccessError("product_not_found", 404, "The product was not found in this company.")
    if "revision" in payload and payload["revision"] != str(row.modified):
        raise AccessError("idempotency_conflict", 409, "Product changed. Review before applying.")
    carton = changes.get("carton_barcode", row.carton_barcode)
    if carton and changes.get("unit_code", row.unit_code) != row.unit_code:
        raise AccessError("unit_locked", 409, "Remove the carton mapping before changing the stock unit.",
                          {"unit_code": "A carton mapping requires the original stock unit."})
    if "carton" in payload:
        if not _cartons_enabled(access.company_id):
            raise AccessError("permission_denied", 403, "Carton configuration disabled.")
        if not payload.get("revision"):
            raise _invalid("revision", "Reload the product before editing the carton.")
        item = frappe.db.get_value("Item", row.item, ["has_serial_no", "has_batch_no"], as_dict=True, for_update=True)
        if carton and (row.unit_code != "pcs" or tracking_mode(item) != "none"):
            raise _invalid("carton", "Track each stock unit separately.")
        _check_unique(access.company_id, "barcode", carton, product_id)
    if carton and carton.casefold() == (changes.get("barcode", row.barcode) or "").casefold():
        raise _invalid("carton", "Choose a different barcode for the carton.")
    before = _view(product_id, with_rate=True)
    if "unit_code" in changes and changes["unit_code"] != row.unit_code:
        if _has_movements(row.item):
            raise AccessError("unit_locked", 409, "The unit cannot change after stock moved.", {"unit_code": "Locked after the first stock movement."})
        if "approved_rate" not in changes:
            raise AccessError("receipt_rate_missing", 409, "Approve a receipt rate for the new unit.", {"approved_rate": "Required with a unit change."})
        if "sales_rate" not in changes:
            changes["sales_rate"] = None
    _check_unique(access.company_id, "barcode", changes.get("barcode", ""), product_id)
    if "name" in changes:
        frappe.db.set_value("Item", row.item, "item_name", changes["name"])
    if changes.get("unit_code") and changes["unit_code"] != row.unit_code:
        frappe.db.set_value("Item", row.item, "stock_uom", UNIT_UOM[changes["unit_code"]])
    fields = {k: (v or None if k == "barcode" else v) for k, v in changes.items() if k != "name"}
    if fields:
        frappe.db.set_value(PRODUCT, product_id, fields)
    elif "name" in changes:
        # A rename updates Item, but that must also invalidate Product editors.
        frappe.db.set_value(PRODUCT, product_id, "modified", frappe.utils.now_datetime())
    after = _view(product_id, with_rate=True)
    action = "product_archived" if changes.get("active") == 0 else "product_restored" if changes.get("active") == 1 else "product_updated"
    _audit(access, product_id, row.sku, action, before, after)
    return after


def get_product(company_id: str, product_id: str) -> dict[str, Any]:
    access = _manager(public_uuid(company_id, "company_id"))
    product_id = public_uuid(product_id, "product_id")
    if not frappe.db.exists(PRODUCT, {"name": product_id, "company": access.company_id}):
        raise AccessError("product_not_found", 404, "The product was not found in this company.")
    return _view(product_id, with_rate=True, with_revision=True)


def _cartons_enabled(company_id):
    config = frappe.conf.get("smartstock_carton_barcodes")
    return isinstance(config, dict) and config.get(company_id) is True


def find_by_barcode(company_id: str, barcode: str, *, packages=None) -> dict[str, Any]:
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "view_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "This view is forbidden.")
    code = _barcode(barcode)
    if not code:
        raise _invalid("barcode", "Enter a barcode.")
    scope = {"company": access.company_id, "active": 1}
    rows = frappe.get_all(PRODUCT, {**scope, "barcode": code}, ["name"], limit=2)
    cartons = []
    if packages == "1" and _cartons_enabled(access.company_id):
        cartons = frappe.get_all(PRODUCT, {**scope, "carton_barcode": code},
                                 ["name", "carton_units"], limit=2)
    if len(rows) + len(cartons) != 1:
        raise AccessError("product_not_found", 404, "The product was not found in this company.")
    result = _view((rows or cartons)[0].name, with_rate=False)
    if packages == "1":
        packaging = PackagingUnit(result["unit_code"], 1)
        if cartons:
            units = cartons[0].carton_units
            if result["tracking"] != "none" or result["unit_code"] != "pcs" or type(units) is not int or not 2 <= units <= 999999:
                raise _invalid("barcode", "Scan each stock unit separately.")
            packaging = PackagingUnit("carton", units)
        result["scan"] = {"barcode": code, "unit": packaging.code, "base_units": convert_to_base(1, packaging)}
    return result


MAX_IMPORT_ROWS = 500


def validate_import(payload: dict[str, Any]) -> dict[str, Any]:
    """Check catalog rows without writing anything. Returns row-level problems for a reviewer."""
    unknown = sorted(set(payload) - {"company_id", "rows"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_IMPORT_ROWS:
        raise _invalid("rows", f"Send 1 to {MAX_IMPORT_ROWS} rows.")
    access = _manager(company_id)
    # Do not materialize the company catalog to review at most 500 input rows.
    candidates: list[tuple[int, str | None, str | None]] = []
    errors: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            errors.append({"row": index, "field": "row", "reason": "invalid_row", "message": "Expected an object."})
            continue
        for unexpected in sorted(set(row) - (ALLOWED - {"company_id"})):
            errors.append({"row": index, "field": unexpected, "reason": "unknown_field", "message": "Not accepted."})
        checks = (
            ("sku", lambda r=row: canonical_sku(r.get("sku"))),
            ("name", lambda r=row: _name(r.get("name"))),
            ("unit_code", lambda r=row: _unit(r.get("unit_code"))),
            ("approved_rate", lambda r=row: _rate(r["approved_rate"]) if r.get("approved_rate") not in (None, "") else None),
            ("sales_rate", lambda r=row: _rate(r["sales_rate"], "sales_rate") if r.get("sales_rate") not in (None, "") else None),
            ("barcode", lambda r=row: _barcode(r.get("barcode"))),
            ("tracking", lambda r=row: _tracking(r.get("tracking", "none"))),
        )
        values: dict[str, Any] = {}
        for field, check in checks:
            try:
                values[field] = check()
            except AccessError as problem:
                errors.append({"row": index, "field": field, "reason": "invalid_field", "message": (problem.fields or {}).get(field, "Invalid.")})
        candidates.append((index, values.get("sku"), values.get("barcode")))

    def matched(field, requested):
        keys = sorted({value for value in requested if value})
        if not keys:
            return set()
        # Include archived products; a reviewer must not be told their identities are available.
        return set(frappe.get_all(PRODUCT, {"company": access.company_id, field: ["in", keys]}, pluck=field))

    taken_sku = matched("sku", (sku for _, sku, _ in candidates))
    barcodes = {barcode for _, _, barcode in candidates if barcode}
    taken_barcode = {code.casefold() for code in matched("barcode", barcodes)}
    unresolved = [code for code in barcodes if code.casefold() not in taken_barcode]
    taken_barcode.update(code.casefold() for code in matched("carton_barcode", unresolved))
    seen_sku: dict[str, int] = {}
    seen_barcode: dict[str, int] = {}
    for index, sku, barcode in candidates:
        if sku:
            if sku in taken_sku:
                errors.append({"row": index, "field": "sku", "reason": "existing_value", "message": "Already used in this company, including archived products."})
            elif sku in seen_sku:
                errors.append({"row": index, "field": "sku", "reason": "repeated_value", "related_row": seen_sku[sku],
                               "message": f"Repeats row {seen_sku[sku]}."})
            seen_sku.setdefault(sku, index)
        if barcode:
            barcode = barcode.casefold()
            if barcode in taken_barcode:
                errors.append({"row": index, "field": "barcode", "reason": "existing_value", "message": "Already used in this company."})
            elif barcode in seen_barcode:
                errors.append({"row": index, "field": "barcode", "reason": "repeated_value", "related_row": seen_barcode[barcode],
                               "message": f"Repeats row {seen_barcode[barcode]}."})
            seen_barcode.setdefault(barcode, index)
    errors.sort(key=lambda error: error["row"])
    bad_rows = {e["row"] for e in errors}
    return {"rows": len(rows), "valid": len(rows) - len(bad_rows), "errors": errors}


def export_products(payload):
    """Load selected rows again under the current staff permissions."""
    from base64 import b64encode
    from io import BytesIO
    from openpyxl import Workbook

    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    ids = payload.get("product_ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 5000:
        raise _invalid("product_ids", "Select 1 to 5000 products.")
    ids = list(dict.fromkeys(public_uuid(i, "product_id") for i in ids))
    rows = frappe.get_all(PRODUCT, {"company": access.company_id, "name": ["in", ids]},
                          ["name", "sku", "barcode", "item", "unit_code", "active"])
    if len(rows) != len(ids):
        raise AccessError("product_not_found", 404, "Selection changed.")
    products = {row.name: row for row in rows}
    names = dict(frappe.get_all("Item", {"name": ["in", [row.item for row in rows]]},
                                ["name", "item_name"], as_list=True))
    book = Workbook()
    sheet = book.active
    sheet.title = "SmartStock"
    sheet.sheet_view.rightToLeft = payload.get("locale") == "ar"
    headers = {"de": ["SKU", "Produkt", "Barcode", "Einheit", "Aktiv"],
               "ar": ["SKU", "المنتج", "الباركود", "الوحدة", "نشط"]}
    sheet.append(headers.get(payload.get("locale"), ["SKU", "Product", "Barcode", "Unit", "Active"]))
    for index, key in enumerate(ids, start=2):
        row = products[key]
        for column, value in enumerate((row.sku, names[row.item], row.barcode or "", row.unit_code), start=1):
            cell = sheet.cell(index, column, value)
            cell.data_type = "s"
            cell.number_format = "@"
        sheet.cell(index, 5, bool(row.active))
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    for column, width in zip("ABCDE", (24, 48, 28, 15, 12)):
        sheet.column_dimensions[column].width = width
    output = BytesIO()
    book.save(output)
    return {"file": b64encode(output.getvalue()).decode()}
