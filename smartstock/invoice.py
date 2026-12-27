"""Invoice issuance: one Sales Invoice per dispatched order, without a second stock movement."""

from typing import Any

import frappe

from smartstock import return_identities, shipment_returns, shipments
from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.billing_rules import BillingReview, resolve_billing
from smartstock.inventory_trace import delivery_identities
from smartstock.members import _record_audit
from smartstock.orders import PRODUCT, _as_erpnext, _invalid, _locked_order, _shelves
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


def transfer_state(key: str) -> dict[str, Any]:
    row = frappe.db.get_value(TRANSFER, key, ["status", "destination", "external_reference", "last_failure_code"], as_dict=True)
    if not row:
        return {"status": "none", "destination": DESTINATION, "external_reference": None}
    state = {"status": row.status, "destination": row.destination, "external_reference": row.external_reference or None}
    if row.status == "pending" and row.last_failure_code:
        state["last_failure_code"] = row.last_failure_code
    return state


def _sync(company_id: str, invoice_name: str) -> dict[str, Any]:
    from smartstock.exports import manual_status
    manual = manual_status(company_id, invoice_name)
    if manual:
        return manual
    transfer = transfer_state(_transfer_key(company_id, invoice_name))
    if transfer["status"] not in ("none", "pending"):
        return transfer
    saved = frappe.db.get_value(COMPANY, company_id, "commerce_settings")
    provider = (frappe.parse_json(saved) if saved else {}).get("provider")
    if provider == "generic":
        return {"destination": "generic", "status": "pending", "external_reference": None}
    if provider == "datev" or (not provider and company_id in (frappe.conf.get("smartstock_datev") or {})):
        return {"destination": "DATEV", "status": "pending", "external_reference": None}
    return transfer


def _view(order, invoice, shipment=None) -> dict[str, Any]:
    from smartstock.receivables import invoice_balance
    source = shipment or order
    tracking = delivery_identities(invoice.company, source.delivery_note)
    return {
        "synchronization": _sync(order.company, invoice.name),
        **invoice_balance(invoice),
        "order_id": order.name,
        "shipment_id": shipment.name if shipment else None,
        "invoice": invoice.name,
        "delivery_note": source.delivery_note,
        "sales_order": order.sales_order,
        "currency": invoice.currency,
        "base_currency": frappe.db.get_value("Company", invoice.company, "default_currency"),
        "base_total": str(invoice.base_grand_total), "exchange_rate": str(invoice.conversion_rate),
        "total": str(invoice.grand_total),
        "net_total": str(invoice.net_total),
        "tax_total": str(invoice.total_taxes_and_charges),
        "billing": frappe.parse_json(source.billing_snapshot) if source.billing_snapshot else None,
        "lines": [{"item_code": r.item_code, "quantity": int(r.qty), "rate": str(r.rate), "amount": str(r.amount),
                   **tracking.get(r.dn_detail, {})} for r in invoice.items],
    }


def billing_profile(access, payload):
    profiles = frappe.conf.get("smartstock_sales_billing") or {}
    from smartstock import commerce
    config = commerce.settings(access)
    uses_datev = config["provider"] == "datev"
    manual = config["provider"] in ("generic", "datev")
    if config["tax_template"] or config["country"] == "PS":
        return {"local": True, "name": "", "vat_id": "", "country": config["country"],
                "template": commerce.template(access, config["tax_template"])}, manual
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
    return billing, manual


def apply_billing(invoice, billing):
    if billing:
        from erpnext.controllers.accounts_controller import get_taxes_and_charges

        if not billing.get("local") and invoice.currency != "EUR":
            raise AccessError("invoice_billing_review", 409, "The delivery must be billed in EUR.")
        if billing.get("local"):
            billing["name"] = invoice.customer_name or frappe.db.get_value("Customer", invoice.customer, "customer_name")
        invoice.customer_name = billing["name"]
        invoice.tax_id = billing["vat_id"]
        invoice.taxes_and_charges = billing["template"]
        invoice.set("taxes", get_taxes_and_charges("Sales Taxes and Charges Template", billing["template"]) or [])


