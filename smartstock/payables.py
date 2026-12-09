"""Post supplier bills against immutable receipt valuations and record full payments."""

from decimal import Decimal

import frappe

from smartstock.access import AccessError
from smartstock.orders import _as_erpnext, _invalid

CENT = Decimal("0.01")


def profile(company_id):
    return (frappe.conf.get("smartstock_supplier_payables") or {}).get(company_id)


def _account(account, company, **filters):
    if not account or not frappe.db.exists("Account", {"name": account, "company": company, "is_group": 0, "disabled": 0, **filters}):
        raise AccessError("payables_configuration", 409, "Configure the approved company account for supplier payables.")
    return account


def post_bill(access, order, receipts, amount, reference):
    settings = profile(access.company_id)
    company = access.erpnext_company
    supplier = (settings.get("suppliers") or {}).get(order.supplier)
    if not supplier or not frappe.db.exists("Supplier", {"name": supplier, "disabled": 0}):
        raise AccessError("payables_configuration", 409, "Map this supplier to an active ERPNext supplier.")
    clearing = _account(settings.get("receipt_clearing_account"), company)
    payable = _account(settings.get("payable_account"), company, account_type="Payable")
    template_name = settings.get("purchase_tax_template")
    if template_name and not frappe.db.exists("Purchase Taxes and Charges Template", {"name": template_name, "company": company, "disabled": 0}):
        raise AccessError("payables_configuration", 409, "Configure an active purchase tax template of this company.")
    with _as_erpnext():
        items = []
        for receipt in receipts:
            entry = frappe.get_doc("Stock Entry", receipt["stock_entry"])
            if entry.company != company or entry.docstatus != 1 or entry.stock_entry_type != "Material Receipt":
                raise AccessError("payables_configuration", 409, "A posted supplier receipt no longer matches the company.")
            items.extend({"item_code": row.item_code, "qty": row.qty, "rate": row.basic_rate, "expense_account": clearing} for row in entry.items)
        if not items:
            raise AccessError("order_state", 409, "The supplier order has no posted receipts.")
        bill = frappe.get_doc({
            "doctype": "Purchase Invoice", "company": company, "supplier": supplier, "bill_no": reference,
            "bill_date": frappe.utils.nowdate(), "update_stock": 0, "credit_to": payable,
            "remarks": f"SmartStock supplier order {order.name}", "items": items,
        })
        if template_name:
            from erpnext.controllers.accounts_controller import get_taxes_and_charges

            bill.taxes_and_charges = template_name
            bill.set("taxes", get_taxes_and_charges("Purchase Taxes and Charges Template", template_name) or [])
        bill.flags.ignore_permissions = True
        bill.insert()
        if Decimal(str(bill.grand_total)).quantize(CENT) != amount:
            raise _invalid("amount", f"Review the receipt values and purchase taxes. ERPNext calculated {bill.grand_total}.")
        bill.submit()
    return bill.name


def post_payment(access, order, reference, amount):
    settings = profile(access.company_id) or {}
    account = _account(settings.get("payment_account"), access.erpnext_company, account_type=["in", ["Bank", "Cash"]])
    from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

    with _as_erpnext():
        invoice = frappe.db.get_value("Purchase Invoice", order.purchase_invoice, ["company", "docstatus", "outstanding_amount"], as_dict=True, for_update=True)
        if not invoice or invoice.company != access.erpnext_company or invoice.docstatus != 1:
            raise AccessError("order_state", 409, "The supplier invoice is not posted in this company.")
        if Decimal(str(invoice.outstanding_amount)).quantize(CENT) != amount:
            raise _invalid("amount", "The recorded payment must match the full amount outstanding.")
        entry = get_payment_entry("Purchase Invoice", order.purchase_invoice, bank_account=account)
        if entry.paid_from != account or Decimal(str(entry.paid_amount)).quantize(CENT) != amount:
            raise AccessError("payables_configuration", 409, "The payment account must match the invoice currency and the recorded amount.")
        entry.reference_no = reference
        entry.reference_date = frappe.utils.nowdate()
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
    return entry.name


def reverse_bill(invoice):
    from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

    document = make_debit_note(invoice)
    document.update_stock = 0
    document.flags.ignore_permissions = True
    document.insert()
    document.submit()
    return document.name
