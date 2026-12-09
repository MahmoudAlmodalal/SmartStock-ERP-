"""Invoice issuance: one Sales Invoice per dispatched order, without a second stock movement."""

from typing import Any

import frappe

from smartstock import shipment_returns
from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.billing_rules import BillingReview, resolve_billing
from smartstock.members import _record_audit
from smartstock.orders import ORDER, PRODUCT, _as_erpnext, _invalid, _locked_order, _shelves
from smartstock.stock_reads import LOCATION, QUARANTINE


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


def _return_access(company_id: str):
    access = _finance(public_uuid(company_id, "company_id"))
    if "manage_orders" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Order changes are not allowed.")
    return access


def return_locations(company_id: str) -> dict:
    access = _return_access(company_id)
    choices = []
    for warehouse, entry in sorted(_shelves(access.company_id).items()):
        parent = frappe.get_cached_value("Warehouse", warehouse, "parent_warehouse")
        label = frappe.get_cached_value("Warehouse", parent, "warehouse_name") if parent else warehouse
        choices.append({"location_id": entry["location_id"], "location_code": entry["code"], "warehouse_name": label})
    return {"locations": choices}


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
    if company_id in (frappe.conf.get("smartstock_datev") or {}):
        from smartstock.datev import sync_status

        return sync_status(company_id, invoice_name)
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
        "net_total": str(invoice.net_total),
        "tax_total": str(invoice.total_taxes_and_charges),
        "billing": frappe.parse_json(order.billing_snapshot) if order.billing_snapshot else None,
        "lines": [{"item_code": r.item_code, "quantity": int(r.qty), "rate": str(r.rate), "amount": str(r.amount)} for r in invoice.items],
    }


