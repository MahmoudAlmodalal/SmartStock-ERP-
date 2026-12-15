"""Order-specific assembly specifications. Native BOM and Work Order own execution."""
from collections import Counter, defaultdict

import frappe

from smartstock import assembly_parts
from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.orders import ORDER, PRODUCT, _allocate, _as_erpnext, _invalid, _shelves


def authorized(company, *permissions):
    access = require_company_access(public_uuid(company, "company_id"))
    if not set(permissions).intersection(access.capabilities):
        raise AccessError("permission_denied", 403, "PC build access required.")
    return access


def workspace(company_id):
    access = authorized(company_id, "configure_pc", "assemble_pc")
    configure = "configure_pc" in access.capabilities
    statuses = ["assembling"] if "assemble_pc" in access.capabilities else []
    if configure:
        statuses.extend(["imported", "shortage"])
    orders = frappe.get_all(ORDER, {"company": company_id, "status": ["in", statuses]},
                            ["name", "portal_reference", "external_order_id", "recipient_name", "work_order", "pc_configuration",
                             "agreed_currency", "marketplace_hold", "locked_rate", "base_currency"], order_by="creation desc")
    if "manage_orders" not in access.capabilities:
        orders = [o for o in orders if not o.work_order or o.pc_configuration]
    builds = assembly_parts.for_orders(access, [o.work_order for o in orders if o.work_order])
    lines = defaultdict(list)
    if orders:
        for row in frappe.get_all("SmartStock Order Line", {"parent": ["in", [o.name for o in orders]]},
                                  ["parent", "product", "quantity", "agreed_rate"]):
            lines[row.parent].append(row)
    products = frappe.get_all(PRODUCT, {"company": company_id, "active": 1},
                              ["name", "item", "sku", "approved_rate", "sales_rate"], order_by="sku")
    items = {i.name: i for i in frappe.get_all("Item", {"name": ["in", [p.item for p in products] or [""]],
             "disabled": 0, "is_stock_item": 1}, ["name", "has_serial_no", "has_batch_no", "item_name"])}
    mapped = {p.name: p for p in products if p.item in items}
    result = []
    for order in orders:
        rows = lines[order.name]
        if len(rows) != 1 or rows[0].quantity != 1 or order.marketplace_hold:
            continue
        product = mapped.get(rows[0].product)
        if not product or not items[product.item].has_serial_no or items[product.item].has_batch_no:
            continue
        result.append({"order_id": order.name, "display_code": order.portal_reference, "reference": order.external_order_id, "sku": product.sku,
                       "customer": order.recipient_name if configure else None,
                       "price": (rows[0].agreed_rate or product.sales_rate) if configure else None,
                       "base_currency": order.base_currency, "locked_rate": str(order.locked_rate or ""),
                       "currency": order.agreed_currency, "components": frappe.parse_json(order.pc_configuration or "[]"),
                       "build": builds.get(order.work_order)})
    available = Counter()
    catalog = []
    if configure:
        shelves = _shelves(company_id)
        for row in frappe.get_all("Bin", {"warehouse": ["in", list(shelves) or [""]]},
                                  ["item_code", "actual_qty", "reserved_stock"]):
            available[row.item_code] += max(0, int(row.actual_qty - (row.reserved_stock or 0)))
        catalog = [{"product_id": p.name, "sku": p.sku, "name": items[p.item].item_name,
                    "available": available[p.item], **({"cost": p.approved_rate or None} if access.can_view_profit else {})}
                   for p in mapped.values()]
    customers = frappe.get_all("SmartStock Sales Customer", {"company": company_id},
                               ["name", "display_name"], order_by="display_name") if configure else []
    devices = [{"product_id": p.name, "sku": p.sku, "price": p.sales_rate} for p in mapped.values()
               if configure and p.sales_rate and items[p.item].has_serial_no and not items[p.item].has_batch_no]
    return {"orders": result, "products": catalog, "customers": customers, "devices": devices,
            "base": frappe.get_cached_value("Company", access.erpnext_company, "default_currency")}


