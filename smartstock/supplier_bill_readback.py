"""Read existing invoice-lot evidence without assuming all supplier bills are covered."""

import re
from decimal import Decimal, InvalidOperation

import frappe

from smartstock import payables
from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.supplier_bill_matching import ReceiptLotLine
from smartstock.supplier_bill_reconciliation import (
    InvoiceLotLink, PostedLotEvidence, SubmittedInvoiceLine, verified_billed_quantities,
)


def _verified_native_items(access, order):
    """Validate the known bill header; don't look up unscoped purchase invoices."""
    profile = payables.profile(access.company_id)
    mapped = profile.get("suppliers") if isinstance(profile, dict) else None
    supplier = mapped.get(order.supplier) if isinstance(mapped, dict) else None
    currency = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    native = frappe.db.get_value("Purchase Invoice", {"name": order.purchase_invoice, "company": access.erpnext_company},
                                ["currency", "supplier", "docstatus", "update_stock", "is_return"], as_dict=True)
    if (not native or not supplier or not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None
        or native.supplier != supplier or native.currency != currency or native.docstatus != 1
        or native.update_stock or native.is_return):
        raise ValueError("The stored purchase invoice is not verifiably in scope.")
    items = frappe.db.get_values("Purchase Invoice Item", {"parent": order.purchase_invoice,
                                 "parenttype": "Purchase Invoice", "parentfield": "items"},
                                ["name", "item_code", "qty", "rate"], as_dict=True, order_by="idx asc")
    return currency, items


def _receipt_origin_shelves(company_id, locations):
    """Resolve labels only for mapped shelves in this company, including archived ones."""
    from smartstock.locations import LOCATION, WAREHOUSE

    if not locations:
        return {}
    shelves = frappe.get_all(LOCATION, filters={"name": ["in", sorted(locations)]},
                             fields=["name", "warehouse", "erpnext_warehouse", "location_code"])
    if not shelves:
        return {}
    parents = sorted({shelf.warehouse for shelf in shelves if shelf.warehouse})
    if not parents:
        return {}
    owned = set(frappe.get_all(WAREHOUSE, filters={"company": company_id, "name": ["in", parents]}, pluck="name"))
    return {shelf.name: shelf for shelf in shelves if shelf.warehouse in owned}


def invoice_lot_evidence(company_id: str, order_id: str):
    """One existing native bill's verified goods links; not supplier-wide coverage."""
    from smartstock.catalog import PRODUCT
    from smartstock.suppliers import SUPPLIER_ORDER, _receipts

    access = require_company_access(public_uuid(company_id, "company_id"))
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Invoice evidence is only available to Finance staff.")
    order_id = public_uuid(order_id, "order_id")
    order = frappe.db.get_value(SUPPLIER_ORDER, {"name": order_id, "company": access.company_id},
                               ["supplier", "purchase_invoice", "invoice_reference"], as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "The supplier order was not found in this company.")
    result = {"order_id": order_id, "scope": "linked_invoice_only", "status": "unverified"}
    if not order.purchase_invoice:
        return {**result, "status": "unverified" if order.invoice_reference else "no_native_invoice"}
    try:
        currency, invoice_items = _verified_native_items(access, order)
        stored = frappe.db.get_values(payables.SUPPLIER_BILL_LOT, {"company": access.company_id,
                                     "supplier_order": order_id, "purchase_invoice": order.purchase_invoice},
                                     ["invoice_line_id", "receipt_line_id", "stock_entry", "billed_quantity", "unit_rate", "currency"],
                                     as_dict=True)
        # Never reconstruct legacy allocations, even if all native items share one SKU and rate.
        if not stored or len(stored) != len(invoice_items):
            return result
        originals = payables.posted_receipt_bill_lines(access, _receipts(order_id), for_update=False)
        indexed = {row["receipt_line_id"]: row for row in originals}
        lots = [PostedLotEvidence(ReceiptLotLine(row["receipt_line_id"], int(row["qty"]), row["rate"]), row["item_code"])
                for row in originals]
        submitted = []
        for item in invoice_items:
            qty, rate = Decimal(str(item.qty)), Decimal(str(item.rate))
            if not qty.is_finite() or qty <= 0 or qty != qty.to_integral_value():
                return result
            submitted.append(SubmittedInvoiceLine(order.purchase_invoice, item.name, item.item_code, int(qty), rate))
        by_item = {row.invoice_line_id: row for row in submitted}
        links = []
        for stored_link in stored:
            original = indexed.get(stored_link.receipt_line_id)
            item = by_item.get(stored_link.invoice_line_id)
            if (not original or not item or original["stock_entry"] != stored_link.stock_entry
                or stored_link.currency != currency or stored_link.billed_quantity != item.qty
                or Decimal(str(stored_link.unit_rate)) != item.rate):
                return result
            links.append(InvoiceLotLink(order.purchase_invoice, item.invoice_line_id, stored_link.receipt_line_id))
        # Verified coverage is strictly within the one queried native invoice, not all possible invoices.
        verified_billed_quantities(lots, submitted, links, verified_invoice_coverage=True)
    except (AccessError, InvalidOperation, ValueError):
        return result
    links_by_item = {link.invoice_line_id: link for link in links}
    verified_rows = [(item, indexed[links_by_item[item.invoice_line_id].receipt_line_id]) for item in submitted]
    product_ids = sorted({original["product_id"] for _, original in verified_rows})
    labels = {product.name: product for product in frappe.get_all(
        PRODUCT, filters={"company": access.company_id, "name": ["in", product_ids]}, fields=["name", "item", "sku"],
    )}
    shelves = _receipt_origin_shelves(access.company_id,
                                     {original["location_id"] for _, original in verified_rows if original.get("location_id")})
    lines = []
    for item, original in verified_rows:
        label = labels.get(original["product_id"])
        # The SKU is only a display label. It must refer to the verified company product
        # and item, and may be from an archived product. Missing labels keep the native ID.
        sku = label.sku if label and label.item == item.item_code and isinstance(label.sku, str) and label.sku.strip() else None
        shelf = shelves.get(original.get("location_id"))
        shelf_code = (shelf.location_code if shelf and shelf.erpnext_warehouse
                      and shelf.erpnext_warehouse == original.get("target_warehouse") else None)
        lines.append({"stock_entry": original["stock_entry"], "receipt_line_id": original["receipt_line_id"],
                      "item_code": item.item_code, "sku": sku, "quantity": item.qty,
                      "unit_rate": format(item.rate.normalize(), "f"), "posted_on": original.get("posted_on"),
                      "shelf_code": shelf_code})
    return {**result, "status": "verified", "purchase_invoice": order.purchase_invoice, "currency": currency,
            "lines": lines}
