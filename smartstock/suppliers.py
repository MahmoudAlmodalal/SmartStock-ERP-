"""Suppliers: a company-scoped list, the first step toward purchasing (BUY-001)."""

import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import frappe

from smartstock import payables, commerce
from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled
from smartstock.members import _record_audit
from smartstock.catalog import PRODUCT
from smartstock.locations import LOCATION, WAREHOUSE
from smartstock.orders import _as_erpnext, _invalid
from smartstock.receipts import count_rehearsal_receipts_enabled

SUPPLIER = "SmartStock Supplier"
RETURN_COUNT_GUARD_PROFILE = "smartstock_blind_count_supplier_return_guard"
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")


def _manager(company_id: str):
    access = require_company_access(company_id)
    if "manage_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Supplier changes are not allowed.")
    return access


def _row(name: str) -> dict[str, Any]:
    r = frappe.db.get_value(SUPPLIER, name, ["supplier_name", "email", "active"], as_dict=True)
    return {"supplier_id": name, "name": r.supplier_name, "email": r.email or "", "active": bool(r.active)}


def list_suppliers(company_id: str) -> dict[str, Any]:
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "view_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Not allowed.")
    names = frappe.get_all(SUPPLIER, {"company": access.company_id, "active": 1}, pluck="name", order_by="creation asc")
    return {"suppliers": [_row(name) for name in names]}


def add_supplier(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "name", "email"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 140:
        raise _invalid("name", "Use 1 to 140 characters.")
    name = name.strip()
    email = payload.get("email", "")
    if not isinstance(email, str) or len(email.strip()) > 140:
        raise _invalid("email", "Use up to 140 characters.")
    email = email.strip()
    if email and not EMAIL.match(email):
        raise _invalid("email", "Enter an email address.")
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    if frappe.db.exists(SUPPLIER, {"company": access.company_id, "supplier_name": name, "active": 1}):
        raise _invalid("name", "This supplier already exists.")
    doc = frappe.get_doc({"doctype": SUPPLIER, "company": access.company_id, "supplier_name": name, "email": email, "active": 1}).insert(ignore_permissions=True)
    _record_audit(access.company_id, access.membership, f"supplier {name}", access.actor, "supplier_added", {}, {"name": name, "email": email})
    return _row(doc.name)


SUPPLIER_ORDER = "SmartStock Supplier Order"
SUPPLIER_RECEIPT = "SmartStock Supplier Receipt"


def list_supplier_orders(company_id: str, order_id: str | None = None) -> dict[str, Any]:
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "view_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Not allowed.")
    currency = _price_agreement_currency(access)
    options = {"pricing_currency": currency} if currency else {}
    proposal_profile = frappe.conf.get(SUPPLIER_PRICE_PROPOSAL_PROFILE)
    if currency and isinstance(proposal_profile, dict) and proposal_profile.get(access.company_id) is True:
        options["amendment_proposals"] = True
    with_finance = "manage_invoices" in access.capabilities
    filters = {"company": access.company_id}
    if order_id is not None:
        filters["name"] = public_uuid(order_id, "order_id")
    named = frappe.get_all(SUPPLIER_ORDER, filters=filters,
                           fields=["name", "agreed_currency"] if with_finance else ["name"], order_by="creation asc")
    names = [row.name for row in named]
    if not names:
        return {"orders": [], **options}
    # Fetch only the searchable movement identifiers, not each receipt's details.
    movements: dict[str, list[str]] = {}
    receipt = frappe.qb.DocType(SUPPLIER_RECEIPT)
    order = frappe.qb.DocType(SUPPLIER_ORDER)
    query = (frappe.qb.from_(receipt).join(order).on(receipt.order == order.name)
             .select(receipt.order, receipt.stock_entry).where(order.company == access.company_id))
    if order_id is not None:
        query = query.where(order.name == names[0])
    rows = query.orderby(receipt.creation, receipt.name).run(as_dict=True)
    for row in rows:
        if row.stock_entry:
            movements.setdefault(row.order, []).append(row.stock_entry)
    orders = []
    for name in names:
        row = _order_row(name, with_payments=with_finance, with_products=False)
        row["receipt_stock_entries"] = movements.get(name, [row["stock_entry"]] if row["stock_entry"] else [])
        orders.append(row)
    _add_line_labels(access.company_id, orders)
    if with_finance:
        from smartstock.supplier_partial_bills import browser_review_enabled

        _add_price_agreement_summaries(orders, {row.name: row.agreed_currency for row in named if row.agreed_currency})
        if browser_review_enabled(access):
            for row in orders:
                if row["status"] in {"partial", "received"} and not any(row[key] for key in ("invoice_reference", "invoice_amount", "purchase_invoice")):
                    row["partial_bill_review_available"] = True
    return {"orders": orders, **options}


def _add_line_labels(company_id: str, orders: list[dict[str, Any]]) -> None:
    """Resolve order-line product names in one company-scoped read, including archived products."""
    ids = sorted({line["product_id"] for row in orders for line in row["lines"]})
    if not ids:
        return
    product, item = frappe.qb.DocType(PRODUCT), frappe.qb.DocType("Item")
    rows = (frappe.qb.from_(product).left_join(item).on(item.name == product.item)
            .select(product.name, product.sku, item.item_name, item.has_serial_no, item.has_batch_no)
            .where((product.company == company_id) & product.name.isin(ids)).run(as_dict=True))
    flags = {row.name: (bool(row.has_serial_no), bool(row.has_batch_no)) for row in rows}
    labels = {row.name: (row.sku, row.item_name) for row in rows}
    for row in orders:
        for line in row["lines"]:
            if any(flags.get(line["product_id"], ())):
                line["has_serial_no"], line["has_batch_no"] = flags[line["product_id"]]
            line["sku"], line["product_name"] = labels.get(line["product_id"], (None, None))


