"""Order import: seller file to scoped orders, with review items and company-wide deduplication."""

import uuid
from typing import Any

import frappe

from smartstock import order_import_rules as rules
from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.receipt_rules import page_window

ORDER = "SmartStock Order"
REVIEW = "SmartStock Import Review"
PRODUCT = "SmartStock Company Product"
REVIEW_LIMIT = 100


def _invalid(field: str, message: str) -> AccessError:
    return AccessError("validation_error", 400, "Invalid request.", {field: message})


def _manager(company_id: str):
    access = require_company_access(company_id)
    if "manage_orders" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Order changes are not allowed.")
    return access


def import_orders(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "seller_account", "marketplace", "file_text", "dry_run"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    seller = payload.get("seller_account")
    if not isinstance(seller, str) or not rules.SELLER.match(seller.strip()):
        raise _invalid("seller_account", "Enter the seller account.")
    seller = seller.strip()
    marketplace = payload.get("marketplace")
    if not isinstance(marketplace, str) or not rules.MARKETPLACE.match(marketplace.strip().upper()):
        raise _invalid("marketplace", "Enter the marketplace code.")
    marketplace = marketplace.strip().upper()
    text = payload.get("file_text")
    if not isinstance(text, str):
        raise _invalid("file_text", "Send the file text.")
    dry_run = str(payload.get("dry_run", "0")) in ("1", "true", "True")
    try:
        parsed = rules.parse(text)
    except rules.FileError as problem:
        raise _invalid("file_text", str(problem)) from None
    access = _manager(company_id)
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)

    products: dict[str, tuple[str, bool]] = {
        r.sku.upper(): (r.name, bool(r.active)) for r in frappe.get_all(PRODUCT, {"company": access.company_id}, ["name", "sku", "active"])
    }
    batch = str(uuid.uuid4())
    problems: list[dict[str, Any]] = []  # row, order_id, key, reason, detail
    blocked: set[str] = set()
    for number, order_id, detail in parsed.malformed:
        key = rules.dedupe_key(access.company_id, seller, marketplace, order_id) if order_id else ""
        problems.append({"row": number, "order_id": order_id, "key": key, "reason": "malformed", "detail": detail})
        if key:
            blocked.add(key)
    new = duplicate = 0
    lines_new = 0
    for order_id, rows in parsed.orders.items():
        key = rules.dedupe_key(access.company_id, seller, marketplace, order_id)
        if frappe.db.exists(ORDER, {"dedupe_key": key}):
            duplicate += 1
            continue
        found, bad = [], False
        for row in rows:
            product = products.get(row.sku.upper())
            if not product:
                problems.append({"row": row.row, "order_id": order_id, "key": key, "reason": "unmapped_sku", "detail": f"No product with SKU {row.sku.upper()}."})
                bad = True
            elif not product[1]:
                problems.append({"row": row.row, "order_id": order_id, "key": key, "reason": "archived_sku", "detail": f"Product {row.sku.upper()} is archived."})
                bad = True
            else:
                found.append((product[0], row))
        if bad or key in blocked:
            blocked.add(key)
            continue
        new += 1
        lines_new += len(found)
        if not dry_run:
            frappe.get_doc(
                {
                    "doctype": ORDER,
                    "company": access.company_id,
                    "channel": rules.CHANNEL,
                    "seller_account": seller,
                    "marketplace": marketplace,
                    "external_order_id": order_id,
                    "dedupe_key": key,
                    "purchased_at": rows[0].purchased_at,
                    "status": "imported",
                    "source_ref": batch,
                    "imported_by": access.actor,
                    "lines": [{"product": p, "seller_sku": r.sku.upper(), "quantity": r.quantity} for p, r in found],
                }
            ).insert(ignore_permissions=True)
            for name in frappe.get_all(REVIEW, {"company": access.company_id, "dedupe_key": key, "status": "open"}, pluck="name"):
                frappe.db.set_value(REVIEW, name, "status", "resolved")
    review_orders = len(blocked)
    if not dry_run:
        for item in problems:
            filters = {"company": access.company_id, "dedupe_key": item["key"], "row_number": item["row"], "reason": item["reason"], "detail": item["detail"], "status": "open"}
            if frappe.db.exists(REVIEW, filters):
                continue
            frappe.get_doc(
                {"doctype": REVIEW, **filters, "external_order_id": item["order_id"], "source_ref": batch}
            ).insert(ignore_permissions=True)
        _record_audit(
            access.company_id, batch, f"import {seller} {marketplace}", access.actor, "orders_imported",
            {}, {"rows": parsed.rows, "new": new, "duplicate": duplicate, "review_orders": review_orders, "problems": len(problems)},
        )
    return {
        "source_ref": batch if not dry_run else None,
        "dry_run": dry_run,
        "rows": parsed.rows,
        "orders_new": new,
        "orders_duplicate": duplicate,
        "orders_review": review_orders,
        "lines_new": lines_new,
        "problems": [{k: v for k, v in p.items() if k != "key"} for p in problems[:REVIEW_LIMIT]],
        "problems_total": len(problems),
    }


def list_orders(company_id: str, page=None, page_size=None) -> dict[str, Any]:
    access = _manager(public_uuid(company_id, "company_id"))
    page, size, offset = page_window(page, page_size)
    total = frappe.db.count(ORDER, {"company": access.company_id})
    names = frappe.get_all(ORDER, {"company": access.company_id}, pluck="name", order_by="creation desc, name asc", limit_start=offset, limit_page_length=size)
    out = []
    for name in names:
        doc = frappe.get_doc(ORDER, name)
        out.append(
            {
                "order_id": doc.name,
                "channel": doc.channel,
                "seller_account": doc.seller_account,
                "marketplace": doc.marketplace,
                "external_order_id": doc.external_order_id,
                "status": doc.status,
                "source_ref": doc.source_ref,
                "lines": [{"product_id": line.product, "seller_sku": line.seller_sku, "quantity": line.quantity} for line in doc.lines],
            }
        )
    return {"orders": out, "page": page, "page_size": size, "total": total}


def list_import_reviews(company_id: str, status: str = "open") -> dict[str, Any]:
    access = _manager(public_uuid(company_id, "company_id"))
    if status not in ("open", "resolved"):
        raise _invalid("status", "Use open or resolved.")
    rows = frappe.get_all(
        REVIEW, {"company": access.company_id, "status": status},
        ["name", "external_order_id", "row_number", "reason", "detail", "source_ref"],
        order_by="creation desc, name asc", limit_page_length=REVIEW_LIMIT,
    )
    return {"reviews": [{"review_id": r.name, "external_order_id": r.external_order_id or "", "row": r.row_number, "reason": r.reason, "detail": r.detail or "", "source_ref": r.source_ref} for r in rows]}
