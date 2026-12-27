"""Order import: seller file to scoped orders, with review items and company-wide deduplication."""

import contextlib
import uuid
from typing import Any

import frappe

from smartstock import order_import_rules as rules
from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled
from smartstock.members import _record_audit
from smartstock.receipt_rules import page_window

ORDER = "SmartStock Order"
RESERVATION_GUARD_PROFILE = "smartstock_blind_count_reservation_guard"
ORDER_LINE = "SmartStock Order Line"
REVIEW = "SmartStock Import Review"
PRODUCT = "SmartStock Company Product"
REVIEW_LIMIT = 100
PREVIEW_KEY_BATCH = 200
PREVIEW_MISSING_LIMIT = 25
ORDER_STATUSES = frozenset({
    "imported", "confirmed", "shortage", "assembling", "picking", "picked", "return_pending",
    "partially_dispatched", "dispatched", "return_inspection", "partially_returned", "returned", "cancelled",
})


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
    mode = payload.get("dry_run", "0")
    normalized = str(mode).strip().lower() if isinstance(mode, (str, int)) else ""
    if normalized not in ("0", "1", "false", "true"):
        raise _invalid("dry_run", "Use true for a preview or false to save orders.")
    dry_run = normalized in ("1", "true")
    try:
        parsed = rules.parse(text)
    except rules.FileError as problem:
        raise _invalid("file_text", str(problem)) from None
    if not parsed.rows:
        message = "Add at least one order row below the column headers."
        raise AccessError("import_empty_rows", 400, message, {"file_text": message})
    access = _manager(company_id)
    # Only a save needs to serialize duplicate checks and writes with other imports.
    if not dry_run:
        frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    limit = int(frappe.db.get_value(COMPANY, access.company_id, "max_line_quantity") or 0)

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
    order_keys = {order_id: rules.dedupe_key(access.company_id, seller, marketplace, order_id) for order_id in parsed.orders}
    existing_preview = {}
    if dry_run:
        keys = list(order_keys.values())
        for start in range(0, len(keys), PREVIEW_KEY_BATCH):
            matches = frappe.get_all(
                ORDER, filters={"company": access.company_id, "dedupe_key": ["in", keys[start:start + PREVIEW_KEY_BATCH]]},
                fields=["dedupe_key", "seller_fingerprint"],
            )
            existing_preview.update((match.dedupe_key, match) for match in matches)
    new = duplicate = 0
    lines_new = 0
    missing_refs: list[str] = []
    for order_id, rows in parsed.orders.items():
        key = order_keys[order_id]
        # A waiter may have opened its snapshot during the permission check,
        # before the previous importer committed. A save must still read current rows.
        existing = existing_preview.get(key) if dry_run else frappe.db.get_value(
            ORDER, {"company": access.company_id, "dedupe_key": key}, ["name", "seller_fingerprint"], as_dict=True, for_update=True,
        )
        fingerprint = rules.order_fingerprint(rows)
        if existing:
            if key in blocked:
                continue
            if existing.seller_fingerprint == fingerprint:
                duplicate += 1
            else:
                blocked.add(key)
                detail = "Seller order changed." if existing.seller_fingerprint else "Original seller file cannot be verified."
                problems.append({"row": rows[0].row, "order_id": order_id, "key": key, "reason": "changed_order", "detail": detail})
            continue
        found, bad = [], False
        for row in rows:
            product = products.get(row.sku.upper())
            if limit and row.quantity > limit:
                problems.append({"row": row.row, "order_id": order_id, "key": key, "reason": "over_limit", "detail": f"The limit is {limit} pieces per line."})
                bad = True
            elif not product:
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
        if dry_run and len(missing_refs) < PREVIEW_MISSING_LIMIT:
            missing_refs.append(order_id)
        if not dry_run:
            recipient = _recipient(rows)
            frappe.get_doc(
                {
                    "doctype": ORDER,
                    "company": access.company_id,
                    "channel": rules.CHANNEL,
                    "seller_account": seller,
                    "marketplace": marketplace,
                    "external_order_id": order_id,
                    "dedupe_key": key,
                    "seller_fingerprint": fingerprint,
                    "purchased_at": rows[0].purchased_at,
                    "recipient_name": recipient.name if recipient else None,
                    "shipping_address": recipient.as_text() if recipient else None,
                    "status": "imported",
                    "source_ref": batch,
                    "imported_by": access.actor,
                    "lines": [{"product": p, "seller_sku": r.sku.upper(), "quantity": r.quantity} for p, r in found],
                }
            ).insert(ignore_permissions=True)
            frappe.db.set_value(REVIEW, {"company": access.company_id, "dedupe_key": key, "status": "open"}, "status", "resolved")
    review_orders = len(blocked)
    if not dry_run:
        for item in problems:
            filters = {"company": access.company_id, "dedupe_key": item["key"], "row_number": item["row"], "reason": item["reason"], "detail": item["detail"], "status": "open"}
            if frappe.db.get_value(REVIEW, filters, "name", for_update=True):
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
        **({"preview_missing_order_refs": missing_refs} if dry_run else {}),
    }