MAX_ORDER_LINES = 20
SUPPLIER_PRICE_AGREEMENT_PROFILE = "smartstock_supplier_price_agreement"
SUPPLIER_PRICE_PROPOSAL_PROFILE = "smartstock_supplier_amendment_proposals"
ORDER_RATE = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,4})?")


def _price_agreement_currency(access) -> str | None:
    profile = frappe.conf.get(SUPPLIER_PRICE_AGREEMENT_PROFILE)
    if (not {"manage_catalog", "manage_invoices"}.issubset(access.capabilities)
        or not isinstance(profile, dict) or profile.get(access.company_id) is not True):
        return None
    currency = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    return currency if isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency) else None


def _agreed_rate(value: object) -> str:
    if not isinstance(value, str) or ORDER_RATE.fullmatch(value) is None or Decimal(value) <= 0:
        raise _invalid("agreed_unit_rate", "Enter a positive decimal unit price with up to four fractional digits.")
    return format(Decimal(value).normalize(), "f")


def _stored_agreements(order_name: str, *, for_update: bool = True) -> dict[str, str]:
    rows = frappe.db.get_values("SmartStock Supplier Order Line", {"parent": order_name, "parenttype": SUPPLIER_ORDER},
                               ["product", "agreed_unit_rate"], as_dict=True, order_by="idx asc", for_update=for_update)
    return _exact_agreements(rows)


def _exact_agreements(rows) -> dict[str, str]:
    agreements = {row.product: row.agreed_unit_rate for row in rows if row.agreed_unit_rate}
    if not agreements or len(agreements) != len(rows):
        raise AccessError("receipt_agreement_mismatch", 409, "The original line prices could not be verified.")
    return agreements


def _parse_lines(payload: dict[str, Any], *, priced: bool = False) -> tuple[list[tuple[str, int]], dict[str, str]]:
    """Either one product and quantity, or a `lines` list of up to 20 distinct products."""
    if "lines" in payload:
        if "product_id" in payload or "quantity" in payload:
            raise _invalid("lines", "Send either lines or product_id and quantity, not both.")
        raw = payload.get("lines")
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ORDER_LINES:
            raise _invalid("lines", f"Send 1 to {MAX_ORDER_LINES} lines.")
    else:
        raw = [{"product_id": payload.get("product_id"), "quantity": payload.get("quantity")}]
    parsed: list[tuple[str, int]] = []
    rates = {}
    seen: set[str] = set()
    allowed = {"product_id", "quantity", "agreed_unit_rate"} if priced else {"product_id", "quantity"}
    if "currency" in payload:
        if priced:
            raise _invalid("currency", "Choose either purchase costs or agreed rates.")
        allowed.add("unit_cost")
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) != allowed:
            raise _invalid("lines", "Enter product, quantity and, for priced drafts, an agreed price on each line.")
        product_id = public_uuid(entry.get("product_id"), "product_id")
        quantity = entry.get("quantity")
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1 or quantity > 1000000:
            raise _invalid("quantity", "Send a whole number from 1 to 1000000.")
        if product_id in seen:
            raise _invalid("lines", "Each product can appear once.")
        seen.add(product_id)
        parsed.append((product_id, quantity))
        if priced:
            rates[product_id] = _agreed_rate(entry["agreed_unit_rate"])
    return parsed, rates


def _costs(name):
    return {r.product: Decimal(str(r.unit_cost)) for r in frappe.get_all(
        "SmartStock Supplier Order Line", filters={"parent": name, "parenttype": SUPPLIER_ORDER},
        fields=["product", "unit_cost"]) if r.unit_cost}