def create_order(payload):
    """Use the quote workflow without granting general quote or order permissions."""
    from smartstock import quotes

    access = authorized(payload.get("company_id"), "configure_pc")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    product = public_uuid(payload.get("product_id"), "product_id")
    item = frappe.db.get_value(PRODUCT, {"company": access.company_id, "name": product, "active": 1}, "item")
    if not item or not frappe.db.exists("Item", {"name": item, "disabled": 0, "is_stock_item": 1,
                                                "has_serial_no": 1, "has_batch_no": 0}):
        raise _invalid("product_id", "Select a serialized finished product.")
    quote = quotes._create_quote(access, {
        "operation_ref": public_uuid(payload.get("operation_ref"), "operation_ref"),
        "customer_id": payload.get("customer_id"), "valid_until": frappe.utils.today(),
        "currency": frappe.get_cached_value("Company", access.erpnext_company, "default_currency"),
        "lines": [{"product_id": product, "quantity": 1}],
    })
    return quotes._convert_quote(access, {"quote_id": quote["quote_id"]})


def configure(access, order, item, raw, save_only):
    from smartstock.assembly import ASSEMBLY_COUNT_GUARD_PROFILE, _release
    from smartstock.blind_count_allocation import available_reservation_shelves
    from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled

    if order.lines[0].quantity != 1 or not frappe.db.exists("Item", {"name": item, "disabled": 0,
            "is_stock_item": 1, "has_serial_no": 1, "has_batch_no": 0}) or not frappe.db.exists(
            PRODUCT, {"company": access.company_id, "name": order.lines[0].product, "active": 1}):
        raise _invalid("order_id", "Select one active serialized PC.")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
        raise _invalid("components", "Choose 1 to 100 component rows.")
    totals = Counter()
    for row in raw:
        if not isinstance(row, dict) or set(row) != {"product_id", "quantity"} or type(row["quantity"]) is not int or row["quantity"] < 1:
            raise _invalid("components", "Use whole positive component quantities.")
        totals[public_uuid(row["product_id"], "product_id")] += row["quantity"]
    spec, materials = [], []
    for key, qty in sorted(totals.items()):
        code = frappe.db.get_value(PRODUCT, {"name": key, "company": access.company_id, "active": 1}, "item")
        if not code or code == item or qty > 1000 or not frappe.db.exists("Item", {"name": code, "disabled": 0, "is_stock_item": 1}):
            raise _invalid("components", "Choose active stock components distinct from the PC.")
        spec.append({"product_id": key, "quantity": qty})
        materials.append({"item_code": code, "qty": qty, "do_not_explode": 1})
    frappe.db.set_value(ORDER, order.name, "pc_configuration", frappe.as_json(spec))
    if save_only:
        return {"status": "saved", "work_order": None, "shortages": []}
    # Check all requirements before BOM costing, including parts with no prior receipts.
    # Native Work Order release checks the generated requirements again under the lock.
    shelves = _shelves(access.company_id)
    guarded = rehearsal_movement_guard_enabled(access.company_id, ASSEMBLY_COUNT_GUARD_PROFILE)
    shortages = []
    for part, material in zip(spec, materials, strict=True):
        eligible = available_reservation_shelves(access.company_id, part["product_id"], shelves) if guarded else shelves
        code, qty = material["item_code"], material["qty"]
        _, missing = _allocate(code, qty, eligible, {})
        if missing:
            shortages.append({"item_code": code, "required": qty, "missing": missing, "available": qty - missing})
    if shortages:
        return {"status": "awaiting_stock", "work_order": None, "shortages": shortages}
    frappe.db.savepoint("custom_build")
    try:
        with _as_erpnext():
            original = frappe.db.get_value("Item", item, "default_bom", for_update=True)
            bom = frappe.get_doc({"doctype": "BOM", "company": access.erpnext_company, "item": item,
                                  "quantity": 1, "is_default": 0, "items": materials,
                                  "description": f"SmartStock PC {order.name}"})
            bom.insert()
            bom.submit()
            # ERPNext promotes the first submitted BOM even when is_default was false.
            if frappe.db.get_value("Item", item, "default_bom") == bom.name:
                frappe.db.set_value("Item", item, "default_bom", original)
                frappe.db.set_value("BOM", bom.name, "is_default", 0)
        result = _release(access, bom.name, 1)
        if result["shortages"]:
            for row in result["shortages"]:
                row["required"] = next(m["qty"] for m in materials if m["item_code"] == row["item_code"])
                row["available"] = row["required"] - row["missing"]
            frappe.db.rollback(save_point="custom_build")
        return result
    except Exception:
        frappe.db.rollback(save_point="custom_build")
        raise
