"""Customer access to their company's assigned sales documents and return requests."""

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock import access as auth
from smartstock import invoice, picking, shipments
from smartstock.inventory_trace import delivery_identities
from smartstock.members import _record_audit
from smartstock.orders import ORDER, _invalid, _manager
from smartstock.portal_references import order_reference
from smartstock.quotes import CUSTOMER
from smartstock.receipt_rules import page_window

GRANT = "SmartStock Portal Access"
RETURN = "SmartStock Portal Return"


def _fields(payload, fields):
    if unknown := sorted(set(payload) - set(fields)):
        raise _invalid(unknown[0], "Not accepted.")


def _not_found():
    return AccessError("portal_not_found", 404, "The portal record was not found for this account.")


def staff_access(company_id, customer_id):
    access = _manager(public_uuid(company_id, "company_id"))
    customer_id = public_uuid(customer_id, "customer_id")
    if not frappe.db.exists(CUSTOMER, {"company": access.company_id, "name": customer_id}):
        raise _not_found()
    entries = frappe.get_all(GRANT, {"company": access.company_id, "customer": customer_id}, ["name", "user", "active"], order_by="user asc")
    return {"contacts": [{"grant_id": row.name, "user": row.user, "active": bool(row.active)} for row in entries]}


def set_access(payload):
    _fields(payload, {"company_id", "customer_id", "user", "active"})
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    customer = public_uuid(payload.get("customer_id"), "customer_id")
    user, active = payload.get("user"), payload.get("active")
    if not isinstance(user, str) or not 1 <= len(user.strip()) <= 140 or not isinstance(active, bool):
        raise _invalid("user", "Enter a website user's email and a valid access state.")
    user = user.strip().lower()
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    if not frappe.db.exists(CUSTOMER, {"company": access.company_id, "name": customer}):
        raise _not_found()
    if active and not frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "Website User"}):
        raise _invalid("user", "Choose an active ERPNext Website User.")
    scope = {"company": access.company_id, "customer": customer, "user": user}
    grant = frappe.db.get_value(GRANT, scope, "name", for_update=True)
    if grant:
        frappe.db.set_value(GRANT, grant, "active", int(active))
    elif active:
        grant = frappe.get_doc({"doctype": GRANT, **scope, "active": 1}).insert(ignore_permissions=True).name
    else:
        raise _not_found()
    _record_audit(access.company_id, customer, user, access.actor, "portal_contact_access", {}, {"active": active})
    return {"grant_id": grant, "active": active}


def accounts():
    actor = auth._active_actor()
    grants = frappe.get_all(GRANT, {"user": actor["login"], "active": 1}, ["name", "company", "customer"], order_by="creation asc")
    result = []
    for grant in grants:
        company = frappe.db.get_value(COMPANY, {"name": grant.company, "active": 1}, ["company", "legal_name"], as_dict=True)
        customer = frappe.db.get_value(CUSTOMER, {"name": grant.customer, "company": grant.company}, "display_name")
        if company and customer:
            result.append({"account_id": grant.name, "company": company.legal_name or company.company, "customer": customer})
    return {"accounts": result}


def _identity(account_id, *, write=False):
    actor = auth._active_actor()
    account = public_uuid(account_id, "account_id")
    grant = frappe.db.get_value(GRANT, {"name": account, "user": actor["login"], "active": 1}, ["company", "customer"], as_dict=True)
    if not grant:
        raise _not_found()
    # Mutations take the same locks as contact revocation and staff fulfillment.
    company = frappe.db.get_value(COMPANY, {"name": grant.company, "active": 1}, "company", for_update=write)
    if not company:
        raise _not_found()
    if write and not frappe.db.get_value(GRANT, {"name": account, "user": actor["login"], "active": 1}, "name", for_update=True):
        raise _not_found()
    return actor, grant, company


def _order(grant, order_id, *, write=False):
    name = public_uuid(order_id, "order_id")
    if not frappe.db.get_value(ORDER, {"name": name, "company": grant.company, "sales_customer": grant.customer}, "name", for_update=write):
        raise _not_found()
    return frappe.get_doc(ORDER, name)


def _return_requests(company, orders):
    if not orders:
        return []
    return frappe.get_all(RETURN, {"company": company, "order": ["in", orders]},
                         ["name", "order", "shipment", "delivery_note", "reason", "status"], order_by="creation desc, name desc")


def _search(text, fields):
    if not text:
        return None
    if not isinstance(text, str) or len(text)>140:
        raise AccessError("validation_error", 400, "Invalid search.")
    return {key: ["like", "%" + text.strip() + "%"] for key in fields}


