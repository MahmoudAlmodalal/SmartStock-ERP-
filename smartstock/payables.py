"""Post supplier bills against immutable receipt valuations and record payments."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError
from smartstock.orders import _as_erpnext, _invalid

CENT = Decimal("0.01")
SUPPLIER_BILL_LOT = "SmartStock Supplier Bill Lot"
LOT_EVIDENCE_PROFILE = "smartstock_supplier_bill_lot_evidence"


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


def posted_receipt_bill_lines(access, receipts, *, for_update=True):
    """Read posted lots at current state for a locked bill, or in a read-only snapshot."""
    if not receipts:
        raise AccessError("order_state", 409, "The supplier order has no posted receipts.")

    def invalid_receipt():
        return AccessError("payables_configuration", 409, "The posted receipts no longer match this supplier order.")

    items, seen = [], set()
    for receipt in receipts:
        reference = receipt["stock_entry"]
        if not reference or reference in seen:
            raise invalid_receipt()
        seen.add(reference)
        header = frappe.db.get_value("Stock Entry", {"name": reference, "company": access.erpnext_company,
                                     "docstatus": 1, "stock_entry_type": "Material Receipt"},
                                    ["name", "posting_date"], as_dict=True, for_update=for_update)
        if not header:
            raise invalid_receipt()
        expected = {}
        product_by_item = {}
        for product_id, quantity in receipt["lines"].items():
            item = frappe.db.get_value("SmartStock Company Product", {"name": product_id, "company": access.company_id},
                                       "item", for_update=for_update)
            if not item or item in expected:
                raise invalid_receipt()
            expected[item] = quantity
            product_by_item[item] = product_id
        received = defaultdict(Decimal)
        rows = frappe.db.get_values("Stock Entry Detail", {"parent": header.name, "parenttype": "Stock Entry", "parentfield": "items"},
                                    ["name", "item_code", "qty", "basic_rate", "t_warehouse"], as_dict=True,
                                    order_by="idx asc", for_update=for_update)
        for row in rows:
            if row.item_code not in product_by_item:
                raise invalid_receipt()
            try:
                quantity, rate = Decimal(str(row.qty)), Decimal(str(row.basic_rate))
                if not quantity.is_finite() or quantity != quantity.to_integral_value() or quantity <= 0:
                    raise ValueError("Invalid receipt quantity")
                if not rate.is_finite() or rate <= 0:
                    raise ValueError("Invalid receipt rate")
            except (InvalidOperation, ValueError):
                raise invalid_receipt() from None
            received[row.item_code] += quantity
            items.append({"receipt_line_id": row.name, "stock_entry": header.name,
                          "item_code": row.item_code, "product_id": product_by_item[row.item_code], "qty": quantity, "rate": rate,
                          "location_id": receipt.get("location"), "target_warehouse": row.t_warehouse,
                          "posted_on": str(header.posting_date) if header.posting_date else None})
        if not expected or received != expected:
            raise invalid_receipt()
    return items


def posted_receipt_total(access, receipts, *, for_update=True):
    return sum((row["qty"] * row["rate"] for row in posted_receipt_bill_lines(access, receipts, for_update=for_update)), Decimal(0)).quantize(CENT)


def _bill_lot_records(access, order, bill, paired, currency, supplier):
    """Check each exact submitted child before any immutable link is inserted."""
    def invalid():
        return AccessError("invoice_reconciliation_pending", 409, "Could not verify the native invoice allocations against their receipts.")

    if (not currency or not supplier or bill.company != access.erpnext_company or bill.currency != currency or bill.supplier != supplier
        or bill.docstatus != 1 or bill.update_stock or bill.is_return or not bill.name
        or len(paired) != len(bill.items) or not paired):
        raise invalid()
    current = {id(item) for item in bill.items}
    invoice_lines, receipt_lines, records = set(), set(), []
    for item, source in paired:
        if (id(item) not in current or not item.name or item.parent != bill.name or item.name in invoice_lines
            or not source["receipt_line_id"] or not source["stock_entry"] or source["receipt_line_id"] in receipt_lines
            or item.item_code != source["item_code"]):
            raise invalid()
        try:
            if Decimal(str(item.qty)) != source["qty"] or Decimal(str(item.rate)) != source["rate"]:
                raise invalid()
        except InvalidOperation:
            raise invalid() from None
        invoice_lines.add(item.name)
        receipt_lines.add(source["receipt_line_id"])
        records.append({"doctype": SUPPLIER_BILL_LOT, "company": access.company_id, "supplier_order": order.name,
                        "purchase_invoice": bill.name, "invoice_line_id": item.name,
                        "stock_entry": source["stock_entry"], "receipt_line_id": source["receipt_line_id"],
                        "billed_quantity": int(source["qty"]), "unit_rate": format(source["rate"], "f"), "currency": currency})
    return records


def post_bill(access, order, receipts, amount, reference):
    receipt_rows = posted_receipt_bill_lines(access, receipts)
    profile_value = frappe.conf.get(LOT_EVIDENCE_PROFILE)
    record_lots = not order.transaction_currency and isinstance(profile_value, dict) and profile_value.get(access.company_id) is True
    return _post_bill_from_verified_rows(access, order, receipt_rows, amount, reference, record_lots=record_lots)


def _bill_draft_from_verified_rows(access, order, receipt_rows, reference):
    settings = profile(access.company_id) or {}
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
    items = [{"item_code": row["item_code"], "qty": float(row["qty"]), "rate": costs[row["item_code"]] if order.transaction_currency else float(row["rate"]),
              "expense_account": clearing} for row in receipt_rows]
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
    return bill, supplier


def _post_bill_from_verified_rows(access, order, receipt_rows, amount, reference, *, record_lots):
    company = access.erpnext_company
    with _as_erpnext():
        bill, supplier = _bill_draft_from_verified_rows(access, order, receipt_rows, reference)
        # Preserve the exact children created from each receipt before ERPNext processing.
        if record_lots and len(bill.items) != len(receipt_rows):
            raise AccessError("invoice_reconciliation_pending", 409, "The native draft does not contain exactly the posted receipt lines.")
        paired = tuple(zip(bill.items, receipt_rows)) if record_lots else ()
        bill.insert()
        if Decimal(str(bill.grand_total)).quantize(CENT) != amount:
            raise _invalid("amount", f"Review the receipt values and purchase taxes. ERPNext calculated {bill.grand_total}.")
        bill.submit()
        if record_lots:
            currency = frappe.db.get_value("Company", company, "default_currency")
            for row in _bill_lot_records(access, order, bill, paired, currency, supplier):
                frappe.get_doc(row).insert(ignore_permissions=True)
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


def _payment_draft_matches(entry, invoice_name, invoice, company, account, amount):
    if (entry.payment_type != "Pay" or entry.company != company or entry.party_type != "Supplier"
        or entry.party != invoice.supplier or entry.paid_from != account or entry.paid_from_account_currency != invoice.currency
        or entry.paid_to_account_currency != invoice.currency or not entry.references):
        return False
    if any(row.reference_doctype != "Purchase Invoice" or row.reference_name != invoice_name for row in entry.references):
        return False
    try:
        parts = [Decimal(str(row.allocated_amount)) for row in entry.references]
        paid = Decimal(str(entry.paid_amount))
        return (all(part.is_finite() and part > 0 for part in parts) and paid.is_finite()
                and paid.quantize(CENT) == sum(parts, Decimal(0)).quantize(CENT) == amount)
    except (InvalidOperation, ValueError):
        return False


def post_payment(access, order, reference, amount):
    settings = profile(access.company_id) or {}
    account = _account((settings.get("payment_accounts") or {}).get(order.transaction_currency, settings.get("payment_account")), access.erpnext_company, account_type=["in", ["Bank", "Cash"]])
    from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

    with _as_erpnext():
        invoice = frappe.db.get_value("Purchase Invoice", order.purchase_invoice,
                                      ["company", "supplier", "docstatus", "outstanding_amount", "currency"], as_dict=True, for_update=True)
        if not invoice or invoice.company != access.erpnext_company or invoice.docstatus != 1:
            raise AccessError("order_state", 409, "The supplier invoice is not posted in this company.")
        if amount > Decimal(str(invoice.outstanding_amount)).quantize(CENT):
            raise _invalid("amount", "The recorded payment cannot exceed the outstanding amount.")
        entry = get_payment_entry("Purchase Invoice", order.purchase_invoice, bank_account=account, party_amount=float(amount))
        if not _payment_draft_matches(entry, order.purchase_invoice, invoice, access.erpnext_company, account, amount):
            raise AccessError("supplier_payment_draft_mismatch", 409,
                              "The draft did not match the approved invoice and payment details. This attempt posted no payment.")
        entry.reference_no = reference
        entry.reference_date = frappe.utils.nowdate()
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
    return entry.name


def require_clear_supplier_return_credit(access, invoice):
    """Hold a whole-order stock return if its native bill already has a linked credit."""
    def review_required():
        return AccessError("supplier_credit_review_required", 409,
                           "Finance must review the original bill and any linked credits before returning stock.")

    original = frappe.db.get_value("Purchase Invoice", {"name": invoice, "company": access.erpnext_company,
                                                         "docstatus": 1, "is_return": 0, "update_stock": 0},
                                   "name", for_update=True)
    if not original:
        raise review_required()
    # SmartStock's physical-return credits also leave Update Stock off, because
    # their stock issue is separate. This flag cannot identify price-only credits.
    linked = frappe.db.get_value("Purchase Invoice", {"return_against": original, "company": access.erpnext_company,
                                                       "docstatus": 1, "is_return": 1}, "name", for_update=True)
    if linked:
        raise review_required()


def reverse_bill(invoice):
    from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

    document = make_debit_note(invoice)
    document.update_stock = 0
    document.flags.ignore_permissions = True
    document.insert()
    document.submit()
    return document.name