def create_supplier_order(payload: dict[str, Any]) -> dict[str, Any]:
    """A draft supplier order: supplier and one or more product lines. No receipt or payable yet."""
    unknown = sorted(set(payload) - {"company_id", "supplier_id", "product_id", "quantity", "lines", "operation_reference", "currency", "agreed_currency"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    supplier_id = public_uuid(payload.get("supplier_id"), "supplier_id")
    reference = public_uuid(payload["operation_reference"], "operation_reference") if "operation_reference" in payload else None
    priced = "agreed_currency" in payload
    agreement = payload.get("agreed_currency")
    if priced and (not isinstance(agreement, str) or re.fullmatch(r"[A-Z]{3}", agreement) is None or "lines" not in payload or not reference):
        raise _invalid("agreed_currency", "A priced draft requires a currency, explicit lines and an operation reference.")
    parsed, rates = _parse_lines(payload, priced=priced)
    currency = payload.get("currency")
    costs = {r["product_id"]: commerce.amount(r.get("unit_cost"), "unit_cost") for r in payload.get("lines", []) if currency or "unit_cost" in r}
    if bool(currency) != bool(costs):
        raise _invalid("currency", "Specify a currency and all purchase costs together.")
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    if reference:
        # Use a current read after locking; the permission check may have opened an older snapshot.
        prior = frappe.db.get_value(SUPPLIER_ORDER, {"company": access.company_id, "draft_reference": reference},
                                    ["name", "supplier", "transaction_currency", "agreed_currency"], as_dict=True, for_update=True)
        if prior:
            if prior.agreed_currency and "manage_invoices" not in access.capabilities:
                raise AccessError("permission_denied", 403, "Agreement details are limited to finance staff.")
            if (prior.supplier != supplier_id or dict(_lines(prior.name, for_update=True)) != dict(parsed)
                or (prior.agreed_currency or None) != agreement
                or (prior.transaction_currency or None) != currency or _costs(prior.name) != costs
                or (priced and _stored_agreements(prior.name) != rates)):
                raise AccessError("idempotency_conflict", 409, "This reference was already used for a different supplier order.")
            return _order_row(prior.name, for_update=True, with_agreement=priced)
    if priced:
        company_currency = _price_agreement_currency(access)
        if not company_currency:
            raise AccessError("permission_denied", 403, "Price agreements are not enabled for this member.")
        if agreement != company_currency:
            raise _invalid("agreed_currency", "Use the receiving company's currency.")
    supplier = frappe.db.get_value(SUPPLIER, supplier_id, ["company", "active", "supplier_name"], as_dict=True, for_update=True)
    if not supplier or supplier.company != access.company_id or not supplier.active:
        raise _invalid("supplier_id", "Choose an active supplier of this company.")
    lines: list[tuple[str, int, str]] = []
    for product_id, quantity in parsed:
        product = frappe.db.get_value(PRODUCT, product_id, ["company", "active", "sku"], as_dict=True, for_update=True)
        if not product or product.company != access.company_id or not product.active:
            raise _invalid("product_id", "Choose an active product of this company.")
        lines.append((product_id, quantity, product.sku))
    config = commerce.settings(access) if currency else {}
    fx = commerce.rate(config, currency, buying=True) if currency else None
    doc = frappe.get_doc(
        {
            "doctype": SUPPLIER_ORDER, "transaction_currency": currency,
            "locked_rate": fx, "base_currency": config.get("base_currency"),
            "company": access.company_id,
            "supplier": supplier_id,
            "product": lines[0][0],
            "quantity": lines[0][1],
            "lines": [{"product": p, "quantity": q, "unit_cost": costs.get(p), "agreed_unit_rate": rates.get(p)} for p, q, _ in lines],
            "agreed_currency": agreement,
            "status": "draft",
            "draft_reference": reference,
        }
    ).insert(ignore_permissions=True)
    evidence = [{"sku": s, "quantity": q, **({"agreed_unit_rate": rates[p]} if priced else {})} for p, q, s in lines]
    _record_audit(access.company_id, access.membership, f"supplier order {supplier.supplier_name}", access.actor, "supplier_order_created", {}, {"supplier": supplier.supplier_name, "lines": evidence, "sku": lines[0][2], "quantity": sum(q for _, q, _ in lines), **({"agreed_currency": agreement} if priced else {})})
    return _order_row(doc.name, with_agreement=priced)


def _lines(order_name: str, *, for_update: bool = False) -> list[tuple[str, int]]:
    """The order lines. Orders made before multi-line support have none and use the header product."""
    rows = frappe.db.get_values("SmartStock Supplier Order Line", {"parent": order_name, "parenttype": SUPPLIER_ORDER},
                               ["product", "quantity"], as_dict=True, order_by="idx asc", for_update=for_update)
    if rows:
        return [(r.product, int(r.quantity)) for r in rows]
    header = frappe.db.get_value(SUPPLIER_ORDER, order_name, ["product", "quantity"], as_dict=True, for_update=for_update)
    return [(header.product, int(header.quantity))]


def _receipts(order_name: str, *, for_update: bool = False) -> list[dict[str, Any]]:
    """Every receipt of the order: location, stock entry, reference and {product: quantity}.
    Orders received before partial receipts have no receipt rows; they count as one receipt of every line."""
    import json

    rows = frappe.db.get_values(SUPPLIER_RECEIPT, {"order": order_name}, ["location", "stock_entry", "reference", "lines_json", "tracking_json"],
                               as_dict=True, order_by="creation asc", for_update=for_update)
    if rows:
        return [{"location": r.location, "stock_entry": r.stock_entry, "reference": r.reference, "tracking": json.loads(r.tracking_json or "{}"), "lines": {p: int(q) for p, q in json.loads(r.lines_json).items()}} for r in rows]
    header = frappe.db.get_value(SUPPLIER_ORDER, order_name, ["status", "location", "stock_entry"], as_dict=True, for_update=for_update)
    if header.stock_entry and header.status in ("received", "returned"):
        return [{"location": header.location, "stock_entry": header.stock_entry, "reference": None, "lines": dict(_lines(order_name, for_update=for_update))}]
    return []


def list_supplier_receipts(company_id: str, order_id: str) -> dict[str, Any]:
    """Read the original receipts of one authorized supplier order, even after a return."""
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "view_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Not allowed.")
    order_id = public_uuid(order_id, "order_id")
    if not frappe.db.exists(SUPPLIER_ORDER, {"name": order_id, "company": access.company_id}):
        raise AccessError("order_not_found", 404, "The supplier order was not found in this company.")

    locations: dict[str, dict[str, Any]] = {}
    products: dict[str, str | None] = {}
    currency = (frappe.db.get_value("Company", access.erpnext_company, "default_currency")
                if "manage_invoices" in access.capabilities else None)
    show_preview_lines = bool(currency and _supplier_bill_preview_enabled(access.company_id))
    rows = []
    for receipt in _receipts(order_id):
        location_id = receipt["location"]
        if location_id not in locations:
            shelf = frappe.db.get_value(LOCATION, location_id, ["location_code", "warehouse"], as_dict=True) if location_id else None
            warehouse = frappe.db.get_value(WAREHOUSE, {"name": shelf.warehouse, "company": access.company_id}, "warehouse") if shelf else None
            locations[location_id] = {
                "warehouse_name": frappe.db.get_value("Warehouse", warehouse, "warehouse_name") if warehouse else None,
                "location_code": shelf.location_code if warehouse else None,
            }
        lines = []
        for product_id, quantity in receipt["lines"].items():
            if product_id not in products:
                products[product_id] = frappe.db.get_value(PRODUCT, {"name": product_id, "company": access.company_id}, "sku")
            serials = receipt.get("tracking", {}).get(product_id, {}).get("serial_numbers")
            lines.append({"product_id": product_id, "sku": products[product_id], "quantity": quantity,
                          **({"serial_numbers": serials} if serials else {})})
        row = {"stock_entry": receipt["stock_entry"], "reference": receipt["reference"], "location_id": location_id,
               **locations[location_id], "lines": lines}
        if currency:
            try:
                if show_preview_lines:
                    native_lines = payables.posted_receipt_bill_lines(access, [receipt], for_update=False)
                    amount = sum((line["qty"] * line["rate"] for line in native_lines), Decimal(0)).quantize(payables.CENT)
                else:
                    amount = payables.posted_receipt_total(access, [receipt], for_update=False)
            except AccessError as error:
                if error.code != "payables_configuration":
                    raise
                row["posted_cost_unavailable"] = True
            else:
                row["posted_cost"] = {"amount": str(amount), "currency": currency}
                if show_preview_lines:
                    row["bill_preview_lines"] = [{"receipt_line_id": line["receipt_line_id"],
                                                  "quantity": int(line["qty"]), "unit_rate": str(line["rate"]),
                                                  "sku": products.get(line["product_id"])}
                                                 for line in native_lines]
        rows.append(row)
    return {"receipts": rows}


def _received(order_name: str, *, for_update: bool = False) -> dict[str, int]:
    total: dict[str, int] = {}
    for receipt in _receipts(order_name, for_update=for_update):
        for product, quantity in receipt["lines"].items():
            total[product] = total.get(product, 0) + quantity
    return total


def _show_price_agreement(result, currency, name, *, for_update=False, prefetched=None):
    if not currency:
        return
    try:
        if not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None:
            raise ValueError("Invalid historical currency")
        rates = _stored_agreements(name, for_update=for_update) if prefetched is None else _exact_agreements(prefetched)
        if set(rates) != {line["product_id"] for line in result["lines"]}:
            raise ValueError("Historical order lines do not match")
        verified = {product: _agreed_rate(rate) for product, rate in rates.items()}
    except (AccessError, ValueError):
        result["agreement_unavailable"] = True
        return
    result["agreed_currency"] = currency
    for line in result["lines"]:
        line["agreed_unit_rate"] = verified[line["product_id"]]


def _add_price_agreement_summaries(orders, currencies):
    """Read priced lines together, using only previously selected company order IDs."""
    if not currencies:
        return
    found = frappe.db.get_values("SmartStock Supplier Order Line", {"parent": ["in", list(currencies)], "parenttype": SUPPLIER_ORDER},
                                ["parent", "product", "agreed_unit_rate"], as_dict=True)
    grouped = {name: [] for name in currencies}
    for row in found:
        if row.parent in grouped:
            grouped[row.parent].append(row)
    for order in orders:
        name = order["order_id"]
        if name in currencies:
            _show_price_agreement(order, currencies[name], name, prefetched=grouped[name])


def _order_row(name: str, *, with_payments: bool = False, with_agreement: bool = False, for_update: bool = False,
               with_products: bool = True) -> dict[str, Any]:
    r = frappe.db.get_value(SUPPLIER_ORDER, name, ["agreed_currency", "transaction_currency", "base_currency", "locked_rate", "company", "supplier", "product", "quantity", "status", "location", "stock_entry", "return_stock_entry", "invoice_amount", "invoice_reference", "invoice_voided", "purchase_invoice", "purchase_credit", "payment_entry"], as_dict=True, for_update=for_update)
    amount = float(r.invoice_amount or 0)
    lines = _lines(name, for_update=for_update)
    received = _received(name, for_update=for_update) if r.status in ("partial", "received") else {}
    invoice = None
    if with_payments and r.purchase_invoice:
        company = frappe.db.get_value("SmartStock Company", r.company, "company")
        invoice = frappe.db.get_value("Purchase Invoice", {"name": r.purchase_invoice, "company": company},
                                      ["company", "outstanding_amount"], as_dict=True)
    costs = _costs(name) if r.transaction_currency and with_payments else {}
    result = {
        "order_id": name,
        **({"currency": r.transaction_currency, "base_currency": r.base_currency, "exchange_rate": str(r.locked_rate),
            "base_total": str(commerce.money(sum(costs[p] * q for p, q in lines) * Decimal(str(r.locked_rate))))} if costs else {}),
        "supplier_id": r.supplier,
        "supplier": frappe.db.get_value(SUPPLIER, r.supplier, "supplier_name"),
        "product_id": r.product,
        "quantity": sum(q for _, q in lines),
        "lines": [{"product_id": p, **({"unit_cost": str(costs[p])} if costs else {}), "quantity": q, "received_quantity": received.get(p, 0), "remaining_quantity": q - received.get(p, 0)} for p, q in lines],
        "status": r.status,
        "location_id": r.location,
        "stock_entry": r.stock_entry,
        "return_stock_entry": r.return_stock_entry or None,
        "invoice_amount": str(r.invoice_amount) if amount else None,
        "invoice_reference": r.invoice_reference,
        "invoice_voided": bool(r.invoice_voided),
        "purchase_invoice": r.purchase_invoice or None,
        "purchase_credit": r.purchase_credit or None,
        "payment_entry": r.payment_entry or None,
        "outstanding_amount": str(invoice.outstanding_amount) if invoice else None,
        "payments": [
            {"payment_entry": row.payment_entry, "reference": row.reference, "posting_date": str(row.posting_date), "amount": str(row.amount)}
            for row in payables.invoice_payments(r.purchase_invoice, invoice.company)
        ] if invoice else [],
    }
    if with_products:
        _add_line_labels(r.company, [result])
    if with_agreement:
        _show_price_agreement(result, r.agreed_currency, name, for_update=for_update)
    return result


def _locked_order(company_id: str, order_id: str):
    table = frappe.qb.DocType(SUPPLIER_ORDER)
    rows = (
        frappe.qb.from_(table)
        .select(table.name, table.company, table.supplier, table.product, table.quantity, table.status, table.stock_entry,
                table.invoice_amount, table.invoice_reference, table.purchase_invoice, table.payment_entry,
                table.payment_reference, table.payment_amount, table.transaction_currency, table.base_currency, table.locked_rate, table.agreed_currency)
        .where(table.name == order_id)
        .for_update()
        .run(as_dict=True)
    )
    if not rows or rows[0].company != company_id:
        raise AccessError("order_not_found", 404, "The supplier order was not found in this company.")
    return rows[0]


def _parse_receipt_lines(raw: object) -> dict[str, int]:
    """Validate an explicit receipt before comparing it with an earlier operation."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ORDER_LINES:
        raise _invalid("lines", f"Send 1 to {MAX_ORDER_LINES} lines.")
    wanted: dict[str, int] = {}
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) - {"product_id", "quantity", "serial_numbers", "batch_number"}:
            raise _invalid("lines", "Each line takes product_id and quantity.")
        product_id = public_uuid(entry.get("product_id"), "product_id")
        quantity = entry.get("quantity")
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
            raise _invalid("quantity", "Send a whole number of at least 1.")
        if product_id in wanted:
            raise _invalid("lines", "Each product can appear once.")
        wanted[product_id] = quantity
    return wanted


def _receipt_lines(order_name: str, given: dict[str, int] | None) -> dict[str, int]:
    """For a new receipt, check its quantities against the order's current open amounts."""
    received = _received(order_name, for_update=True)
    open_qty = {p: q - received.get(p, 0) for p, q in _lines(order_name, for_update=True)}
    if given is None:
        return {p: q for p, q in open_qty.items() if q > 0}
    for product_id, quantity in given.items():
        if product_id not in open_qty:
            raise _invalid("product_id", "This product is not on the order.")
        if quantity > open_qty[product_id]:
            raise AccessError("receipt_exceeds_order", 409, "More than the open quantity of the order.")
    return given


def receive_supplier_order(payload: dict[str, Any]) -> dict[str, Any]:
    """Receive a draft or partly received order onto one shelf: one Material Receipt per call.
    Without `lines` everything still open is received. With `lines` only those quantities are, and a
    `reference` is required so a repeat of the same receipt changes nothing."""
    import json

    unknown = sorted(set(payload) - {"company_id", "order_id", "location_id", "lines", "reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload.get("order_id"), "order_id"))
    reference = payload.get("reference")
    if reference is not None and (not isinstance(reference, str) or not reference.strip() or len(reference.strip()) > 64):
        raise _invalid("reference", "Use 1 to 64 characters.")
    reference = reference.strip() if reference else None
    if "lines" in payload and not reference:
        raise _invalid("reference", "A partial receipt needs a reference.")
    location_id = public_uuid(payload.get("location_id"), "location_id")
    given = _parse_receipt_lines(payload["lines"]) if "lines" in payload else None
    from smartstock.receipt_rules import serial_numbers, stock_identity
    from smartstock.receipts import _tracking_fields

    tracking = {}
    for line in payload.get("lines", []):
        fields = {}
        if "serial_numbers" in line:
            fields["serial_numbers"] = serial_numbers(line["serial_numbers"])
        if "batch_number" in line:
            fields["batch_number"] = stock_identity(line["batch_number"], "batch_number")
        if fields:
            tracking[line["product_id"]] = fields
    if reference:
        # Membership checks may have opened a snapshot before another receipt committed.
        receipts = _receipts(order.name, for_update=True)
        same = next((row for row in receipts if row["reference"] == reference), None)
        if same:
            if given is None:
                # Reconstruct the open quantities just before this delivery, even after a return.
                remaining = dict(_lines(order.name, for_update=True))
                for prior in receipts:
                    if prior is same:
                        break
                    for product, quantity in prior["lines"].items():
                        remaining[product] -= quantity
                given = {product: qty for product, qty in remaining.items() if qty}
            if same["location"] != location_id or same["lines"] != given or same.get("tracking", {}) != tracking:
                raise AccessError("idempotency_conflict", 409, "This receipt reference was already used for a different receipt.")
            return {**_order_row(order.name, for_update=True), "receipt_stock_entry": same["stock_entry"],
                    "receipt_company_id": access.company_id, "receipt_reference": same["reference"]}
    if order.status == "received":
        # Only an exact replay found above is an acknowledgement of a referenced
        # delivery. The legacy unreferenced "receive all" remains a no-op.
        if reference:
            raise AccessError("receipt_exceeds_order", 409, "More than the open quantity of the order.")
        return _order_row(order.name, for_update=True)
    if order.status not in ("draft", "partial"):
        raise AccessError("order_state", 409, "Only a draft or partly received supplier order can be received.")
    location = frappe.db.get_value(LOCATION, location_id, ["name", "warehouse", "erpnext_warehouse", "active", "location_code"], as_dict=True)
    if not location or not location.active or frappe.db.get_value(WAREHOUSE, location.warehouse, "company") != access.company_id:
        raise AccessError("location_not_found", 404, "The location was not found in this company.")
    wanted = _receipt_lines(order.name, given)
    if count_rehearsal_receipts_enabled(access.company_id):
        from smartstock.blind_count_receipt_guard import require_stock_scope_clear

        # The company lock is already held; check every line before any ERPNext
        # write so one blocked SKU never posts an incomplete supplier delivery.
        for product_id in sorted(wanted):
            require_stock_scope_clear(access.company_id, location.name, product_id)
    # A saved agreement remains binding even if the intake flag is later turned off.
    currency = getattr(order, "agreed_currency", None)
    rates = {}
    if currency:
        from smartstock.supplier_order_pricing import effective_unit_rate

        ordered = frappe.db.get_values("SmartStock Supplier Order Line", {"parent": order.name, "parenttype": SUPPLIER_ORDER},
                                       ["name", "product", "agreed_unit_rate", "price_revision", "effective_unit_rate", "approved_price_proposal"],
                                       as_dict=True, for_update=True)
        originals = _exact_agreements(ordered)
        if (set(originals) != set(dict(_lines(order.name, for_update=True)))
            or currency != frappe.db.get_value("Company", access.erpnext_company, "default_currency")
            or access.erpnext_company != frappe.db.get_value("Warehouse", location.erpnext_warehouse, "company")):
            raise AccessError("receipt_agreement_mismatch", 409, "The original line prices and receiving currency could not be verified.")
        rates = {line.product: effective_unit_rate(access, order.name, line.product, line, currency, for_update=True)
                 for line in ordered if line.product in wanted}
    items = []
    costs = _costs(order.name) if order.transaction_currency else {}
    clearing = payables.receipt_account(access)
    for product_id, quantity in wanted.items():
        product = frappe.db.get_value(PRODUCT, product_id, ["item", "approved_rate", "sku"], as_dict=True)
        try:
            if order.transaction_currency:
                rate = float(costs[product_id] * Decimal(str(order.locked_rate)))
            elif currency:
                rate = float(rates[product_id])
            else:
                rate = frappe.utils.flt(product.approved_rate)
        except Exception:
            rate = 0
        if not math.isfinite(rate) or rate <= 0:
            raise AccessError("receipt_rate_missing", 409, f"The product {product.sku} has no approved rate, so the receipt cannot be valued.")
        identity = _tracking_fields(product.item, {"quantity": quantity, **tracking.get(product_id, {})})
        items.append({**identity, "item_code": product.item, "qty": quantity, "t_warehouse": location.erpnext_warehouse,
                      "basic_rate": rate, "set_basic_rate_manually": 1, "expense_account": clearing})
    with _as_erpnext():
        entry = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Receipt",
                "company": frappe.db.get_value("Warehouse", location.erpnext_warehouse, "company"),
                "remarks": f"SmartStock supplier order [{order.name}] by {access.actor}",
                "items": items,
            }
        )
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
    frappe.get_doc({"doctype": SUPPLIER_RECEIPT, "order": order.name, "reference": reference, "location": location.name, "stock_entry": entry.name, "tracking_json": json.dumps(tracking), "lines_json": json.dumps(wanted)}).insert(ignore_permissions=True)
    done = _received(order.name, for_update=True)
    complete = all(done.get(p, 0) >= q for p, q in _lines(order.name, for_update=True))
    status = "received" if complete else "partial"
    frappe.db.set_value(SUPPLIER_ORDER, order.name, {"status": status, "location": location.name, "stock_entry": entry.name})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_order_received" if complete else "supplier_order_part_received", {"status": order.status}, {"status": status, "quantity": sum(wanted.values()), "location": location.location_code, "stock_entry": entry.name, "reference": reference})
    return {**_order_row(order.name, for_update=True), "receipt_stock_entry": entry.name,
            "receipt_company_id": access.company_id, "receipt_reference": reference}


def _payment_amount(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0 or amount >= 1_000_000_000 or amount != amount.quantize(payables.CENT):
            raise ValueError
        return amount.quantize(payables.CENT)
    except (InvalidOperation, ValueError):
        raise _invalid("amount", "Enter a positive amount with at most two decimals.") from None


SUPPLIER_BILL_PREVIEW_PROFILE = "smartstock_supplier_bill_preview"


def _supplier_bill_preview_enabled(company_id: str) -> bool:
    profile = frappe.conf.get(SUPPLIER_BILL_PREVIEW_PROFILE)
    return isinstance(profile, dict) and profile.get(company_id) is True


def preview_supplier_bill(payload: dict[str, Any]) -> dict[str, Any]:
    """Rehearse explicit receipt-lot matching; never create a bill or move stock."""
    from smartstock.supplier_bill_matching import BillMatchError, BillSelection, ReceiptLotLine, match_bill_lines

    fields = {"company_id", "order_id", "lines"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("lines", "Select exact posted receipt lines for the order.")
    access = require_company_access(public_uuid(payload.get("company_id"), "company_id"))
    if "manage_invoices" not in access.capabilities or not _supplier_bill_preview_enabled(access.company_id):
        raise AccessError("permission_denied", 403, "Supplier bill preview is not enabled for this member.")
    order_id = public_uuid(payload.get("order_id"), "order_id")
    order = frappe.db.get_value(SUPPLIER_ORDER, {"name": order_id, "company": access.company_id},
                                ["status", "invoice_reference", "invoice_amount", "purchase_invoice"], as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "The supplier order was not found in this company.")
    if order.status not in {"partial", "received"} or order.invoice_reference or order.invoice_amount or order.purchase_invoice:
        raise AccessError("order_state", 409, "Only an order with unbilled posted receipts can be previewed.")
    _require_no_partial_bill(access.company_id, order_id)
    raw = payload["lines"]
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100 or any(
        not isinstance(row, dict) or set(row) != {"receipt_line_id", "quantity"} for row in raw
    ):
        raise _invalid("lines", "Select 1 to 100 posted receipt lines and whole quantities.")

    receipts = payables.posted_receipt_bill_lines(access, _receipts(order_id), for_update=False)
    available = {row["receipt_line_id"]: row for row in receipts}
    if len(available) != len(receipts):
        raise AccessError("payables_configuration", 409, "Duplicate posted receipt rows could not be reconciled.")
    native = [ReceiptLotLine(row["receipt_line_id"], int(row["qty"]), row["rate"]) for row in receipts]
    selected = [BillSelection(row["receipt_line_id"], row["quantity"]) for row in raw]
    try:
        matched = match_bill_lines(native, {}, selected)
    except BillMatchError as error:
        raise AccessError(error.code, 409, str(error)) from error
    money = sum((line.amount for line in matched), Decimal(0)).quantize(payables.CENT)
    return {
        "order_id": order_id,
        "currency": frappe.db.get_value("Company", access.erpnext_company, "default_currency"),
        "receipt_subtotal": str(money),
        "lines": [{"receipt_line_id": line.receipt_line_id, "stock_entry": available[line.receipt_line_id]["stock_entry"],
                   "quantity": line.quantity, "unit_rate": str(line.unit_rate), "subtotal": str(line.amount.quantize(payables.CENT))}
                  for line in matched],
        "posted": False,
    }


def _require_no_partial_bill(company_id: str, order_id: str) -> None:
    from smartstock.supplier_partial_bills import DOCTYPE

    if frappe.db.exists(DOCTYPE, {"company": company_id, "supplier_order": order_id}):
        raise AccessError("invoice_reconciliation_pending", 409,
                          "Use verified lot-level history rather than the whole-order billing or return path.")


def record_supplier_invoice(payload: dict[str, Any]) -> dict[str, Any]:
    """Record the supplier bill against the posted receipts for a fully received order."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "amount", "reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = require_company_access(public_uuid(payload.get("company_id"), "company_id"))
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Invoice changes are not allowed.")
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload.get("order_id"), "order_id"))
    _require_no_partial_bill(access.company_id, order.name)
    reference = payload.get("reference")
    if not isinstance(reference, str) or not reference.strip() or len(reference.strip()) > 64:
        raise _invalid("reference", "Use 1 to 64 characters.")
    reference = reference.strip()
    amount = _payment_amount(payload.get("amount"))
    if order.invoice_amount and float(order.invoice_amount) != 0:
        if Decimal(str(order.invoice_amount)).quantize(Decimal("0.01")) == amount and order.invoice_reference == reference:
            return _order_row(order.name)
        raise AccessError("idempotency_conflict", 409, "This order already has a different invoice.")
    if order.status != "received":
        raise AccessError("order_state", 409, "Only a received order can be billed.")
    purchase_invoice = None
    receipts = _receipts(order.name, for_update=True)
    if payables.profile(access.company_id):
        purchase_invoice = payables.post_bill(access, order, receipts, amount, reference)
    else:
        if order.transaction_currency:
            costs = _costs(order.name)
            expected = sum((costs[p] * q for p, q in _lines(order.name)), Decimal(0)).quantize(payables.CENT)
        else:
            # The receipt values are historical, even if the live catalog price changed.
            expected = payables.posted_receipt_total(access, receipts)
        if amount != expected:
            raise _invalid("amount", f"The invoice must match the posted receipts: {expected}.")
    frappe.db.set_value(SUPPLIER_ORDER, order.name, {"invoice_amount": float(amount), "invoice_reference": reference, "purchase_invoice": purchase_invoice})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_invoice_recorded", {}, {"amount": str(amount), "reference": reference, "purchase_invoice": purchase_invoice})
    return _order_row(order.name)


def record_supplier_payment(payload):
    unknown = sorted(set(payload) - {"company_id", "order_id", "amount", "reference", "expected_invoice"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = require_company_access(public_uuid(payload.get("company_id"), "company_id"))
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Payment changes are not allowed.")
    amount = _payment_amount(payload.get("amount"))
    reference = payload.get("reference")
    if not isinstance(reference, str) or not 1 <= len(reference.strip()) <= 64:
        raise _invalid("reference", "Use 1 to 64 characters for the payment reference.")
    reference = reference.strip()
    expected_invoice = payload.get("expected_invoice")
    if "expected_invoice" in payload and (
        not isinstance(expected_invoice, str) or not expected_invoice or expected_invoice.strip() != expected_invoice
        or len(expected_invoice) > 140
    ):
        raise _invalid("expected_invoice", "Use the exact invoice shown during review.")
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload.get("order_id"), "order_id"))
    # The current browser always sends its reviewed invoice. Omission remains
    # supported for existing callers which did not previously send the field.
    if expected_invoice is not None and order.purchase_invoice != expected_invoice:
        raise AccessError("supplier_payment_invoice_changed", 409,
                          "The supplier invoice changed since review. This attempt posted no payment.")
    if order.purchase_invoice:
        same_reference = [row for row in payables.invoice_payments(order.purchase_invoice, access.erpnext_company)
                          if (row.reference or "").casefold() == reference.casefold()]
        if len(same_reference) == 1 and Decimal(str(same_reference[0].amount)).quantize(payables.CENT) == amount:
            return _order_row(order.name, with_payments=True)
        if same_reference:
            raise AccessError("idempotency_conflict", 409, "The payment reference already identifies a different allocation.")
    if order.status != "received" or not order.purchase_invoice:
        raise AccessError("order_state", 409, "Record a posted purchase invoice before recording payment.")
    entry = payables.post_payment(access, order, reference, amount)
    frappe.db.set_value(SUPPLIER_ORDER, order.name, {"payment_entry": entry, "payment_reference": reference, "payment_amount": float(amount)})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_payment_recorded", {}, {"payment_entry": entry, "amount": str(amount)})
    return _order_row(order.name, with_payments=True)


def reverse_supplier_order(payload: dict[str, Any]) -> dict[str, Any]:
    """Roll a supplier order back. A draft is cancelled. A received order without an invoice is returned:
    one Material Issue takes the goods off the shelf they were received onto. A repeat changes nothing."""
    fields = {"stock_entry", "invoice_reference", "payment_entry"}
    unknown = sorted(set(payload) - {"company_id", "order_id", "action", "expected_status"} - fields)
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    action, expected = payload.get("action"), payload.get("expected_status")
    if action not in ("cancel", "return"):
        raise _invalid("action", "Choose cancel or return.")
    if expected not in (("draft",) if action == "cancel" else ("partial", "received")):
        raise _invalid("expected_status", "Use the order state shown when choosing the action.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload.get("order_id"), "order_id"))
    final = "cancelled" if action == "cancel" else "returned"
    if order.status == final:
        return _order_row(order.name, for_update=True)
    if order.status != expected or any((payload.get(field) or None) != (getattr(order, field) or None) for field in fields):
        raise AccessError("supplier_order_changed", 409, "The order changed; review its current state before trying again.")
    invoiced = bool(order.invoice_amount and float(order.invoice_amount) != 0)
    if invoiced and "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Returning an invoiced order needs invoice permission.")
    if order.status == "draft":
        frappe.db.set_value(SUPPLIER_ORDER, order.name, {"status": "cancelled"})
        _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_order_cancelled", {"status": "draft"}, {"status": "cancelled"})
        return _order_row(order.name)
    _require_no_partial_bill(access.company_id, order.name)
    if order.purchase_invoice:
        payables.require_clear_supplier_return_credit(access, order.purchase_invoice)
    receipts = _receipts(order.name, for_update=True)
    if rehearsal_movement_guard_enabled(access.company_id, RETURN_COUNT_GUARD_PROFILE):
        from smartstock.blind_count_receipt_guard import require_stock_scope_clear

        # Preflight every original receipt scope before changing stock or payables.
        scopes = {(receipt["location"], product_id) for receipt in receipts for product_id in receipt["lines"]}
        for location_id, product_id in sorted(scopes):
            require_stock_scope_clear(access.company_id, location_id, product_id)
    needed: dict[tuple[str, str], int] = {}
    shelves: dict[str, Any] = {}
    position: dict[tuple[str, str], tuple[str, str]] = {}
    for receipt in receipts:
        shelf = shelves.setdefault(receipt["location"], frappe.db.get_value(LOCATION, receipt["location"], ["erpnext_warehouse", "location_code"], as_dict=True))
        for product_id, quantity in receipt["lines"].items():
            product = frappe.db.get_value(PRODUCT, product_id, ["item", "sku"], as_dict=True)
            key = (shelf.erpnext_warehouse, product.item)
            needed[key] = needed.get(key, 0) + quantity
            position[key] = (shelf.location_code, product.sku)
    issue = []
    clearing = payables.receipt_account(access)
    bins = frappe.qb.DocType("Bin")
    for (warehouse, item), quantity in needed.items():
        rows = (
            frappe.qb.from_(bins).select(bins.actual_qty, bins.reserved_stock)
            .where((bins.warehouse == warehouse) & (bins.item_code == item)).for_update().run(as_dict=True)
        )
        free = int(rows[0].actual_qty - (rows[0].reserved_stock or 0)) if rows else 0
        if free < quantity:
            shelf, sku = position[(warehouse, item)]
            raise AccessError("stock_in_use", 409, "The received goods are no longer free on the shelf, so the order cannot be returned.",
                              {"warehouse": frappe.db.get_value("Warehouse", warehouse, "warehouse_name") or warehouse,
                               "shelf": shelf, "sku": sku, "required": str(quantity), "available": str(max(0, free))})
        issue.append({"item_code": item, "qty": quantity, "s_warehouse": warehouse, "expense_account": clearing})
    company_warehouse = next(iter(needed))[0]
    with _as_erpnext():
        entry = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Issue",
                "company": frappe.db.get_value("Warehouse", company_warehouse, "company"),
                "remarks": f"SmartStock supplier order return [{order.name}] by {access.actor}",
                "items": issue,
            }
        )
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
        purchase_credit = payables.reverse_bill(order.purchase_invoice) if order.purchase_invoice else None
    frappe.db.set_value(SUPPLIER_ORDER, order.name, {
        "status": "returned",
        "return_stock_entry": entry.name,
        "invoice_voided": 1 if invoiced else 0,
        "purchase_credit": purchase_credit,
    })
    if invoiced:
        _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_invoice_voided", {"amount": str(order.invoice_amount), "reference": order.invoice_reference}, {"reason": "order returned", "stock_entry": entry.name})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_order_returned", {"status": order.status}, {"status": "returned", "quantity": sum(needed.values()), "location": ", ".join(sorted(sh.location_code for sh in shelves.values())), "stock_entry": entry.name})
    return _order_row(order.name)