def list_orders(account_id, page=None, page_size=None, search=None):
    _actor, grant, _company = _identity(account_id)
    page, size, offset = page_window(page, page_size)
    filters = {"company": grant.company, "sales_customer": grant.customer}
    order_ids = frappe.get_all(ORDER, filters, pluck="name", order_by="creation desc, name desc", limit_start=offset, limit_page_length=size+1,
                               or_filters=_search(search, ("name", "portal_reference", "external_order_id", "status", "delivery_note", "sales_invoice")))
    more = len(order_ids) > size
    order_ids = order_ids[:size]
    multi = {}
    for shipment in shipments.list_for_orders(grant.company, order_ids):
        multi.setdefault(shipment.order, []).append(shipment)
    requests = {}
    for row in _return_requests(grant.company, order_ids):
        requests.setdefault(row.order, []).append({"request_id": row.name, "delivery_note": row.delivery_note, "status": row.status})
    result = []
    for order_id in order_ids:
        order = frappe.get_doc(ORDER, order_id)
        sent = multi.get(order.name, [])
        delivery = sent or ([order] if order.delivery_note else [])
        result.append({
            "order_id": order.name, "reference": order_reference(order), "display_code": order.portal_reference, "status": order.status,
            "lines": [{"sku": row.seller_sku, "quantity": row.quantity} for row in order.lines],
            "shipments": [{
                "shipment_id": row.name if sent else None, "delivery_note": row.delivery_note,
                "invoice": row.sales_invoice or None, "status": row.status,
            } for row in delivery],
            "return_requests": requests.get(order.name, []),
        })
    return {"orders": result, "page": page, "has_more": more}


def list_repairs(account_id, page=None, search=None):
    from smartstock.repairs import REPAIR

    _, grant, _company = _identity(account_id)
    page, size, offset = page_window(page, None)
    filters = {"company": grant.company, "customer": grant.customer}
    rows = frappe.get_all(REPAIR, filters, ["name", "portal_reference", "device", "serial_number", "status", "sales_invoice"],
                           limit_start=offset, limit_page_length=size+1, order_by="creation desc, name desc",
                           or_filters=_search(search, ("name", "portal_reference", "device", "serial_number", "status", "sales_invoice")))
    return {"repairs": [{"repair_id": row.name, "reference": row.portal_reference, "display_code": row.portal_reference, "device": row.device, "serial_number": row.serial_number,
                         "status": row.status, "invoice": row.sales_invoice or None} for row in rows[:size]],
            "page": page, "has_more": len(rows) > size}


def repair_invoice(account_id, repair_id, format="pdf", locale="de"):
    from smartstock.repairs import REPAIR, _financial_view

    _, grant, company = _identity(account_id)
    ident = public_uuid(repair_id, "repair_id")
    if not frappe.db.exists(REPAIR, {"name": ident, "company": grant.company, "customer": grant.customer}):
        raise _not_found()
    repair = frappe.get_doc(REPAIR, ident)
    customer = frappe.db.get_value(CUSTOMER, {"name": grant.customer, "company": grant.company}, "erp_customer")
    if not customer or not repair.sales_invoice or not frappe.db.exists("Sales Invoice", {
        "name": repair.sales_invoice, "company": company, "customer": customer, "docstatus": 1, "is_return": 0,
    }):
        raise _not_found()
    data = _financial_view(frappe._dict(company_id=grant.company), repair, frappe.get_doc("Sales Invoice", repair.sales_invoice))
    return invoice.render_invoice(data, None, format, locale=locale, reference_kind="repair")


def _document(account_id, order_id, shipment_id=None):
    _actor, grant, company = _identity(account_id)
    order = _order(grant, order_id)
    shipment = shipments.locate(order, shipment_id)
    source = shipment or order
    customer = frappe.db.get_value(CUSTOMER, {"company": grant.company, "name": grant.customer}, "erp_customer")
    if not customer or not source.delivery_note or not frappe.db.exists("Delivery Note", {
        "name": source.delivery_note, "company": company, "customer": customer, "docstatus": 1, "is_return": 0,
    }):
        raise _not_found()
    return order, shipment, company, customer


def document(account_id, order_id, kind, shipment_id=None, format="html", locale="de"):
    order, shipment, company, customer = _document(account_id, order_id, shipment_id)
    source = shipment or order
    if kind == "delivery_note":
        return picking.render_delivery_note(order, shipment, format, locale)
    if kind != "invoice" or not source.sales_invoice or not frappe.db.exists("Sales Invoice", {
        "name": source.sales_invoice, "company": company, "customer": customer, "docstatus": 1, "is_return": 0,
    }):
        raise _not_found()
    native_invoice = frappe.get_doc("Sales Invoice", source.sales_invoice)
    return invoice.render_invoice(invoice._view(order, native_invoice, shipment), shipment_id, format, locale=locale)