WAITING = ("imported", "shortage", "confirmed", "assembling", "picking", "picked",
           "partially_dispatched", "return_pending", "return_inspection")


def list_orders(company_id: str, page=None, page_size=None, order_reference=None, status=None, search=None, stage=None, order_id=None) -> dict[str, Any]:
    from smartstock import assembly_inspections, assembly_parts, shipments
    access = _manager(public_uuid(company_id, "company_id"))
    page, size, offset = page_window(page, page_size)
    filters = {"company": access.company_id}
    if order_id is not None:
        filters["name"] = public_uuid(order_id, "order_id")
    if order_reference is not None:
        if not isinstance(order_reference, str) or len(order_reference.strip()) > 60:
            raise _invalid("order_reference", "Enter an order reference of at most 60 characters.")
        reference = order_reference.strip()
        if reference:
            filters["external_order_id"] = reference
    if status is not None and status != "":
        if not isinstance(status, str) or status not in ORDER_STATUSES:
            raise _invalid("status", "Choose a valid order status.")
        filters["status"] = status
    if search or stage or filters.get("external_order_id", "").upper().startswith("SO-"):
        order = frappe.qb.DocType(ORDER)
        query = frappe.qb.from_(order).where(order.company == access.company_id)
        if "name" in filters:
            query = query.where(order.name == filters["name"])
        if "external_order_id" in filters:
            reference = filters.pop("external_order_id")
            query = query.where((order.external_order_id == reference) | (order.portal_reference == reference))
        if "status" in filters:
            query = query.where(order.status == filters["status"])
        if stage:
            query = query.where(order.status.isin(WAITING) if stage == "waiting" else order.status == stage)
        if search and search.strip():
            term = f"%{search.strip()}%"
            line = frappe.qb.DocType("SmartStock Order Line")
            matches = frappe.qb.from_(line).select(line.parent).where(line.seller_sku.like(term))
            customer = frappe.qb.DocType("SmartStock Sales Customer")
            buyers = (frappe.qb.from_(customer).select(customer.name)
                      .where((customer.company == access.company_id) & (customer.display_name.like(term) | customer.phone.like(term))))
            query = query.where(order.portal_reference.like(term) | order.status.like(term) | order.sales_customer.isin(buyers)
                                | order.sales_invoice.like(term) | order.delivery_note.like(term)
                                | order.external_order_id.like(term) | order.marketplace.like(term)
                                | order.seller_account.like(term) | order.name.isin(matches))
        from frappe.query_builder.functions import Count
        from pypika import Order
        total = query.select(Count(order.name)).run()[0][0]
        names = (query.select(order.name).orderby(order.creation, order=Order.desc)
                 .orderby(order.name).limit(size).offset(offset).run(pluck=True))
        filters["name"] = ["in", names]
        offset = 0
    else:
        total = frappe.db.count(ORDER, filters)
    rows = frappe.get_all(
        ORDER, filters,
        [
            "name", "portal_reference", "channel", "seller_account", "marketplace", "external_order_id", "marketplace_hold", "status",
            "order_source", "sales_customer", "customer_phone", "order_notes", "agreed_currency", "source_ref", "recipient_name", "shipping_address", "sales_order", "work_order", "sales_invoice",
            "credit_note", "delivery_return", "partial_return_id", "shortage",
        ],
        order_by="creation desc, name asc", limit_start=offset, limit_page_length=size,
    )
    names = [row.name for row in rows]
    lines_by_order = {}
    if names:
        # Scope children to the selected company's page, and keep each order's original line order.
        for line in frappe.get_all(
            ORDER_LINE, {"parent": ["in", names], "parenttype": ORDER, "parentfield": "lines"},
            ["parent", "product", "seller_sku", "quantity"], order_by="parent asc, idx asc",
        ):
            lines_by_order.setdefault(line.parent, []).append(
                {"product_id": line.product, "seller_sku": line.seller_sku, "quantity": line.quantity}
            )
    from smartstock import receivables
    by_order = {}
    for row in shipments.list_for_orders(access.company_id, names):
        by_order.setdefault(row.order, []).append(row)
    payments = receivables.balances(access.erpnext_company, rows, by_order, company_id=access.company_id)
    customers = {row.sales_customer for row in rows if row.sales_customer and not row.customer_phone}
    phones = dict(frappe.get_all("SmartStock Sales Customer",
                  {"company": access.company_id, "name": ["in", list(customers)]},
                  ["name", "phone"], as_list=True)) if customers else {}
    references = [row.sales_order for row in rows if row.sales_order and row.status in ("confirmed", "picked")]
    totals = {so.name: {"total": f"{so.grand_total:.2f}", "currency": so.currency}
              for so in frappe.get_all("Sales Order", {"company": access.erpnext_company, "docstatus": 1,
                                                       "name": ["in", references]},
                                       ["name", "grand_total", "currency"])
              if so.grand_total is not None and so.currency} if references else {}
    builds = assembly_parts.for_orders(access, [row.work_order for row in rows if row.work_order])
    out = []
    for doc in rows:
        out.append(
            {
                "order_id": doc.name, "display_code": doc.portal_reference,
                "channel": doc.channel,
                "seller_account": doc.seller_account,
                "marketplace": doc.marketplace,
                "external_order_id": doc.external_order_id,
                "marketplace_hold": doc.marketplace_hold or None,
                "status": doc.status,
                "source_ref": doc.source_ref,
                "order_source": getattr(doc, "order_source", None), "customer_phone": doc.customer_phone or phones.get(doc.sales_customer), "notes": getattr(doc, "order_notes", None),
                "currency": getattr(doc, "agreed_currency", None),
                "recipient_name": doc.recipient_name or "",
                "shipping_address": doc.shipping_address or "",
                "sales_order": doc.sales_order or None,
                "work_order": doc.work_order or None,
                "build": builds.get(doc.work_order),
                "sale": totals.get(doc.sales_order),
                "ready_for_pickup": assembly_inspections.ready_for_pickup(
                    access, doc, lines_by_order.get(doc.name, []), builds.get(doc.work_order)),
                "sales_invoice": doc.sales_invoice or None,
                "credit_note": doc.credit_note or None,
                "delivery_return": doc.delivery_return or None,
                "partial_return_id": doc.partial_return_id or None,
                "shipments": [shipments.public(row) for row in by_order.get(doc.name, [])],
                **payments.get(doc.name, receivables.EMPTY),
                "shortages": frappe.parse_json(doc.shortage) if doc.shortage else [],
                "lines": lines_by_order.get(doc.name, []),
            }
        )
    scope = {"company_id": access.company_id, "stage": "waiting"} if stage == "waiting" else {}
    return {**scope, "orders": out, "page": page, "page_size": size, "total": total}