def issue_invoice(payload: dict[str, Any]) -> dict[str, Any]:
    """Create the Sales Invoice from the Delivery Note with Update Stock off. A repeat returns the original invoice."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference", "billing", "shipment_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    ref = _reference(payload)
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    shipment = shipments.locate(order, payload.get("shipment_id"), write=True)
    source = shipment or order
    if source.sales_invoice:
        return _view(order, frappe.get_doc("Sales Invoice", source.sales_invoice), shipment)
    if source.status != "dispatched" or not source.delivery_note:
        raise AccessError("order_state", 409, "Only a dispatched order can be invoiced.")
    billing, uses_datev = billing_profile(access, payload)
    rates = {}
    note = frappe.get_doc("Delivery Note", source.delivery_note)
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
        invoice = make_sales_invoice(source.delivery_note)
        from smartstock.commerce import apply_rate, money
        apply_rate(invoice, order)
        apply_billing(invoice, billing)
        invoice.update_stock = 0
        # A customer can have other orders and unallocated receipts.
        invoice.only_include_allocated_payments = 1
        invoice.remarks = f"SmartStock invoice of order {order.external_order_id} [{ref}] by {access.actor}"
        for row in invoice.items:
            row.rate = rates[row.item_code]
        invoice.flags.ignore_permissions = True
        invoice.insert()
        if order.order_source:
            from decimal import Decimal
            expected = sum(Decimal(str(rates[r.item_code])) * Decimal(str(r.qty)) for r in invoice.items)
            if (money(invoice.grand_total) != money(expected)
                    or invoice.currency != order.agreed_currency or invoice.conversion_rate != order.locked_rate):
                raise AccessError("invoice_billing_review", 409, "Check inclusive taxes, currency and agreed selling prices.")
        if frappe.db.get_value("Sales Order", order.sales_order, "advance_paid"):
            if {item.sales_order for item in invoice.items} != {order.sales_order}:
                raise AccessError("order_state", 409, "Check the order linked to the shipment.")
            invoice.set_advances()
        invoice.submit()
        invoice.reload()
    from smartstock.warranty import snapshot
    snapshot(access, invoice, note)
    frappe.db.set_value(source.doctype, source.name, {"sales_invoice": invoice.name, "billing_snapshot": frappe.as_json(billing) if billing else None})
    source.reload()
    if not uses_datev:
        excluded = ("synchronization", "billing", "shipment_id", "total_amount", "outstanding_amount", "paid_amount", "payment_status")
        _queue(access, order, invoice, {k: v for k, v in _view(order, invoice, shipment).items() if k not in excluded} | {"external_order_id": order.external_order_id, "customer": invoice.customer, "company_id": access.company_id})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "invoice_issued", {}, {"invoice": invoice.name, "delivery_note": source.delivery_note, "reference": ref})
    return _view(order, invoice, shipment)


def get_invoice(company_id: str, order_id: str, shipment_id=None) -> dict[str, Any]:
    access = _finance(public_uuid(company_id, "company_id"))
    order, _status = _locked_order(access, order_id)
    shipment = shipments.locate(order, shipment_id)
    source = shipment or order
    if not source.sales_invoice:
        raise AccessError("invoice_not_found", 404, "This order has no invoice yet.")
    return _view(order, frappe.get_doc("Sales Invoice", source.sales_invoice), shipment)


def returnable_items(company_id: str, order_id: str, shipment_id=None) -> dict[str, Any]:
    access = _return_access(company_id)
    order, _status = _locked_order(access, order_id)
    shipment = shipments.locate(order, shipment_id)
    source = shipment or order
    if source.status not in ("dispatched", "partially_returned") or not source.delivery_note:
        raise AccessError("order_state", 409, "Only a dispatched order can be returned.")
    return {"company_id": access.company_id, "order_id": order.name,
            "shipment_id": shipment.name if shipment else None,
            "lines": shipment_returns.available(source)}


def return_history(company_id: str, order_id: str, shipment_id=None) -> dict[str, Any]:
    access = _return_access(company_id)
    order, _status = _locked_order(access, order_id)
    shipment = shipments.locate(order, shipment_id)
    source = shipment or order
    if not source.delivery_return:
        return {"returns": []}
    records = frappe.get_all(
        shipment_returns.SHIPMENT_RETURN, _return_scope(order, shipment),
        ["name", "delivery_return", "credit_note", "disposition", "stock_entry"], order_by="creation desc, name desc",
    )
    if not records:
        records = [frappe._dict(
            name=None, delivery_return=source.delivery_return, credit_note=source.credit_note,
            disposition=source.return_disposition, stock_entry=source.return_stock_entry,
        )]
    skus = {row.item: row.sku for row in frappe.get_all(PRODUCT, {"company": access.company_id}, ["item", "sku"])}
    history = []
    for record in records:
        receipt = frappe.get_doc("Delivery Note", record.delivery_return)
        identities = delivery_identities(access.erpnext_company, receipt.name)
        history.append({
            "return_id": record.name, "delivery_return": receipt.name, "posting_date": str(receipt.posting_date),
            "credit_note": record.credit_note or None, "disposition": record.disposition or None,
            "stock_entry": record.stock_entry or None,
            "lines": [{"sku": skus.get(row.item_code) or row.item_code, "quantity": abs(row.qty), **identities.get(row.name, {})}
                      for row in receipt.items],
        })
    return {"returns": history}


def _return_scope(order, shipment):
    filters = {"company": order.company, "order": order.name}
    if shipment:
        filters["shipment"] = shipment.name
    return filters


def return_shipment(payload: dict[str, Any]) -> dict[str, Any]:
    """Receive a dispatched shipment into a warehouse excluded from stock allocation."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference", "lines", "shipment_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _return_access(payload.get("company_id"))
    ref = _reference(payload)
    requested = shipment_returns.requested(payload.get("lines"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, _status = _locked_order(access, payload.get("order_id"))
    shipment = shipments.locate(order, payload.get("shipment_id"), write=True)
    source = shipment or order
    status = source.status
    if not source.delivery_note:
        raise AccessError("order_state", 409, "Choose the shipment to return.")
    registered = frappe.db.get_value(shipment_returns.SHIPMENT_RETURN, {**_return_scope(order, shipment), "reference": ref}, "name", for_update=True)
    if registered:
        previous = frappe.get_doc(shipment_returns.SHIPMENT_RETURN, registered)
        if frappe.parse_json(previous.request_json)["requested"] != requested:
            raise AccessError("idempotency_conflict", 409, "A different return already uses this reference.")
        return _returned(order, previous, shipment)
    if status in ("return_inspection", "returned") and not source.partial_return_id and requested is None:
        return _returned(order, shipment=shipment)
    if status not in ("dispatched", "partially_returned"):
        raise AccessError("order_state", 409, "Only a dispatched order can be returned.")
    wanted = None
    tracked, mapped = (), {}
    if requested is not None or status == "partially_returned":
        wanted, tracked, mapped = shipment_returns.plan(source, requested)
    details = {name: int(info.quantity) for name, info in mapped.items()}
    from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as delivery_return

    from smartstock.assembly import _warehouse

    quarantine = _warehouse(access.erpnext_company, QUARANTINE)
    if frappe.db.exists(LOCATION, {"erpnext_warehouse": quarantine}) or not frappe.db.exists(
        "Warehouse", {"name": quarantine, "company": access.erpnext_company, "is_group": 0, "disabled": 0},
    ):
        raise AccessError("return_quarantine_unavailable", 409, "The quarantine warehouse must be active and separate from saleable shelves.")
    with _as_erpnext():
        back = delivery_return(source.delivery_note)
        if wanted is not None:
            shipment_returns.restrict_document(back, wanted, tracked, details)
        back.set_warehouse = quarantine
        for row in [*back.items, *(back.packed_items or [])]:
            row.warehouse = quarantine
        for row in back.items:
            if row.dn_detail and frappe.db.get_value("Delivery Note Item", row.dn_detail, "serial_and_batch_bundle"):
                # Let ERPNext construct the inbound bundle from the original delivery's outbound bundle.
                row.use_serial_batch_fields = 0
                row.serial_no = None
                row.batch_no = None
        back.remarks = f"SmartStock return of order {order.external_order_id} [{ref}] by {access.actor}"
        back.flags.ignore_permissions = True
        back.insert()
        if mapped:
            return_identities.attach_to_return(back, mapped)
        back.submit()
    installment = None
    if wanted is not None:
        installment = frappe.get_doc({
            "doctype": shipment_returns.SHIPMENT_RETURN, **_return_scope(order, shipment), "reference": ref,
            "request_json": frappe.as_json({"requested": requested, "quantities": wanted, "tracked": sorted(tracked), "details": details}),
            "delivery_return": back.name,
        }).insert(ignore_permissions=True)
    frappe.db.set_value(source.doctype, source.name, {
        "status": "return_inspection", "delivery_return": back.name,
        "partial_return_id": installment.name if installment else None,
    })
    source.reload()
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "shipment_return_received", {"status": status}, {"delivery_return": back.name, "reference": ref})
    from smartstock.customer_portal import return_progress

    return_progress(order, source.delivery_note, "authorized", "received")
    return _returned(order, installment, shipment)


def inspect_return(payload: dict[str, Any]) -> dict[str, Any]:
    """Approve the inspected return and move it out of quarantine exactly once."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference", "disposition", "location_id", "return_id", "shipment_id"})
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
    order, _status = _locked_order(access, payload.get("order_id"))
    shipment = shipments.locate(order, payload.get("shipment_id"), write=True)
    source = shipment or order
    status = source.status
    if not source.delivery_note:
        raise AccessError("order_state", 409, "Choose a delivered shipment to inspect its return.")
    installment = None
    if payload.get("return_id"):
        name = public_uuid(payload["return_id"], "return_id")
        if not frappe.db.exists(shipment_returns.SHIPMENT_RETURN, {"name": name, **_return_scope(order, shipment)}):
            raise AccessError("order_state", 409, "The return is not part of this order.")
        installment = frappe.get_doc(shipment_returns.SHIPMENT_RETURN, name)
        if installment.disposition:
            if (disposition, location) != (installment.disposition, installment.restock_location or None):
                raise AccessError("idempotency_conflict", 409, "A different inspection was already approved.")
            return _returned(order, installment, shipment)
    if (installment.name if installment else None) != (source.partial_return_id or None):
        raise AccessError("order_state", 409, "Select the installment currently in quarantine.")
    if status == "returned" and source.return_disposition:
        if (disposition, location) != (source.return_disposition, source.return_location or None):
            raise AccessError("idempotency_conflict", 409, "A different inspection was already approved.")
        return _returned(order, shipment=shipment)
    if status != "return_inspection":
        raise AccessError("order_state", 409, "Receive the shipment into quarantine before inspecting it.")
    shelves = _shelves(access.company_id) if location else {}
    target = next((warehouse for warehouse, shelf in shelves.items() if shelf["location_id"] == location), None)
    if location and not target:
        raise AccessError("location_not_found", 404, "Choose an active shelf of this company.")
    from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return as invoice_return

    back = frappe.get_doc("Delivery Note", source.delivery_return)
    with _as_erpnext():
        stock_rows = [row for row in back.items if frappe.get_cached_value("Item", row.item_code, "is_stock_item")]
        stock_rows.extend(back.packed_items or [])
        entry = frappe.get_doc({
            "doctype": "Stock Entry",
            "stock_entry_type": "Material Transfer" if target else "Material Issue",
            "company": access.erpnext_company,
            "remarks": f"SmartStock inspection of return {back.name} [{ref}] by {access.actor}",
            "items": [
                {"item_code": row.item_code, "s_warehouse": row.warehouse, "t_warehouse": target, **quantity}
                for row in stock_rows for quantity in shipment_returns.inspection_quantities(row)
            ],
        })
        if entry.items:
            entry.flags.ignore_permissions = True
            entry.insert()
            entry.submit()
        credit = None
        if source.sales_invoice:
            from smartstock.commerce import apply_rate
            credit = invoice_return(source.sales_invoice)
            apply_rate(credit, order)
            if installment:
                plan = frappe.parse_json(installment.request_json)
                shipment_returns.restrict_document(credit, plan["quantities"], plan.get("tracked") or (), plan.get("details"))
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
    completed_status = "partially_returned" if installment and shipment_returns.remaining(source)[1] else "returned"
    frappe.db.set_value(source.doctype, source.name, {
        "status": completed_status,
        "return_disposition": disposition,
        "return_location": location,
        "return_stock_entry": entry.name if entry.items else None,
        "credit_note": credit.name if credit else None,
    })
    source.reload()
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "shipment_return_inspected", {"status": status}, {"disposition": disposition, "location": location, "stock_entry": source.return_stock_entry, "credit_note": source.credit_note, "reference": ref})
    from smartstock.customer_portal import return_progress

    return_progress(order, source.delivery_note, "received", "completed")
    return _returned(order, shipment=shipment)


def _returned(order, installment=None, shipment=None) -> dict[str, Any]:
    source = shipment or order
    credit_note = installment.credit_note if installment else source.credit_note
    credit = frappe.get_doc("Sales Invoice", credit_note) if credit_note else None
    return {
        "order_id": order.name,
        "status": source.status,
        "delivery_note": source.delivery_note,
        "return_id": installment.name if installment else source.partial_return_id,
        "delivery_return": installment.delivery_return if installment else source.delivery_return,
        "invoice": source.sales_invoice or None,
        "credit_note": credit_note or None,
        "credit_total": str(credit.grand_total) if credit else None,
        "disposition": (installment.disposition if installment else source.return_disposition) or None,
        "stock_entry": (installment.stock_entry if installment else source.return_stock_entry) or None,
    }


def print_invoice(company_id: str, order_id: str, format: str = "html", shipment_id=None, locale: str = "de") -> dict[str, Any]:
    """The invoice of an order as a printout. Reads only."""
    data = get_invoice(company_id, order_id, shipment_id)
    document = render_invoice(data, shipment_id, format, locale=locale)
    return {**document, "scope": {
        "company_id": public_uuid(company_id, "company_id"), "order_id": data["order_id"],
        "shipment_id": data["shipment_id"], "invoice": data["invoice"], "locale": locale,
    }}


def render_invoice(data, shipment_id, format, *, locale="de", reference_kind="delivery"):
    from smartstock.picking import _document
    from smartstock.printouts import identifier, labels, page

    t = labels(locale)

    rows = []
    for line in data["lines"]:
        name = frappe.db.get_value("Item", line["item_code"], "item_name")
        if line.get("serial_numbers"):
            name += f" · {t['serials']} " + ", ".join(identifier(n, locale) for n in line["serial_numbers"])
        if line.get("batch_numbers"):
            name += f" · {t['batches']} " + ", ".join(identifier(n, locale) for n in line["batch_numbers"])
        rows.append([name, line["quantity"], line["rate"], line["amount"]])
    if data["billing"]:
        rows.extend([[t["net"], "", data["currency"], data["net_total"]], [t["tax"], "", data["currency"], data["tax_total"]]])
    rows.append([t["total"], "", data["currency"], data["total"]])
    if data.get("base_currency") and data["currency"] != data["base_currency"]:
        rows.append([t["total"], data["exchange_rate"], data["base_currency"], data["base_total"]])
    billing = data["billing"]
    details = ""
    if billing:
        separator = "\u200f · " if locale == "ar" else " · "
        facts = separator.join(value for value in (billing["name"], billing["country"], billing["vat_id"]) if value)
        details = f"<p>{frappe.utils.escape_html(facts)}</p>"
    reference = f"{identifier(data['invoice'], locale)}, {t[reference_kind]} {identifier(data['delivery_note'], locale)}"
    from smartstock.printouts import payment_html
    details += payment_html(data, locale)
    html = page(t["invoice"], reference, [t["description"], t["quantity"], t["price"], t["amount"]], rows, details, locale=locale)
    return _document(shipment_id or data["order_id"], "invoice", html, format)