def issue_invoice(payload: dict[str, Any]) -> dict[str, Any]:
    """Create the Sales Invoice from the Delivery Note with Update Stock off. A repeat returns the original invoice."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference", "billing"})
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
    profiles = frappe.conf.get("smartstock_sales_billing") or {}
    datev_profiles = frappe.conf.get("smartstock_datev") or {}
    uses_datev = access.company_id in datev_profiles
    if uses_datev and frappe.conf.get("smartstock_accounting_destination"):
        raise AccessError("datev_configuration", 409, "Disable automatic accounting delivery before using DATEV on this site.")
    billing = None
    if access.company_id in profiles or uses_datev or "billing" in payload:
        try:
            billing = resolve_billing(payload.get("billing"), profiles.get(access.company_id))
        except BillingReview as error:
            raise AccessError("invoice_billing_review", 409, str(error)) from error
        template = frappe.db.get_value("Sales Taxes and Charges Template", billing["template"], ["company", "disabled"], as_dict=True)
        if not template or template.company != access.erpnext_company or template.disabled:
            raise AccessError("invoice_billing_review", 409, "The selected tax template must be enabled in this company.")
        if frappe.get_cached_value("Company", access.erpnext_company, "default_currency") != "EUR":
            raise AccessError("invoice_billing_review", 409, "The approved billing profile requires EUR.")
    rates = {}
    note = frappe.get_doc("Delivery Note", order.delivery_note)
    require_sales_rate = bool(billing or frappe.conf.get("smartstock_require_sales_rate"))
    if order.agreed_currency and note.currency != order.agreed_currency:
        raise AccessError("order_state", 409, "The delivery currency differs from the quoted currency.")
    agreed = {
        frappe.db.get_value("SmartStock Company Product", line.product, "item"): line.agreed_rate
        for line in order.lines if line.agreed_rate
    }
    for row in note.items:
        price = frappe.db.get_value("SmartStock Company Product", {"company": access.company_id, "item": row.item_code}, ["sales_rate", "approved_rate"], as_dict=True)
        rate = agreed.get(row.item_code) or ((price.sales_rate or (None if require_sales_rate else price.approved_rate)) if price else None)
        if not rate or rate <= 0:
            raise AccessError("invoice_rate_missing", 409, "A product of this order has no approved selling price.", {"item": row.item_code})
        rates[row.item_code] = rate
    from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

    with _as_erpnext():
        invoice = make_sales_invoice(order.delivery_note)
        if billing:
            from erpnext.controllers.accounts_controller import get_taxes_and_charges

            if invoice.currency != "EUR":
                raise AccessError("invoice_billing_review", 409, "The delivery must be billed in EUR.")
            invoice.customer_name = billing["name"]
            invoice.tax_id = billing["vat_id"]
            invoice.taxes_and_charges = billing["template"]
            invoice.set("taxes", get_taxes_and_charges("Sales Taxes and Charges Template", billing["template"]) or [])
        invoice.update_stock = 0
        invoice.remarks = f"SmartStock invoice of order {order.external_order_id} [{ref}] by {access.actor}"
        for row in invoice.items:
            row.rate = rates[row.item_code]
        invoice.flags.ignore_permissions = True
        invoice.insert()
        invoice.submit()
    frappe.db.set_value(ORDER, order.name, {"sales_invoice": invoice.name, "billing_snapshot": frappe.as_json(billing) if billing else None})
    order.reload()
    if not uses_datev:
        _queue(access, order, invoice, {k: v for k, v in _view(order, invoice).items() if k not in ("synchronization", "billing")} | {"external_order_id": order.external_order_id, "customer": invoice.customer, "company_id": access.company_id})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "invoice_issued", {}, {"invoice": invoice.name, "delivery_note": order.delivery_note, "reference": ref})
    return _view(order, invoice)


def get_invoice(company_id: str, order_id: str) -> dict[str, Any]:
    access = _finance(public_uuid(company_id, "company_id"))
    order, _status = _locked_order(access, order_id)
    if not order.sales_invoice:
        raise AccessError("invoice_not_found", 404, "This order has no invoice yet.")
    return _view(order, frappe.get_doc("Sales Invoice", order.sales_invoice))


def returnable_items(company_id: str, order_id: str) -> dict[str, Any]:
    access = _return_access(company_id)
    order, status = _locked_order(access, order_id)
    if status not in ("dispatched", "partially_returned") or not order.delivery_note:
        raise AccessError("order_state", 409, "Only a dispatched order can be returned.")
    return {"lines": shipment_returns.available(order)}


def return_history(company_id: str, order_id: str) -> dict[str, Any]:
    access = _return_access(company_id)
    order, _status = _locked_order(access, order_id)
    if not order.delivery_return:
        return {"returns": []}
    records = frappe.get_all(
        shipment_returns.SHIPMENT_RETURN, {"company": access.company_id, "order": order.name},
        ["name", "delivery_return", "credit_note", "disposition", "stock_entry"], order_by="creation desc, name desc",
    )
    if not records:
        records = [frappe._dict(
            name=None, delivery_return=order.delivery_return, credit_note=order.credit_note,
            disposition=order.return_disposition, stock_entry=order.return_stock_entry,
        )]
    skus = {row.item: row.sku for row in frappe.get_all(PRODUCT, {"company": access.company_id}, ["item", "sku"])}
    history = []
    for record in records:
        receipt = frappe.get_doc("Delivery Note", record.delivery_return)
        history.append({
            "return_id": record.name, "delivery_return": receipt.name, "posting_date": str(receipt.posting_date),
            "credit_note": record.credit_note or None, "disposition": record.disposition or None,
            "stock_entry": record.stock_entry or None,
            "lines": [{"sku": skus.get(row.item_code) or row.item_code, "quantity": abs(row.qty)} for row in receipt.items],
        })
    return {"returns": history}


def return_shipment(payload: dict[str, Any]) -> dict[str, Any]:
    """Receive a dispatched shipment into a warehouse excluded from stock allocation."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference", "lines"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _return_access(payload.get("company_id"))
    ref = _reference(payload)
    requested = shipment_returns.requested(payload.get("lines"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    registered = frappe.db.get_value(shipment_returns.SHIPMENT_RETURN, {
        "company": access.company_id, "order": order.name, "reference": ref,
    }, "name")
    if registered:
        previous = frappe.get_doc(shipment_returns.SHIPMENT_RETURN, registered)
        if frappe.parse_json(previous.request_json)["requested"] != requested:
            raise AccessError("idempotency_conflict", 409, "A different return already uses this reference.")
        return _returned(order, previous)
    if status in ("return_inspection", "returned") and not order.partial_return_id and requested is None:
        return _returned(order)
    if status not in ("dispatched", "partially_returned") or not order.delivery_note:
        raise AccessError("order_state", 409, "Only a dispatched order can be returned.")
    wanted = None
    if requested is not None or status == "partially_returned":
        available = {line["item_code"]: line["quantity"] for line in shipment_returns.available(order)}
        wanted = available if requested is None else requested
        if not wanted or any(quantity > available.get(item, 0) for item, quantity in wanted.items()):
            raise _invalid("lines", "A return quantity exceeds the amount still available.")
    from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as delivery_return

    from smartstock.assembly import _warehouse

    quarantine = _warehouse(access.erpnext_company, QUARANTINE)
    if frappe.db.exists(LOCATION, {"erpnext_warehouse": quarantine}) or not frappe.db.exists(
        "Warehouse", {"name": quarantine, "company": access.erpnext_company, "is_group": 0, "disabled": 0},
    ):
        raise AccessError("return_quarantine_unavailable", 409, "The quarantine warehouse must be active and separate from saleable shelves.")
    with _as_erpnext():
        back = delivery_return(order.delivery_note)
        if wanted is not None:
            shipment_returns.restrict_document(back, wanted)
        back.set_warehouse = quarantine
        for row in [*back.items, *(back.packed_items or [])]:
            row.warehouse = quarantine
        back.remarks = f"SmartStock return of order {order.external_order_id} [{ref}] by {access.actor}"
        back.flags.ignore_permissions = True
        back.insert()
        back.submit()
    installment = None
    if wanted is not None:
        installment = frappe.get_doc({
            "doctype": shipment_returns.SHIPMENT_RETURN, "company": access.company_id, "order": order.name, "reference": ref,
            "request_json": frappe.as_json({"requested": requested, "quantities": wanted}), "delivery_return": back.name,
        }).insert(ignore_permissions=True)
    frappe.db.set_value(ORDER, order.name, {
        "status": "return_inspection", "delivery_return": back.name,
        "partial_return_id": installment.name if installment else None,
    })
    order.reload()
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "shipment_return_received", {"status": status}, {"delivery_return": back.name, "reference": ref})
    return _returned(order, installment)


def inspect_return(payload: dict[str, Any]) -> dict[str, Any]:
    """Approve the inspected return and move it out of quarantine exactly once."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference", "disposition", "location_id", "return_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _return_access(payload.get("company_id"))
    ref = _reference(payload)
    disposition = payload.get("disposition")
    if disposition not in ("restock", "scrap"):
        raise _invalid("disposition", "Choose restock or scrap.")
    location = public_uuid(payload.get("location_id"), "location_id") if disposition == "restock" else None
    if disposition == "scrap" and payload.get("location_id"):
        raise _invalid("location_id", "Do not send a shelf for scrap.")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    installment = None
    if payload.get("return_id"):
        name = public_uuid(payload["return_id"], "return_id")
        if not frappe.db.exists(shipment_returns.SHIPMENT_RETURN, {"name": name, "company": access.company_id, "order": order.name}):
            raise AccessError("order_state", 409, "The return is not part of this order.")
        installment = frappe.get_doc(shipment_returns.SHIPMENT_RETURN, name)
        if installment.disposition:
            if (disposition, location) != (installment.disposition, installment.restock_location or None):
                raise AccessError("idempotency_conflict", 409, "A different inspection was already approved.")
            return _returned(order, installment)
    if (installment.name if installment else None) != (order.partial_return_id or None):
        raise AccessError("order_state", 409, "Select the installment currently in quarantine.")
    if status == "returned" and order.return_disposition:
        if (disposition, location) != (order.return_disposition, order.return_location or None):
            raise AccessError("idempotency_conflict", 409, "A different inspection was already approved.")
        return _returned(order)
    if status != "return_inspection":
        raise AccessError("order_state", 409, "Receive the shipment into quarantine before inspecting it.")
    shelves = _shelves(access.company_id) if location else {}
    target = next((warehouse for warehouse, shelf in shelves.items() if shelf["location_id"] == location), None)
    if location and not target:
        raise AccessError("location_not_found", 404, "Choose an active shelf of this company.")
    from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return as invoice_return

    back = frappe.get_doc("Delivery Note", order.delivery_return)
    with _as_erpnext():
        stock_rows = [row for row in back.items if frappe.get_cached_value("Item", row.item_code, "is_stock_item")]
        stock_rows.extend(back.packed_items or [])
        entry = frappe.get_doc({
            "doctype": "Stock Entry",
            "stock_entry_type": "Material Transfer" if target else "Material Issue",
            "company": access.erpnext_company,
            "remarks": f"SmartStock inspection of return {back.name} [{ref}] by {access.actor}",
            "items": [
                {"item_code": row.item_code, "qty": abs(row.get("stock_qty") or row.qty), "s_warehouse": row.warehouse, "t_warehouse": target}
                for row in stock_rows
            ],
        })
        if entry.items:
            entry.flags.ignore_permissions = True
            entry.insert()
            entry.submit()
        credit = None
        if order.sales_invoice:
            credit = invoice_return(order.sales_invoice)
            if installment:
                shipment_returns.restrict_document(credit, frappe.parse_json(installment.request_json)["quantities"])
            credit.update_stock = 0
            credit.remarks = f"SmartStock credit of order {order.external_order_id} [{ref}] by {access.actor}"
            credit.flags.ignore_permissions = True
            credit.insert()
            credit.submit()
    if installment:
        frappe.db.set_value(shipment_returns.SHIPMENT_RETURN, installment.name, {
            "credit_note": credit.name if credit else None, "disposition": disposition,
            "restock_location": location, "stock_entry": entry.name if entry.items else None,
        })
    completed_status = "partially_returned" if installment and shipment_returns.remaining(order)[1] else "returned"
    frappe.db.set_value(ORDER, order.name, {
        "status": completed_status,
        "return_disposition": disposition,
        "return_location": location,
        "return_stock_entry": entry.name if entry.items else None,
        "credit_note": credit.name if credit else None,
    })
    order.reload()
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "shipment_return_inspected", {"status": status}, {"disposition": disposition, "location": location, "stock_entry": order.return_stock_entry, "credit_note": order.credit_note, "reference": ref})
    return _returned(order)


def _returned(order, installment=None) -> dict[str, Any]:
    credit_note = installment.credit_note if installment else order.credit_note
    credit = frappe.get_doc("Sales Invoice", credit_note) if credit_note else None
    return {
        "order_id": order.name,
        "status": order.status,
        "delivery_note": order.delivery_note,
        "return_id": installment.name if installment else order.partial_return_id,
        "delivery_return": installment.delivery_return if installment else order.delivery_return,
        "invoice": order.sales_invoice or None,
        "credit_note": credit_note or None,
        "credit_total": str(credit.grand_total) if credit else None,
        "disposition": (installment.disposition if installment else order.return_disposition) or None,
        "stock_entry": (installment.stock_entry if installment else order.return_stock_entry) or None,
    }


def print_invoice(company_id: str, order_id: str, format: str = "html") -> dict[str, Any]:
    """The invoice of an order as a printout. Reads only."""
    data = get_invoice(company_id, order_id)
    from smartstock.picking import _document, _page

    rows = [[frappe.db.get_value("Item", l["item_code"], "item_name"), l["quantity"], l["rate"], l["amount"]] for l in data["lines"]]
    if data["billing"]:
        rows.extend([["Netto", "", data["currency"], data["net_total"]], ["Umsatzsteuer", "", data["currency"], data["tax_total"]]])
    rows.append(["", "", data["currency"], data["total"]])
    billing = data["billing"]
    details = ""
    if billing:
        facts = " · ".join(value for value in (billing["name"], billing["country"], billing["vat_id"]) if value)
        details = f"<p>{frappe.utils.escape_html(facts)}</p>"
    html = _page("Rechnung", f"{data['invoice']}, Lieferschein {data['delivery_note']}", ["Bezeichnung", "Menge", "Preis", "Betrag"], rows, details)
    return _document(data["order_id"], "invoice", html, format)
