"""Invoice issuance: one Sales Invoice per dispatched order, without a second stock movement."""

from typing import Any

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.orders import ORDER, _as_erpnext, _invalid, _locked_order


def _finance(company_id: str):
    access = require_company_access(company_id)
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Invoice changes are not allowed.")
    return access


def _reference(payload: dict[str, Any]) -> str:
    ref = payload.get("operation_reference")
    if not isinstance(ref, str) or not 1 <= len(ref.strip()) <= 100:
        raise _invalid("operation_reference", "Send a reference of 1 to 100 characters.")
    return ref.strip()


TRANSFER = "SmartStock Accounting Transfer"
DESTINATION = "default"  # the single accounting destination of the first pilot, chosen in phase 12


def _transfer_key(company_id: str, invoice: str) -> str:
    return f"{company_id}:{invoice}:{DESTINATION}"


def _queue(access, order, invoice, data: dict[str, Any]) -> None:
    """Insert the pending transfer in the invoice transaction: a rollback removes both."""
    key = _transfer_key(access.company_id, invoice.name)
    if frappe.db.exists(TRANSFER, key):
        return
    frappe.get_doc(
        {"doctype": TRANSFER, "company": access.company_id, "invoice": invoice.name, "destination": DESTINATION, "transfer_key": key, "status": "pending", "payload": frappe.as_json(data)}
    ).insert(ignore_permissions=True)


def _sync(company_id: str, invoice_name: str) -> dict[str, Any]:
    row = frappe.db.get_value(TRANSFER, _transfer_key(company_id, invoice_name), ["status", "destination", "external_reference"], as_dict=True)
    return {"status": row.status, "destination": row.destination, "external_reference": row.external_reference or None} if row else {"status": "none", "destination": DESTINATION, "external_reference": None}


def _view(order, invoice) -> dict[str, Any]:
    return {
        "synchronization": _sync(order.company, invoice.name),
        "order_id": order.name,
        "invoice": invoice.name,
        "delivery_note": order.delivery_note,
        "sales_order": order.sales_order,
        "currency": invoice.currency,
        "total": str(invoice.grand_total),
        "lines": [{"item_code": r.item_code, "quantity": int(r.qty), "rate": str(r.rate), "amount": str(r.amount)} for r in invoice.items],
    }


def issue_invoice(payload: dict[str, Any]) -> dict[str, Any]:
    """Create the Sales Invoice from the Delivery Note with Update Stock off. A repeat returns the original invoice."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    ref = _reference(payload)
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    if order.sales_invoice:
        return _view(order, frappe.get_doc("Sales Invoice", order.sales_invoice))
    if status != "dispatched" or not order.delivery_note:
        raise AccessError("order_state", 409, "Only a dispatched order can be invoiced.")
    # Amounts come from the approved rate of each product until Finance supplies selling prices.
    rates = {}
    note = frappe.get_doc("Delivery Note", order.delivery_note)
    for row in note.items:
        rate = frappe.db.get_value("SmartStock Company Product", {"company": access.company_id, "item": row.item_code}, "approved_rate")
        if not rate or rate <= 0:
            raise AccessError("invoice_rate_missing", 409, "A product of this order has no approved rate.", {"item": row.item_code})
        rates[row.item_code] = rate
    from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

    with _as_erpnext():
        invoice = make_sales_invoice(order.delivery_note)
        invoice.update_stock = 0
        invoice.remarks = f"SmartStock invoice of order {order.external_order_id} [{ref}] by {access.actor}"
        for row in invoice.items:
            row.rate = rates[row.item_code]
        invoice.flags.ignore_permissions = True
        invoice.insert()
        invoice.submit()
    frappe.db.set_value(ORDER, order.name, {"sales_invoice": invoice.name})
    order.reload()
    _queue(access, order, invoice, {k: v for k, v in _view(order, invoice).items() if k != "synchronization"} | {"external_order_id": order.external_order_id, "customer": invoice.customer, "company_id": access.company_id})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "invoice_issued", {}, {"invoice": invoice.name, "delivery_note": order.delivery_note, "reference": ref})
    return _view(order, invoice)


def get_invoice(company_id: str, order_id: str) -> dict[str, Any]:
    access = _finance(public_uuid(company_id, "company_id"))
    order, _status = _locked_order(access, order_id)
    if not order.sales_invoice:
        raise AccessError("invoice_not_found", 404, "This order has no invoice yet.")
    return _view(order, frappe.get_doc("Sales Invoice", order.sales_invoice))


def return_shipment(payload: dict[str, Any]) -> dict[str, Any]:
    """Take back a whole dispatched order with ERPNext's own return documents, linked to the original ones.

    The Delivery Note return puts the goods back into staging, free for sale. If the order was invoiced, a credit note
    (a return Sales Invoice with Update Stock off) is issued against the original invoice. A repeat returns the same documents.
    """
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    if "manage_orders" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Order changes are not allowed.")
    ref = _reference(payload)
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    if status == "returned":
        return _returned(order)
    if status != "dispatched" or not order.delivery_note:
        raise AccessError("order_state", 409, "Only a dispatched order can be returned.")
    from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return as invoice_return
    from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as delivery_return

    with _as_erpnext():
        back = delivery_return(order.delivery_note)
        back.remarks = f"SmartStock return of order {order.external_order_id} [{ref}] by {access.actor}"
        back.flags.ignore_permissions = True
        back.insert()
        back.submit()
        credit = None
        if order.sales_invoice:
            credit = invoice_return(order.sales_invoice)
            credit.update_stock = 0
            credit.remarks = f"SmartStock credit of order {order.external_order_id} [{ref}] by {access.actor}"
            credit.flags.ignore_permissions = True
            credit.insert()
            credit.submit()
    frappe.db.set_value(ORDER, order.name, {"status": "returned", "delivery_return": back.name, "credit_note": credit.name if credit else None})
    order.reload()
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_returned_after_dispatch", {"status": status}, {"delivery_return": back.name, "credit_note": credit.name if credit else None, "reference": ref})
    return _returned(order)


def _returned(order) -> dict[str, Any]:
    credit = frappe.get_doc("Sales Invoice", order.credit_note) if order.credit_note else None
    return {
        "order_id": order.name,
        "status": "returned",
        "delivery_note": order.delivery_note,
        "delivery_return": order.delivery_return,
        "invoice": order.sales_invoice or None,
        "credit_note": order.credit_note or None,
        "credit_total": str(credit.grand_total) if credit else None,
    }


def print_invoice(company_id: str, order_id: str, format: str = "html") -> dict[str, Any]:
    """The invoice of an order as a printout. Reads only."""
    data = get_invoice(company_id, order_id)
    from smartstock.picking import _document, _page

    rows = [[frappe.db.get_value("Item", l["item_code"], "item_name"), l["quantity"], l["rate"], l["amount"]] for l in data["lines"]]
    rows.append(["", "", data["currency"], data["total"]])
    html = _page("Rechnung", f"{data['invoice']}, Lieferschein {data['delivery_note']}", ["Bezeichnung", "Menge", "Preis", "Betrag"], rows)
    return _document(data["order_id"], "invoice", html, format)