def warranties(account_id, order_id, shipment_id=None):
    order, shipment, company, _customer = _document(account_id, order_id, shipment_id)
    source = shipment or order
    stock = delivery_identities(company, source.delivery_note)
    serials = {serial for row in stock.values() for serial in row.get("serial_numbers", [])}
    returned_notes = frappe.get_all("Delivery Note", {"company": company, "return_against": source.delivery_note, "docstatus": 1, "is_return": 1}, pluck="name")
    for note in returned_notes:
        for row in delivery_identities(company, note).values():
            serials.difference_update(row.get("serial_numbers", []))
    if not serials:
        return {"devices": []}
    data = frappe.get_all("Serial No", {"name": ["in", sorted(serials)]}, ["name", "warranty_expiry_date"], order_by="name asc")
    return {"devices": [{"serial": row.name, "warranty_expiry": str(row.warranty_expiry_date) if row.warranty_expiry_date else None} for row in data]}


def request_return(payload):
    _fields(payload, {"account_id", "order_id", "shipment_id", "reason"})
    actor, grant, company = _identity(payload.get("account_id"), write=True)
    order = _order(grant, payload.get("order_id"), write=True)
    shipment = shipments.locate(order, payload.get("shipment_id"), write=True)
    source = shipment or order
    reason = payload.get("reason")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        raise _invalid("reason", "Enter a return reason of up to 500 characters.")
    reason = reason.strip()
    if source.status not in ("dispatched", "partially_returned") or not source.delivery_note:
        raise AccessError("order_state", 409, "Choose a delivered shipment with items still to return.")
    if not frappe.db.exists("Delivery Note", {"company": company, "name": source.delivery_note, "docstatus": 1, "is_return": 0}):
        raise _not_found()
    scope = {"company": grant.company, "customer": grant.customer, "order": order.name, "delivery_note": source.delivery_note}
    previous = frappe.db.get_value(RETURN, {**scope, "status": ["in", ["requested", "authorized"]]},
                                   ["name", "reason", "status"], as_dict=True, for_update=True)
    if previous:
        if previous.reason != reason:
            raise AccessError("order_state", 409, "There is already an open request for this shipment.")
        return {"request_id": previous.name, "status": previous.status}
    row = frappe.get_doc({"doctype": RETURN, **scope, "shipment": shipment.name if shipment else None,
                          "reason": reason, "status": "requested", "requested_by": actor["login"]}).insert(ignore_permissions=True)
    _record_audit(grant.company, order.name, order.external_order_id, actor["login"], "portal_return_requested", {}, {"request": row.name})
    return {"request_id": row.name, "status": row.status}


def return_progress(order, delivery_note, previous, status):
    if not order.sales_customer:
        return
    frappe.db.set_value(RETURN, {"company": order.company, "customer": order.sales_customer, "order": order.name,
                                 "delivery_note": delivery_note, "status": previous}, "status", status)


def staff_returns(company_id, order_id):
    access = _manager(public_uuid(company_id, "company_id"))
    name = public_uuid(order_id, "order_id")
    return {"returns": _return_requests(access.company_id, [name])}


def decide_return(payload):
    _fields(payload, {"company_id", "order_id", "request_id", "status"})
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    order_id = public_uuid(payload.get("order_id"), "order_id")
    request_id = public_uuid(payload.get("request_id"), "request_id")
    decision = payload.get("status")
    if decision not in ("authorized", "rejected"):
        raise _invalid("status", "Choose authorization or rejection.")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    row = frappe.db.get_value(RETURN, {"company": access.company_id, "order": order_id, "name": request_id},
                              ["name", "status", "customer", "shipment"], as_dict=True, for_update=True)
    if not row:
        raise _not_found()
    if row.status == decision:
        return {"request_id": request_id, "status": decision}
    if row.status != "requested":
        raise AccessError("order_state", 409, "The request has already been reviewed.")
    if decision == "authorized":
        order = _order(frappe._dict(company=access.company_id, customer=row.customer), order_id, write=True)
        source = shipments.locate(order, row.shipment or None, write=True) or order
        if source.status not in ("dispatched", "partially_returned"):
            raise AccessError("order_state", 409, "The return can only be authorized before receiving it.")
    frappe.db.set_value(RETURN, request_id, "status", decision)
    _record_audit(access.company_id, order_id, request_id, access.actor, "portal_return_reviewed",
                  {"status": row.status}, {"status": decision})
    return {"request_id": request_id, "status": decision}
