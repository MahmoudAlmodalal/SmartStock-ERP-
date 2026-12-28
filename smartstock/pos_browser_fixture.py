"""Bench-only setup and independent readback for the disposable register rehearsal."""
import json
import re

import frappe

from smartstock import commerce, direct_sales
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, PRODUCT_A, SINGLE_RECEIVER, WAREHOUSE_A1
from smartstock.invoice import issue_invoice
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.test_direct_sales import request
from smartstock.test_orders import put_stock
from smartstock.test_receiving import signed_in_as


def _guard():
    if (not re.fullmatch(r"fixture-(ci|pos-[a-z0-9-]+)-a\.smartstock\.localhost", frappe.local.site)
            or getattr(frappe.local, "request", None) is not None
            or frappe.session.user != "Administrator" or not frappe.conf.get("allow_tests")
            or frappe.conf.get("smartstock_pos_fixture") != 1
            or frappe.db.get_value("SmartStock Company", COMPANY_A, "company") != "Fixture Company A"
            or any(frappe.conf.get(k) for k in ("smartstock_accounting_destination",
                                                "smartstock_notification_channel", "smartstock_amazon"))):
        raise ValueError("An isolated register test site is required.")


def prepare():
    _guard()
    if any(frappe.conf.get(k) for k in ("smartstock_receivables", "smartstock_pos_registers",
                                        "smartstock_pos_supervisors")) or frappe.db.count("SmartStock POS Event"):
        raise ValueError("Start with an unused register fixture.")
    company = "Fixture Company A"
    methods = {}
    for method, kind in (("cash", "Cash"), ("card_terminal", "Bank")):
        parent = frappe.db.get_value("Account", {"company": company, "account_type": kind, "is_group": 0},
                                     "parent_account")
        if not parent:
            parent = frappe.db.get_value("Account", {"company": company, "root_type": "Asset", "is_group": 1})
        account = frappe.get_doc({
            "doctype": "Account", "company": company, "parent_account": parent,
            "account_name": f"POS rehearsal {method}", "account_type": kind, "account_currency": "EUR",
        }).insert(ignore_permissions=True)
        mode = frappe.db.get_value("Mode of Payment", {"type": kind, "enabled": 1}, "name")
        if not mode:
            raise ValueError("Missing fixture payment mode.")
        methods[method] = {"mode": mode, "account": account.name}
    with signed_in_as(ADMINISTRATOR):
        commerce.save_settings({"company_id": COMPANY_A, "currencies": ["EUR"]})
        put_stock(4)
        order = direct_sales.create(dict(request(), source="store", currency="EUR",
            customer={"display_name": "POS rehearsal", "phone": "0591234567"},
            lines=[{"product_id": PRODUCT_A, "quantity": 2, "unit_price": "500.00"}]))
        base = {"company_id": COMPANY_A, "order_id": order["order_id"]}
        confirm_pick(base)
        dispatch_order(base)
        issue_invoice(dict(base, operation_reference="pos-browser-invoice"))
        frappe.db.set_value("SmartStock Company Membership",
                            {"company": COMPANY_A, "user": SINGLE_RECEIVER}, "role", "Cashier")
        frappe.db.commit()
    return {"smartstock_pos_registers": {COMPANY_A: {"RC-1": {
        "branch": "Berlin", "warehouse_id": WAREHOUSE_A1, "currency": "EUR",
        "operators": [SINGLE_RECEIVER, ADMINISTRATOR],
    }}}, "smartstock_pos_supervisors": {COMPANY_A: [ADMINISTRATOR]},
            "smartstock_receivables": {COMPANY_A: {"EUR": methods}}, "order_id": base["order_id"]}


def verify(order_id):
    _guard()
    invoice = frappe.db.get_value("SmartStock Order", {"company": COMPANY_A, "name": order_id}, "sales_invoice")
    due = frappe.db.get_value("Sales Invoice", {"name": invoice, "docstatus": 1, "grand_total": 1000,
                                                "company": "Fixture Company A"}, "outstanding_amount")
    payments = frappe.db.sql("""
        SELECT p.payment_method, e.received_amount
          FROM `tabSmartStock Customer Payment` p
          JOIN `tabPayment Entry` e ON e.name = p.payment_entry
          JOIN `tabPayment Entry Reference` r ON r.parent = e.name
         WHERE p.company = %s AND p.`order` = %s AND e.docstatus = 1 AND e.paid_to_account_currency = 'EUR'
           AND e.company = 'Fixture Company A' AND e.payment_type = 'Receive'
           AND r.reference_doctype = 'Sales Invoice' AND r.reference_name = %s
           AND r.allocated_amount = p.amount AND p.amount = e.received_amount
    """, (COMPANY_A, order_id, invoice))
    scope = {"company": COMPANY_A, "register_id": "RC-1", "actor": SINGLE_RECEIVER}
    events = frappe.get_all("SmartStock POS Event", filters=scope, fields=["event_kind", "name", "summary"],
                            order_by="sequence_no asc")
    if (len(payments) != 2 or dict(payments) != {"card_terminal": 320, "cash": 680} or due != 0
            or [row.event_kind for row in events] != ["open", "checkout", "close"]):
        raise ValueError("The native invoice, receipts or register could not be reconciled.")
    reviews = frappe.db.count("SmartStock POS Review", {"closing_event": events[-1].name, "reviewer": ADMINISTRATOR})
    summary = json.loads(events[-1].summary)
    if summary["difference"] != "-10.00" or summary["card_difference"] != "0.00" or reviews != 1:
        raise ValueError("Missing independent review.")
    return {"cash": 680, "card": 320, "difference": -10, "reviews": reviews, "outstanding": due}
