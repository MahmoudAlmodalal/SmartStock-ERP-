"""Post supplier bills against immutable receipt valuations and record payments."""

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


def receipt_account(access):
    settings = profile(access.company_id)
    if not settings:
        return None
    company = access.erpnext_company
    configured = _account(settings.get("receipt_clearing_account"), company)
    # ERPNext posts non-stock-updating bills for stock items to this liability
    # under perpetual inventory, even when a different expense account was supplied.
    perpetual, liability = frappe.db.get_value(
        "Company", company, ["enable_perpetual_inventory", "stock_received_but_not_billed"]
    )
    return _account(liability, company) if perpetual else configured


def post_bill(access, order, receipts, amount, reference):
    settings = profile(access.company_id)
    company = access.erpnext_company
    supplier = (settings.get("suppliers") or {}).get(order.supplier)
    if not supplier or not frappe.db.exists("Supplier", {"name": supplier, "disabled": 0}):
        raise AccessError("payables_configuration", 409, "Map this supplier to an active ERPNext supplier.")
    clearing = receipt_account(access)
    payable = _account((settings.get("payable_accounts") or {}).get(order.transaction_currency, settings.get("payable_account")), company, account_type="Payable")
    costs = {}
    if order.transaction_currency:
        from smartstock.suppliers import _costs
        costs = {frappe.db.get_value("SmartStock Company Product", p, "item"): float(cost)
                 for p, cost in _costs(order.name).items()}
        if frappe.db.get_value("Account", payable, "account_currency") != order.transaction_currency:
            raise AccessError("payables_configuration", 409, "Select a payable account matching the invoice currency.")
    template_name = settings.get("purchase_tax_template")
    if template_name and not frappe.db.exists("Purchase Taxes and Charges Template", {"name": template_name, "company": company, "disabled": 0}):
        raise AccessError("payables_configuration", 409, "Configure an active purchase tax template of this company.")
    with _as_erpnext():
        items = []
        for receipt in receipts:
            entry = frappe.get_doc("Stock Entry", receipt["stock_entry"])
            if entry.company != company or entry.docstatus != 1 or entry.stock_entry_type != "Material Receipt":
                raise AccessError("payables_configuration", 409, "A posted supplier receipt no longer matches the company.")
            items.extend({"item_code": row.item_code, "qty": row.qty, "rate": costs[row.item_code] if order.transaction_currency else row.basic_rate, "expense_account": clearing} for row in entry.items)
        if not items:
            raise AccessError("order_state", 409, "The supplier order has no posted receipts.")
        bill = frappe.get_doc({
            "doctype": "Purchase Invoice", "company": company, "supplier": supplier, "bill_no": reference,
            "bill_date": frappe.utils.nowdate(), "update_stock": 0, "credit_to": payable,
            "remarks": f"SmartStock supplier order {order.name}", "items": items,
        })
        if order.transaction_currency:
            bill.currency = order.transaction_currency
            bill.conversion_rate = order.locked_rate
            bill.ignore_pricing_rule = 1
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


def invoice_payments(invoice, company):
    payment = frappe.qb.DocType("Payment Entry")
    reference = frappe.qb.DocType("Payment Entry Reference")
    from frappe.query_builder.functions import Sum

    return (
        frappe.qb.from_(payment)
        .join(reference).on((reference.parent == payment.name) & (reference.parenttype == "Payment Entry"))
        .select(payment.name.as_("payment_entry"), payment.reference_no.as_("reference"), payment.posting_date,
                Sum(reference.allocated_amount).as_("amount"))
        .where((payment.company == company) & (payment.docstatus == 1) & (payment.payment_type == "Pay") &
               (reference.reference_doctype == "Purchase Invoice") & (reference.reference_name == invoice))
        .groupby(payment.name, payment.reference_no, payment.posting_date)
        .orderby(payment.posting_date, payment.name)
        .run(as_dict=True)
    )


def post_payment(access, order, reference, amount):
    settings = profile(access.company_id) or {}
    account = _account((settings.get("payment_accounts") or {}).get(order.transaction_currency, settings.get("payment_account")), access.erpnext_company, account_type=["in", ["Bank", "Cash"]])
    from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

    with _as_erpnext():
        invoice = frappe.db.get_value("Purchase Invoice", order.purchase_invoice, ["company", "docstatus", "outstanding_amount", "currency"], as_dict=True, for_update=True)
        if not invoice or invoice.company != access.erpnext_company or invoice.docstatus != 1:
            raise AccessError("order_state", 409, "The supplier invoice is not posted in this company.")
        if amount > Decimal(str(invoice.outstanding_amount)).quantize(CENT):
            raise _invalid("amount", "The recorded payment cannot exceed the outstanding amount.")
        entry = get_payment_entry("Purchase Invoice", order.purchase_invoice, bank_account=account, party_amount=float(amount))
        allocated = sum((Decimal(str(row.allocated_amount)) for row in entry.references), Decimal(0)).quantize(CENT)
        if (entry.paid_from != account or entry.paid_from_account_currency != invoice.currency
                or entry.paid_to_account_currency != invoice.currency
                or Decimal(str(entry.paid_amount)).quantize(CENT) != amount or allocated != amount):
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