def list_import_reviews(company_id: str, status: str = "open", page=None, page_size=None) -> dict[str, Any]:
    access = _manager(public_uuid(company_id, "company_id"))
    if status not in ("open", "resolved"):
        raise _invalid("status", "Use open or resolved.")
    page, size, offset = page_window(page, REVIEW_LIMIT if page_size in (None, "") else page_size)
    filters = {"company": access.company_id, "status": status}
    total = frappe.db.count(REVIEW, filters)
    rows = frappe.get_all(
        REVIEW, filters, ["name", "external_order_id", "row_number", "reason", "detail", "source_ref"],
        order_by="creation desc, name asc", limit_start=offset, limit_page_length=size,
    )
    return {
        "reviews": [{"review_id": r.name, "external_order_id": r.external_order_id or "", "row": r.row_number, "reason": r.reason, "detail": r.detail or "", "source_ref": r.source_ref} for r in rows],
        "page": page, "page_size": size, "total": total,
    }


def resolve_import_review(payload: dict[str, Any]) -> dict[str, Any]:
    """Close one open review row by hand, for example after the file was fixed outside the import."""
    unknown = sorted(set(payload) - {"company_id", "review_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    review_id = public_uuid(payload.get("review_id"), "review_id")
    row = frappe.db.get_value(REVIEW, review_id, ["company", "status", "external_order_id", "row_number", "reason"], as_dict=True)
    if not row or row.company != access.company_id:
        raise AccessError("review_not_found", 404, "Not found.")
    if row.status != "open":
        return {"review_id": review_id, "status": row.status}
    frappe.db.set_value(REVIEW, review_id, "status", "resolved")
    _record_audit(access.company_id, access.membership, f"import review {row.external_order_id or review_id}", access.actor, "review_resolved", {"status": "open", "row": row.row_number, "reason": row.reason}, {"status": "resolved"})
    return {"review_id": review_id, "status": "resolved"}


ORDER_STATES_OPEN = ("imported", "shortage")
LOCATION = "SmartStock Location"
WAREHOUSE = "SmartStock Warehouse"


def _recipient(rows: list) -> Any:
    """The one recipient of an order, from its first line that carries an address."""
    return next((row.recipient for row in rows if row.recipient), None)


def _address_html(text: str | None) -> str:
    """A Text Editor address block: one escaped line per row, never a raw value."""
    if not text:
        return ""
    return "<br>".join(frappe.utils.escape_html(line) for line in text.splitlines() if line.strip())


def _customer(company, seller: str, marketplace: str) -> str:
    name = f"{seller} {marketplace} channel"
    existing = frappe.db.exists("Customer", {"customer_name": name})
    if existing:
        return existing
    return (
        frappe.get_doc(
            {
                "doctype": "Customer",
                "customer_name": name,
                "customer_type": "Company",
                "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}),
                "territory": frappe.db.get_value("Territory", {"is_group": 0}),
            }
        )
        .insert(ignore_permissions=True)
        .name
    )


def _order_customer(access, order):
    if not order.sales_customer:
        return _customer(access.erpnext_company, order.seller_account, order.marketplace)
    if (order.base_currency or order.agreed_currency) != frappe.db.get_value("Company", access.erpnext_company, "default_currency"):
        raise AccessError("order_state", 409, "The company currency changed since this order was quoted.")
    customer = frappe.db.get_value("SmartStock Sales Customer", {"name": order.sales_customer, "company": access.company_id}, "erp_customer")
    if not customer:
        raise AccessError("quote_not_found", 409, "The quoted customer was not found in this company.")
    return customer


def _shelves(company_id: str) -> dict[str, dict]:
    """Active shelves of the company by ERPNext warehouse."""
    out: dict[str, dict] = {}
    for warehouse in frappe.get_all(WAREHOUSE, {"company": company_id, "active": 1}, pluck="name"):
        for row in frappe.get_all(LOCATION, {"warehouse": warehouse, "active": 1}, ["name", "location_code", "erpnext_warehouse"]):
            out[row.erpnext_warehouse] = {"location_id": row.name, "code": row.location_code}
    return out


def _allocate(item: str, needed: int, shelves: dict[str, dict], taken: dict, *, lock=True) -> tuple[list[tuple[str, int]], int]:
    """Take stock from the shelves with the most available first. Returns picks and the missing quantity."""
    # A locking read sees what the lock holder before us committed, not an older snapshot.
    bin_ = frappe.qb.DocType("Bin")
    bins = (
        frappe.qb.from_(bin_)
        .select(bin_.warehouse, bin_.actual_qty, bin_.reserved_stock)
        .where((bin_.item_code == item) & (bin_.warehouse.isin(list(shelves) or [""])))
    )
    bins = (bins.for_update() if lock else bins).run(as_dict=True)
    bins = [frappe._dict(b) for b in bins]
    free = sorted(
        ((int(b.actual_qty - (b.reserved_stock or 0)) - taken.get((item, b.warehouse), 0), b.warehouse) for b in bins),
        key=lambda x: (-x[0], shelves[x[1]]["code"]),
    )
    picks: list[tuple[str, int]] = []
    for available, warehouse in free:
        if available < 1:
            continue
        if needed <= 0:
            break
        take = min(available, needed)
        picks.append((warehouse, take))
        needed -= take
    return picks, needed


def _locked_order(access, order_id: str):
    order_id = public_uuid(order_id, "order_id")
    row = frappe.db.get_value(ORDER, {"name": order_id, "company": access.company_id}, ["name", "status"], as_dict=True, for_update=True)
    if not row:
        raise AccessError("order_not_found", 404, "The order was not found in this company.")
    return frappe.get_doc(ORDER, row.name), row.status


@contextlib.contextmanager
def _as_erpnext():
    """ERPNext checks Item read rights while it fills a Sales Order. The caller was already authorised above."""
    previous = (frappe.session.user, frappe.session.sid, frappe.session.data, frappe.local.form_dict)
    frappe.set_user("Administrator")
    try:
        yield
    finally:
        user, sid, data, form_dict = previous
        frappe.set_user(user)
        frappe.session.sid = sid
        frappe.session.data = data
        frappe.local.form_dict = form_dict


def confirm_order(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "order_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    require_marketplace_clearance(order)
    if status not in ORDER_STATES_OPEN:
        raise AccessError("order_state", 409, "This order cannot be confirmed in its current state.", {"order_id": f"The order is {status}."})
    if not frappe.get_single_value("Stock Settings", "enable_stock_reservation"):
        raise AccessError("reservation_disabled", 409, "Stock reservation is switched off on this site.")
    shelves = _shelves(access.company_id)
    guarded = rehearsal_movement_guard_enabled(access.company_id, RESERVATION_GUARD_PROFILE)
    eligible_by_product = {}
    # Plan every line before writing, so one shortage stops the whole order.
    plan, shortages = [], []
    taken: dict[str, int] = {}
    for line in order.lines:
        item, _unit = frappe.db.get_value(PRODUCT, line.product, ["item", "unit_code"])
        eligible = shelves
        if guarded:
            from smartstock.blind_count_allocation import available_reservation_shelves

            if line.product not in eligible_by_product:
                eligible_by_product[line.product] = available_reservation_shelves(access.company_id, line.product, shelves)
            eligible = eligible_by_product[line.product]
        # Earlier lines of the same order count as taken.
        picks, missing = _allocate(item, line.quantity, eligible, taken)
        if missing and len(eligible) < len(shelves):
            _, unrestricted_missing = _allocate(item, line.quantity, shelves, taken)
            if not unrestricted_missing:
                raise AccessError("count_reservation_blocked", 409, "Count protection leaves too few available units. No reservation was created.")
        for warehouse, qty in picks:
            taken[(item, warehouse)] = taken.get((item, warehouse), 0) + qty
        plan.append((line, item, picks))
        if missing:
            shortages.append({"product_id": line.product, "seller_sku": line.seller_sku, "missing": missing})
    if shortages:
        frappe.db.set_value(ORDER, order.name, {"status": "shortage", "shortage": frappe.as_json(shortages)})
        _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_shortage", {"status": status}, {"status": "shortage", "shortages": shortages})
        return {"order_id": order.name, "status": "shortage", "sales_order": None, "reservations": [], "shortages": shortages}
    today = frappe.utils.nowdate()
    erp_company = access.erpnext_company
    so = frappe.get_doc(
        {
            "doctype": "Sales Order",
            "company": erp_company,
            "customer": _order_customer(access, order),
            "ignore_pricing_rule": int(bool(order.agreed_currency)),
            "transaction_date": today,
            "delivery_date": frappe.utils.add_days(today, 7),
            "po_no": order.external_order_id,
            "shipping_address": _address_html(order.shipping_address) or None,
            "selling_price_list": frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Standard Selling",
            "items": [
                {"item_code": item, "qty": qty, "warehouse": warehouse, "rate": line.agreed_rate or 0, "reserve_stock": 1, "delivery_date": frappe.utils.add_days(today, 7)}
                for line, item, picks in plan
                for warehouse, qty in picks
            ],
        }
    )
    with _as_erpnext():
        from smartstock.commerce import apply_rate
        apply_rate(so, order)
        so.flags.ignore_permissions = True
        so.insert()
        so.submit()
    reserved = frappe.db.count("Stock Reservation Entry", {"voucher_type": "Sales Order", "voucher_no": so.name, "docstatus": 1})
    if not reserved:
        so.reload()
        with _as_erpnext():
            so._create_stock_reservation_entries(notify=False)
    entries = frappe.get_all(
        "Stock Reservation Entry",
        {"voucher_type": "Sales Order", "voucher_no": so.name, "docstatus": 1},
        ["warehouse", "item_code", "reserved_qty"],
    )
    if sum(e.reserved_qty for e in entries) != sum(line.quantity for line in order.lines):
        raise AccessError("reservation_failed", 409, "The full quantity could not be reserved.")
    frappe.db.set_value(ORDER, order.name, {"status": "confirmed", "sales_order": so.name, "shortage": None})
    shelf_of = _shelves(access.company_id)
    result = [
        {"location_id": shelf_of[e.warehouse]["location_id"], "location_code": shelf_of[e.warehouse]["code"], "quantity": str(int(e.reserved_qty))}
        for e in entries
    ]
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_confirmed", {"status": status}, {"status": "confirmed", "sales_order": so.name})
    return {"order_id": order.name, "status": "confirmed", "sales_order": so.name, "reservations": result, "shortages": []}


def require_marketplace_clearance(order) -> None:
    if order.marketplace_hold or (order.dedupe_key and frappe.db.get_value(
        REVIEW, {"company": order.company, "dedupe_key": order.dedupe_key, "reason": "changed_order", "status": "open"},
        "name", for_update=True,
    )):
        raise AccessError("marketplace_hold", 409, "The marketplace update must be reconciled before fulfillment.")


def cancel_order(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "order_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    if status == "cancelled":
        return {"order_id": order.name, "status": "cancelled"}
    if status in ("partially_dispatched", "dispatched"):
        raise AccessError("order_state", 409, "A dispatched order is corrected with a return, not a cancel.")
    if status == "return_pending":
        return {"order_id": order.name, "status": status}
    if status == "assembling":
        raise AccessError("order_state", 409, "Cancel the build first, or complete it.")
    if status in ("return_inspection", "partially_returned", "returned"):
        raise AccessError("order_state", 409, "This order was returned after dispatch.")
    if order.sales_order and frappe.db.get_value("Sales Order", order.sales_order, "advance_paid"):
        raise AccessError("advance_active", 409, "Reverse the advance before cancellation.")
    if status in ("picked", "picking"):
        # The pieces are still in staging and stay unavailable until their return is confirmed.
        frappe.db.set_value(ORDER, order.name, {"status": "return_pending"})
        _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_return_requested", {"status": status}, {"status": "return_pending"})
        return {"order_id": order.name, "status": "return_pending"}
    if status == "confirmed" and order.sales_order:
        from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
            cancel_stock_reservation_entries,
        )

        with _as_erpnext():
            cancel_stock_reservation_entries(voucher_type="Sales Order", voucher_no=order.sales_order, notify=False)
            so = frappe.get_doc("Sales Order", order.sales_order)
            if so.docstatus == 1:
                so.flags.ignore_permissions = True
                so.cancel()
    frappe.db.set_value(ORDER, order.name, {"status": "cancelled", "shortage": None})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_cancelled", {"status": status}, {"status": "cancelled"})
    return {"order_id": order.name, "status": "cancelled"}
