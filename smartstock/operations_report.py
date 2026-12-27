"""Scoped ERPNext totals and the SmartStock operational audit trail."""

import csv
import io
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.datev import _date
from smartstock.members import AUDIT
from smartstock.quotes import CUSTOMER
from smartstock.orders import ORDER, WAITING, _as_erpnext, _invalid
from smartstock.receipt_rules import page_window
from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE, _assigned_warehouses
from smartstock.stock_report import _cell, _warehouse_names, stock_totals
from smartstock.suppliers import SUPPLIER_ORDER


def _access(company_id):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if not ({"manage_memberships", "manage_non_owner_memberships"} & set(access.capabilities)):
        raise AccessError("permission_denied", 403, "Operational reporting requires company administration access.")
    return access


# UNION deduplicates documents referenced by more than one operational record.
# Supplier bill lots are receipt-line evidence for the single supplier order
# invoice. A partial receipt preview does not post a second bill.
_SALES = """
    SELECT sales_invoice AS document FROM `tabSmartStock Order` WHERE company = %(company)s
    UNION SELECT credit_note FROM `tabSmartStock Order` WHERE company = %(company)s
    UNION SELECT sales_invoice FROM `tabSmartStock Shipment` WHERE company = %(company)s
    UNION SELECT credit_note FROM `tabSmartStock Shipment` WHERE company = %(company)s
    UNION SELECT sales_invoice FROM `tabSmartStock Repair` WHERE company = %(company)s
    UNION SELECT credit_note FROM `tabSmartStock Shipment Return` WHERE company = %(company)s
"""
_PURCHASES = """
    SELECT purchase_invoice AS document FROM `tabSmartStock Supplier Order` WHERE company = %(company)s
    UNION SELECT purchase_credit FROM `tabSmartStock Supplier Order` WHERE company = %(company)s
"""


def _financial_totals(access, start, end, *, sales):
    # Only static table names and SQL fragments enter the query text.
    table, references = ("tabSales Invoice", _SALES) if sales else ("tabPurchase Invoice", _PURCHASES)
    rows = frappe.db.sql(
        f"""SELECT i.currency, SUM(i.grand_total), SUM(i.base_grand_total)
            FROM `{table}` i JOIN ({references}) refs ON refs.document = i.name
            WHERE i.company = %(erp_company)s AND i.docstatus = 1
              AND i.posting_date BETWEEN %(start)s AND %(end)s
            GROUP BY i.currency ORDER BY i.currency""",
        {"company": access.company_id, "erp_company": access.erpnext_company, "start": start, "end": end},
    )
    result = [{"currency": currency, "total": str(value)} for currency, value, _ in rows]
    base = frappe.get_cached_value("Company", access.erpnext_company, "default_currency")
    if any(currency != base for currency, _, _ in rows):
        result[0].update(base_currency=base, base_total=str(sum(Decimal(str(value)) for _, _, value in rows)))
    return result


def summary(company_id, period_start=None, period_end=None):
    access = _access(company_id)
    business_date = frappe.utils.getdate()
    if period_start is None and period_end is None:
        start, end = business_date.replace(day=1), business_date
    else:
        start, end = _date(period_start, "period_start"), _date(period_end, "period_end")
    if end < start:
        raise _invalid("period_end", "Choose an end date on or after the start date.")
    return {
        "company_id": access.company_id, "business_date": str(business_date), "period_start": str(start), "period_end": str(end),
        "sales": _financial_totals(access, start, end, sales=True),
        "purchases": _financial_totals(access, start, end, sales=False),
        "orders_waiting": frappe.db.count(ORDER, {"company": access.company_id, "status": ["in", list(WAITING)]}),
        "supplier_orders_waiting": frappe.db.count(SUPPLIER_ORDER, {"company": access.company_id, "status": ["in", ["draft", "partial"]]}),
        "stock": stock_totals(access.company_id),
    }


def _receivables_unverified():
    return AccessError("receivables_unverified", 409, "Use the ERPNext receivables report to review unsupported or incomplete entries.")


def _receivables_amount(row, field):
    try:
        amount = Decimal(str(row.get(field)))
    except (InvalidOperation, ValueError) as error:
        raise _receivables_unverified() from error
    if not amount.is_finite():
        raise _receivables_unverified()
    return amount


RECEIVABLES_REHEARSAL_PROFILE = "smartstock_receivables_rehearsal"


def _receivables_rehearsal_enabled(company_id, site):
    profile = frappe.conf.get(RECEIVABLES_REHEARSAL_PROFILE)
    return (
        isinstance(site, str)
        and re.fullmatch(r"fixture-[a-z0-9-]+-a\.smartstock\.localhost", site) is not None
        and isinstance(profile, dict)
        and profile.get(company_id) is True
    )


def _receivables_access(company_id, *, rehearsal_only=False):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Receivables require invoice access.")
    if rehearsal_only and not _receivables_rehearsal_enabled(access.company_id, getattr(frappe.local, "site", None)):
        raise AccessError("receivables_rehearsal_unavailable", 404, "The receivables rehearsal is not enabled here.")
    return access


def _receivables_rehearsal_customer_options(company_id, search=""):
    access = _receivables_access(company_id, rehearsal_only=True)
    if not isinstance(search, str) or len(search.strip()) > 80:
        raise _invalid("search", "Enter up to 80 characters for a customer name.")
    term = search.strip()
    filters = {"company": access.company_id}
    if term:
        literal = term.translate(str.maketrans({'\\': '\\\\', '%': '\\%', '_': '\\_'}))
        filters["display_name"] = ["like", f"%{literal}%"]
    limit = 50
    rows = frappe.get_all(CUSTOMER, filters=filters, fields=["name", "display_name"],
                          order_by="display_name asc, name asc", limit_page_length=limit + 1)
    return {"company_id": access.company_id, "search": term, "business_date": str(frappe.utils.getdate()),
            "has_more": len(rows) > limit,
            "customers": [{"customer_id": row.name, "display_name": row.display_name} for row in rows[:limit]]}


def _customer_receivables_preview(company_id, customer_id, as_of, *, rehearsal_only=False):
    """Single-customer ledger projection. HTTP access is confined to opted-in disposable fixtures."""
    access = _receivables_access(company_id, rehearsal_only=rehearsal_only)
    customer_id = public_uuid(customer_id, "customer_id")
    cutoff = _date(as_of, "as_of")
    if cutoff > frappe.utils.getdate():
        raise _invalid("as_of", "Choose today or an earlier date.")
    customer = frappe.db.get_value(CUSTOMER, {"company": access.company_id, "name": customer_id}, "erp_customer")
    if not customer:
        raise AccessError("customer_not_found", 404, "The sales customer was not found in this company.")

    from erpnext.accounts.report.accounts_receivable.accounts_receivable import execute

    with _as_erpnext():
        _, rows, *_ = execute({"company": access.erpnext_company, "party_type": "Customer", "party": [customer],
                                "report_date": str(cutoff), "ageing_based_on": "Due Date", "age_as_on": "Report Date",
                                "show_future_payments": 0, "in_party_currency": 1})
    invoices, advances, credit_notes_open, seen = [], [], [], set()
    for row in rows:
        if not row:
            continue
        doctype, voucher, currency = (row.get(field) for field in ("voucher_type", "voucher_no", "account_currency"))
        if (row.get("party") != customer or doctype not in ("Sales Invoice", "Payment Entry")
                or not isinstance(voucher, str) or not voucher or not isinstance(currency, str) or not currency
                or (doctype, voucher) in seen):
            raise _receivables_unverified()
        seen.add((doctype, voucher))
        billed = _receivables_amount(row, "invoiced")
        paid = _receivables_amount(row, "paid")
        credits = _receivables_amount(row, "credit_note")
        outstanding = _receivables_amount(row, "outstanding")
        scope = {"name": voucher, "company": access.erpnext_company, "docstatus": 1}
        if doctype == "Sales Invoice" and billed > 0 and paid >= 0 and credits >= 0 and outstanding > 0:
            scope.update({"customer": customer, "is_return": 0})
            due = frappe.db.get_value(doctype, scope, "due_date")
            if not due:
                raise _receivables_unverified()
            invoices.append({"voucher": voucher, "currency": currency, "due_date": str(due),
                             "billed": format(billed, "f"), "allocated_payments": format(paid, "f"),
                             "allocated_credits": format(credits, "f"), "outstanding": format(outstanding, "f")})
        elif doctype == "Sales Invoice" and billed == paid == 0 and credits > 0 and -credits <= outstanding < 0:
            scope.update({"customer": customer, "is_return": 1, "update_stock": 0, "update_outstanding_for_self": 1})
            original = frappe.db.get_value(doctype, scope, "return_against")
            if not original or not frappe.db.exists(doctype, {"name": original, "company": access.erpnext_company,
                                                              "customer": customer, "docstatus": 1, "is_return": 0}):
                raise _receivables_unverified()
            credit_notes_open.append({"voucher": voucher, "invoice": original, "currency": currency,
                                      "unused": format(-outstanding, "f")})
        elif doctype == "Payment Entry" and billed == credits == 0 and paid > 0 and outstanding == -paid:
            scope.update({"party_type": "Customer", "party": customer, "payment_type": "Receive"})
            if not frappe.db.exists(doctype, scope):
                raise _receivables_unverified()
            advances.append({"voucher": voucher, "currency": currency, "unused": format(-outstanding, "f")})
        else:
            raise _receivables_unverified()

    return {"company_id": access.company_id, "as_of": str(cutoff), "customer_id": customer_id,
            "invoices": sorted(invoices, key=lambda row: (row["currency"], row["due_date"], row["voucher"])),
            "unallocated_receipts": sorted(advances, key=lambda row: (row["currency"], row["voucher"])),
            "unallocated_credit_notes": sorted(credit_notes_open, key=lambda row: (row["currency"], row["voucher"]))}



PAYABLES_CUTOFF_REHEARSAL_PROFILE = "smartstock_payables_cutoff_rehearsal"


def _payables_cutoff_rehearsal_enabled(company_id, site):
    profile = frappe.conf.get(PAYABLES_CUTOFF_REHEARSAL_PROFILE)
    return (
        isinstance(site, str)
        and re.fullmatch(r"fixture-[a-z0-9-]+-a\.smartstock\.localhost", site) is not None
        and isinstance(profile, dict)
        and profile.get(company_id) is True
    )


def _payables_cutoff_access(company_id):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Supplier payable rehearsals require invoice access.")
    if not _payables_cutoff_rehearsal_enabled(access.company_id, getattr(frappe.local, "site", None)):
        raise AccessError("payables_cutoff_unavailable", 404, "The supplier payable rehearsal is not enabled here.")
    return access


def _payables_cutoff_mappings(company_id):
    profiles = frappe.conf.get("smartstock_supplier_payables")
    settings = profiles.get(company_id) if isinstance(profiles, dict) else None
    suppliers = settings.get("suppliers") if isinstance(settings, dict) else None
    return suppliers if isinstance(suppliers, dict) else {}


def _supplier_payables_rehearsal_options(company_id, search=""):
    from collections import Counter

    from smartstock.suppliers import SUPPLIER

    access = _payables_cutoff_access(company_id)
    if not isinstance(search, str) or len(search.strip()) > 80:
        raise _invalid("search", "Enter up to 80 characters for a supplier name.")
    term = search.strip()
    mappings = _payables_cutoff_mappings(access.company_id)
    aliases = Counter(value for value in mappings.values() if isinstance(value, str) and value)
    names = sorted(name for name, count in aliases.items() if count == 1)
    live_names = set(frappe.get_all("Supplier", {"name": ["in", names]}, pluck="name")) if names else set()
    ids = sorted(key for key, value in mappings.items() if isinstance(key, str) and isinstance(value, str)
                 and value in live_names)
    filters = {"company": access.company_id, "name": ["in", ids]}
    if term:
        literal = term.translate(str.maketrans({'\\': '\\\\', '%': '\\%', '_': '\\_'}))
        filters["supplier_name"] = ["like", f"%{literal}%"]
    limit = 50
    rows = frappe.get_all(SUPPLIER, filters=filters, fields=["name", "supplier_name"],
                          order_by="supplier_name asc, name asc", limit_page_length=limit + 1) if ids else []
    return {"company_id": access.company_id, "search": term, "business_date": str(frappe.utils.getdate()),
            "has_more": len(rows) > limit,
            "suppliers": [{"supplier_id": row.name, "display_name": row.supplier_name} for row in rows[:limit]]}


def _payables_cutoff_unverified():
    return AccessError("payables_cutoff_unverified", 409,
                       "Review unsupported or incomplete entries in ERPNext Accounts Payable.")


def _payables_cutoff_amount(row, field):
    try:
        amount = Decimal(str(row.get(field)))
    except (InvalidOperation, ValueError) as error:
        raise _payables_cutoff_unverified() from error
    if not amount.is_finite():
        raise _payables_cutoff_unverified()
    # Report arithmetic can yield signed zero. Preserve its precision without
    # returning a negative-looking allocation to the read-only client.
    return amount.copy_abs() if amount.is_zero() else amount


def supplier_payables_rehearsal_snapshot(company_id, supplier_id, as_of, credit_view="0"):
    # Older Finance clients must not get a successful view that omits a credit.
    if credit_view not in ("0", "1"):
        raise _invalid("credit_view", "Choose 0 or 1.")
    return _supplier_payables_cutoff_preview(company_id, supplier_id, as_of,
                                             include_unused_credit_notes=credit_view == "1")


def _supplier_payables_cutoff_preview(company_id, supplier_id, as_of, *, include_unused_credit_notes=False):
    """Read-only rehearsal; unused supplier credits require an internal opt-in."""
    from smartstock.suppliers import SUPPLIER

    access = _payables_cutoff_access(company_id)
    supplier_id = public_uuid(supplier_id, "supplier_id")
    cutoff = _date(as_of, "as_of")
    if cutoff > frappe.utils.getdate():
        raise _invalid("as_of", "Choose today or an earlier date.")
    suppliers = _payables_cutoff_mappings(access.company_id)
    native = suppliers.get(supplier_id)
    if (not isinstance(native, str) or not native
            or not frappe.db.exists(SUPPLIER, {"company": access.company_id, "name": supplier_id})
            or not frappe.db.exists("Supplier", native)):
        raise AccessError("supplier_not_found", 404, "The mapped supplier was not found in the selected company.")
    if sum(value == native for value in suppliers.values()) != 1:
        raise _payables_cutoff_unverified()

    from erpnext.accounts.report.accounts_payable.accounts_payable import execute

    with _as_erpnext():
        _, rows, *_ = execute({"company": access.erpnext_company, "party_type": "Supplier", "party": [native],
                                "report_date": str(cutoff), "ageing_based_on": "Due Date", "age_as_on": "Report Date",
                                "show_future_payments": 0, "in_party_currency": 1})
    invoices, advances, unused_credits, seen = [], [], [], set()
    for row in rows:
        if not row:
            continue
        kind, voucher, currency = (row.get(field) for field in ("voucher_type", "voucher_no", "account_currency"))
        if (row.get("party") != native or kind not in ("Purchase Invoice", "Payment Entry")
                or not isinstance(voucher, str) or not voucher
                or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)
                or (kind, voucher) in seen):
            raise _payables_cutoff_unverified()
        seen.add((kind, voucher))
        billed, paid, credits, outstanding = (
            _payables_cutoff_amount(row, field) for field in ("invoiced", "paid", "credit_note", "outstanding")
        )
        native_scope = {"name": voucher, "company": access.erpnext_company, "docstatus": 1,
                        "posting_date": ["<=", str(cutoff)]}
        if kind == "Purchase Invoice" and billed > 0 and paid >= 0 and credits >= 0 and outstanding > 0:
            due = frappe.db.get_value(kind, {**native_scope, "supplier": native, "is_return": 0}, "due_date")
            if not due:
                raise _payables_cutoff_unverified()
            invoices.append({"voucher": voucher, "currency": currency, "due_date": str(due),
                             "billed": format(billed, "f"), "allocated_payments": format(paid, "f"),
                             "allocated_credits": format(credits, "f"), "outstanding": format(outstanding, "f")})
        elif (include_unused_credit_notes and kind == "Purchase Invoice"
              and billed == paid == 0 and credits > 0 and outstanding == -credits):
            scoped_supplier = {**native_scope, "supplier": native, "currency": currency}
            note = frappe.db.get_value(kind, {**scoped_supplier, "is_return": 1, "update_stock": 0,
                                              "update_outstanding_for_self": 1},
                                       ["return_against", "grand_total"], as_dict=True)
            original = note.get("return_against") if note else None
            if (not isinstance(original, str) or not original or original == voucher
                    or _payables_cutoff_amount(note, "grand_total") != outstanding
                    or not frappe.db.exists(kind, {**scoped_supplier, "name": original, "is_return": 0})):
                raise _payables_cutoff_unverified()
            unused_credits.append({"voucher": voucher, "invoice": original, "currency": currency,
                                   "unused": format(-outstanding, "f")})
        elif kind == "Payment Entry" and billed == credits == 0 and paid > 0 and outstanding == -paid:
            if not frappe.db.exists(kind, {**native_scope, "party_type": "Supplier", "party": native, "payment_type": "Pay"}):
                raise _payables_cutoff_unverified()
            advances.append({"voucher": voucher, "currency": currency, "unused": format(-outstanding, "f")})
        else:
            # No partial result when there is an unhandled credit or journal row.
            raise _payables_cutoff_unverified()

    result = {"company_id": access.company_id, "supplier_id": supplier_id, "as_of": str(cutoff),
              "invoices": sorted(invoices, key=lambda row: (row["currency"], row["due_date"], row["voucher"])),
              "unallocated_advances": sorted(advances, key=lambda row: (row["currency"], row["voucher"]))}
    if include_unused_credit_notes:
        result["unallocated_credit_notes"] = sorted(unused_credits, key=lambda row: (row["currency"], row["voucher"]))
    return result


ORDER_COST_SCOPE_REHEARSAL_PROFILE = "smartstock_order_cost_scope_rehearsal"


def _order_cost_rehearsal_enabled(company_id, site):
    profile = frappe.conf.get(ORDER_COST_SCOPE_REHEARSAL_PROFILE)
    return (isinstance(site, str) and re.fullmatch(r"fixture-[a-z0-9-]+-a\.smartstock\.localhost", site) is not None
            and isinstance(profile, dict) and profile.get(company_id) is True)


def _order_cost_rehearsal_access(company_id):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Invoice access is required to review order cost.")
    if not _order_cost_rehearsal_enabled(access.company_id, getattr(frappe.local, "site", None)):
        raise AccessError("order_cost_rehearsal_unavailable", 404, "The order cost rehearsal is unavailable.")
    return access


def _stocked_dispatch_cost_scope(company_id, order_id):
    """Find exact source rows for one simple, fully posted fixture delivery."""
    from smartstock.shipments import SHIPMENT

    access = _order_cost_rehearsal_access(company_id)
    order_id = public_uuid(order_id, "order_id")
    order = frappe.db.get_value(ORDER, {"company": access.company_id, "name": order_id},
                                ["status", "sales_order", "delivery_note", "delivery_return"], as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "Choose an order from this company.")

    def unverified():
        return AccessError("order_cost_scope_unverified", 409, "The order needs review before reading cost.")

    if (order.status != "dispatched" or not order.sales_order or not order.delivery_note or order.delivery_return
            or frappe.db.exists(SHIPMENT, {"company": access.company_id, "order": order_id})):
        raise unverified()
    company = access.erpnext_company
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise unverified()
    sales = frappe.db.get_value("Sales Order", {"name": order.sales_order, "company": company, "docstatus": 1,
                                                "currency": currency}, "customer")
    if not sales or not frappe.db.exists("Delivery Note", {"name": order.delivery_note, "company": company,
                                                           "currency": currency, "customer": sales, "docstatus": 1, "is_return": 0}):
        raise unverified()
    if (frappe.db.exists("Delivery Note", {"company": company, "return_against": order.delivery_note,
                                           "docstatus": 1, "is_return": 1})
            or frappe.db.exists("Packed Item", {"parenttype": "Delivery Note", "parent": order.delivery_note})):
        raise unverified()

    if frappe.db.exists("Delivery Note Item", {"parenttype": "Delivery Note", "parent": ["!=", order.delivery_note],
                                                 "docstatus": 1, "against_sales_order": order.sales_order}):
        raise unverified()

    def whole_stock_quantity(row):
        try:
            quantity, units = Decimal(str(row.stock_qty)), Decimal(str(row.conversion_factor))
        except (InvalidOperation, ValueError) as error:
            raise unverified() from error
        if (not quantity.is_finite() or quantity <= 0 or quantity != quantity.to_integral_value()
                or not units.is_finite() or units != 1):
            raise unverified()
        return quantity

    ordered = frappe.get_all("Sales Order Item", {"parenttype": "Sales Order", "parent": order.sales_order},
                            ["name", "item_code", "stock_qty", "conversion_factor"],
                            order_by="idx asc, name asc", limit_page_length=101)
    if not ordered or len(ordered) > 100:
        raise unverified()
    expected, outstanding = {}, {}
    for row in ordered:
        if not row.name or not row.item_code or row.name in expected:
            raise unverified()
        expected[row.name] = row.item_code
        outstanding[row.name] = whole_stock_quantity(row)

    details = frappe.get_all("Delivery Note Item", {"parenttype": "Delivery Note", "parent": order.delivery_note},
                             ["name", "item_code", "warehouse", "against_sales_order", "so_detail",
                              "stock_qty", "conversion_factor"],
                             order_by="idx asc, name asc", limit_page_length=101)
    if not details or len(details) > 100:
        raise unverified()
    detail_ids, item_ids, evidence = set(), set(), []
    for row in details:
        if (not row.name or not row.item_code or not row.warehouse or row.name in detail_ids
                or row.against_sales_order != order.sales_order or expected.get(row.so_detail) != row.item_code):
            raise unverified()
        quantity = whole_stock_quantity(row)
        if quantity > outstanding[row.so_detail]:
            raise unverified()
        outstanding[row.so_detail] -= quantity
        detail_ids.add(row.name)
        item_ids.add(row.item_code)
        evidence.append({"detail": row.name, "item": row.item_code, "warehouse": row.warehouse, "quantity": format(quantity, "f")})
    if any(outstanding.values()):
        raise unverified()
    stocked = set(frappe.get_all("Item", {"name": ["in", sorted(item_ids)], "is_stock_item": 1}, pluck="name"))
    if stocked != item_ids:
        raise unverified()
    return {"company_id": access.company_id, "native_company": company, "order_id": order_id,
            "currency": currency, "delivery_note": order.delivery_note, "source_rows": evidence}


def _stocked_dispatch_stock_value(company_id, order_id):
    """Read only the scoped stock movement on an opted-in disposable fixture.

    This is not a GL projection or a verified expense. No endpoint exposes it.
    """
    return _stock_value_for_dispatch_scope(_stocked_dispatch_cost_scope(company_id, order_id))


def _stock_value_for_dispatch_scope(scope):
    """Read stock entries for an already authorized internal scope."""
    from smartstock.profitability import PostedDispatchStockRow, StockDispatchLine, match_dispatch_stock_value

    company, note = scope["native_company"], scope["delivery_note"]

    def unverified():
        return AccessError("order_stock_value_unverified", 409, "The order's posted stock value needs review.")

    items = {line["item"] for line in scope["source_rows"]}
    plain = set(frappe.get_all("Item", {"name": ["in", sorted(items)], "is_stock_item": 1,
                                        "has_serial_no": 0, "has_batch_no": 0}, pluck="name"))
    if items != plain:
        raise unverified()
    # A pending company valuation may move this expense later, even when its
    # triggering voucher is an earlier purchase and not this delivery note.
    if frappe.db.exists("Repost Item Valuation", {"company": company, "docstatus": 1,
                                                  "status": ["not in", ["Completed", "Skipped"]]}):
        raise unverified()

    native = frappe.get_all("Stock Ledger Entry", {
        "company": company, "voucher_type": "Delivery Note", "voucher_no": note, "is_cancelled": 0,
    }, ["company", "voucher_no", "voucher_detail_no", "item_code", "warehouse", "actual_qty",
        "stock_value_difference"], order_by="name asc", limit_page_length=101)
    try:
        matched = match_dispatch_stock_value(
            company, note, lines=[StockDispatchLine(**line) for line in scope["source_rows"]],
            rows=[PostedDispatchStockRow(row.company, row.voucher_no, row.voucher_detail_no, row.item_code,
                                         row.warehouse, format(Decimal(str(row.actual_qty)), "f"),
                                         format(Decimal(str(row.stock_value_difference)), "f")) for row in native],
        )
    except (InvalidOperation, ValueError) as error:
        raise unverified() from error
    return {"company_id": scope["company_id"], "order_id": scope["order_id"], "currency": scope["currency"],
            "delivery_note": note, "stock_value_difference": matched["stock_value_difference"],
            "missing_details": matched["missing_details"]}


def _stocked_dispatch_cogs(company_id, order_id):
    """Independently reconcile posted inventory and GL on one disposable delivery."""
    return _cogs_for_dispatch_scope(_stocked_dispatch_cost_scope(company_id, order_id))


def _cogs_for_dispatch_scope(scope):
    """Read both ledgers for one independently verified fixture delivery scope."""
    from smartstock.profitability import PostedDispatchGLRow, match_stocked_dispatch_cogs

    stock = _stock_value_for_dispatch_scope(scope)
    company, voucher, currency = scope["native_company"], scope["delivery_note"], scope["currency"]
    result = {"company_id": scope["company_id"], "order_id": scope["order_id"], "currency": currency,
              "delivery_note": voucher}
    if stock["stock_value_difference"] is None:
        return {**result, "shipped_cogs": None, "returned_cogs": None, "missing_vouchers": (voucher,)}

    def unverified():
        return AccessError("order_cogs_unverified", 409, "The order's posted cost of goods needs review.")

    note = frappe.get_doc("Delivery Note", voucher)
    if (note.company != company or note.currency != currency or note.docstatus != 1
            or note.is_return or note.get("is_internal_customer") or note.packed_items):
        raise unverified()

    expected = {(row["detail"], row["item"], row["warehouse"]) for row in scope["source_rows"]}
    actual = {(row.name, row.item_code, row.warehouse) for row in note.items}
    if len(note.items) != len(expected) or actual != expected:
        raise unverified()
    warehouses = {row.warehouse for row in note.items}
    if set(frappe.get_all("Warehouse", {"name": ["in", sorted(warehouses)], "company": company, "is_group": 0},
                          pluck="name")) != warehouses:
        raise unverified()

    expense_accounts, inventory_accounts = set(), set()
    account_map = note.get_inventory_account_map()
    for row in note.items:
        if (row.get("target_warehouse") or row.get("serial_and_batch_bundle")
                or row.get("serial_no") or row.get("batch_no") or not row.expense_account):
            raise unverified()
        inventory = note.get_inventory_account_dict(row, account_map, raise_error=False) or {}
        if not inventory.get("account") or inventory.get("account_currency") != currency:
            raise unverified()
        inventory_accounts.add(inventory["account"])
        expense_accounts.add(row.expense_account)

    for accounts, account_type in ((expense_accounts, "Cost of Goods Sold"), (inventory_accounts, "Stock")):
        enabled = frappe.get_all("Account", {"name": ["in", sorted(accounts)], "company": company,
                                              "account_type": account_type, "account_currency": currency,
                                              "disabled": 0, "is_group": 0}, pluck="name")
        if set(enabled) != accounts:
            raise unverified()

    native = frappe.get_all("GL Entry", {"company": company, "voucher_type": "Delivery Note",
                                         "voucher_no": voucher, "is_cancelled": 0},
                            ["name", "company", "voucher_no", "account", "account_currency", "debit", "credit"],
                            order_by="name asc", limit_page_length=401)

    def decimal_string(value):
        amount = Decimal(str(value))
        return format(amount.copy_abs() if amount.is_zero() else amount, "f")

    try:
        matching = match_stocked_dispatch_cogs(
            company, scope["order_id"], currency, voucher, stock_value_difference=stock["stock_value_difference"],
            expense_accounts=sorted(expense_accounts), inventory_accounts=sorted(inventory_accounts),
            entries=[PostedDispatchGLRow(row.name, row.company, row.voucher_no, row.account, row.account_currency,
                                         decimal_string(row.debit), decimal_string(row.credit)) for row in native],
        )
    except (InvalidOperation, ValueError) as error:
        raise unverified() from error
    return {**result, **matching}


def _stocked_split_dispatch_scope(company_id, order_id):
    """Verify the stock-unit sources of a fully dispatched fixture split, without reading cost."""
    return _split_dispatch_sources(company_id, order_id)


def _split_dispatch_sources(company_id, order_id, *, approved_return=None):
    """Resolve full outbound provenance; a caller may pass one verified accepted return."""
    import json

    from smartstock.profitability import (ExpectedSalesOrderStockLine, PostedSplitDispatchLine,
                                          RegisteredSplitDispatch, StockDispatchLine, match_split_dispatch_scope)
    from smartstock.shipment_returns import SHIPMENT_RETURN
    from smartstock.shipments import SHIPMENT

    access = _order_cost_rehearsal_access(company_id)
    order_id = public_uuid(order_id, "order_id")
    filters = {"company": access.company_id, "name": order_id}
    order = frappe.db.get_value(ORDER, filters, ["status", "sales_order", "delivery_note", "delivery_return"], as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "Choose an order from this company.")

    def unverified():
        return AccessError("split_cost_scope_unverified", 409, "The split delivery needs review before reading cost.")

    scope = {"company": access.company_id, "order": order_id}
    if order.status != "dispatched" or not order.sales_order or order.delivery_note or order.delivery_return:
        raise unverified()
    if approved_return is None:
        if frappe.db.exists(SHIPMENT_RETURN, scope):
            raise unverified()
        allowed_return = allowed_original = None
    else:
        if (approved_return["company_id"], approved_return["native_company"], approved_return["order_id"]) != (
            access.company_id, access.erpnext_company, order_id
        ):
            raise unverified()
        ((allowed_return, allowed_original),) = approved_return["return_to_original"].items()
        registered = frappe.get_all(SHIPMENT_RETURN, scope, pluck="name", limit_page_length=2)
        if registered != [approved_return["return_id"]]:
            raise unverified()
    raw = frappe.get_all(SHIPMENT, scope, ["name", "company", "order", "status", "delivery_note",
                         "partial_return_id", "delivery_return", "request_json"],
                         order_by="creation asc, name asc", limit_page_length=51)
    if not 2 <= len(raw) <= 50:
        raise unverified()
    registered = []
    for shipment in raw:
        if not shipment.delivery_note:
            raise unverified()
        if shipment.delivery_note == allowed_original:
            if (shipment.status not in ("partially_returned", "returned")
                    or shipment.partial_return_id != approved_return["return_id"] or shipment.delivery_return != allowed_return):
                raise unverified()
        elif shipment.status != "dispatched" or shipment.partial_return_id or shipment.delivery_return:
            raise unverified()
        try:
            saved = json.loads(shipment.request_json)
        except (ValueError, TypeError) as error:
            raise unverified() from error
        lines = saved.get("lines") if isinstance(saved, dict) else None
        if (not isinstance(lines, list) or not 1 <= len(lines) <= 100
                or any(not isinstance(row, dict) or set(row) != {"item_code", "sku", "quantity"}
                       or type(row["quantity"]) is not int for row in lines)):
            raise unverified()
        registered.append(RegisteredSplitDispatch(shipment.company, shipment.order, shipment.name, shipment.delivery_note,
                                                   tuple((row["item_code"], str(row["quantity"])) for row in lines)))
    ids = sorted({record.voucher for record in registered})
    if len(ids) != len(registered) or (allowed_original is not None and allowed_original not in ids):
        raise unverified()
    company = access.erpnext_company
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise unverified()
    customer = frappe.db.get_value("Sales Order", {"name": order.sales_order, "company": company, "docstatus": 1,
                                                    "currency": currency}, "customer")
    if not customer:
        raise unverified()
    notes = frappe.get_all("Delivery Note", {"name": ["in", ids], "company": company, "docstatus": 1,
                          "currency": currency, "customer": customer, "is_return": 0, "is_internal_customer": 0},
                          pluck="name", limit_page_length=51)
    if sorted(notes) != ids:
        raise unverified()
    native_returns = {"company": company, "return_against": ["in", ids], "docstatus": 1, "is_return": 1}
    if allowed_return is not None:
        if not frappe.db.exists("Delivery Note", {**native_returns, "name": allowed_return, "return_against": allowed_original}):
            raise unverified()
        native_returns["name"] = ["!=", allowed_return]
    # An exact accepted return is expected, but never counted as an outbound note.
    other_delivery_filters = ["not in", [*ids, allowed_return]] if allowed_return else ["not in", ids]
    if (frappe.db.exists("Delivery Note", native_returns)
            or frappe.db.exists("Packed Item", {"parenttype": "Delivery Note", "parent": ["in", ids]})
            or frappe.db.exists("Delivery Note Item", {"parenttype": "Delivery Note", "parent": other_delivery_filters,
                                                       "docstatus": 1, "against_sales_order": order.sales_order})):
        raise unverified()

    def units(row):
        try:
            qty, factor = Decimal(str(row.stock_qty)), Decimal(str(row.conversion_factor))
        except (ValueError, InvalidOperation) as error:
            raise unverified() from error
        if not qty.is_finite() or not factor.is_finite() or factor != 1:
            raise unverified()
        return format(qty, "f")

    ordered = frappe.get_all("Sales Order Item", {"parenttype": "Sales Order", "parent": order.sales_order},
                            ["name", "item_code", "stock_qty", "conversion_factor"], order_by="idx asc, name asc",
                            limit_page_length=101)
    rows = frappe.get_all("Delivery Note Item", {"parenttype": "Delivery Note", "parent": ["in", ids], "docstatus": 1},
                         ["parent", "name", "item_code", "warehouse", "against_sales_order", "so_detail",
                          "stock_qty", "conversion_factor", "target_warehouse", "serial_and_batch_bundle",
                          "serial_no", "batch_no"], order_by="parent asc, idx asc, name asc", limit_page_length=5001)
    if len(ordered) > 100 or len(rows) > 5000 or any(
        row.target_warehouse or row.serial_and_batch_bundle or row.serial_no or row.batch_no for row in rows
    ):
        raise unverified()
    expected = [ExpectedSalesOrderStockLine(row.name, row.item_code, units(row)) for row in ordered]
    posted = [PostedSplitDispatchLine(company, row.against_sales_order, row.so_detail, row.parent,
                                     StockDispatchLine(row.name, row.item_code, row.warehouse, units(row))) for row in rows]
    try:
        matched = match_split_dispatch_scope(access.company_id, company, order_id, order.sales_order,
                                             ordered=expected, shipments=registered, posted=posted)
    except ValueError as error:
        raise unverified() from error
    item_ids, warehouse_ids = {row.item_code for row in rows}, {row.warehouse for row in rows}
    plain = frappe.get_all("Item", {"name": ["in", sorted(item_ids)], "is_stock_item": 1,
                                   "has_serial_no": 0, "has_batch_no": 0}, pluck="name")
    warehouses = frappe.get_all("Warehouse", {"name": ["in", sorted(warehouse_ids)], "company": company, "is_group": 0},
                                pluck="name")
    if set(plain) != item_ids or set(warehouses) != warehouse_ids:
        raise unverified()
    return {"company_id": access.company_id, "native_company": company, "order_id": order_id, "currency": currency,
            "deliveries": {voucher: [{"detail": line.detail, "item": line.item, "warehouse": line.warehouse,
                                      "quantity": line.quantity} for line in lines]
                           for voucher, lines in matched.items()}}


def _stocked_split_dispatch_cogs(company_id, order_id):
    """Reconcile each verified outbound fixture voucher, never a partial total."""
    return _cogs_for_split_sources(_stocked_split_dispatch_scope(company_id, order_id))


def _cogs_for_split_sources(scope):
    from decimal import localcontext

    deliveries = scope["deliveries"]
    if len(deliveries) > 10:
        raise AccessError("split_cogs_scope_unverified", 409, "Too many deliveries for this exact rehearsal.")
    base = {key: scope[key] for key in ("company_id", "order_id", "currency")}
    ledger_scope = {**base, "native_company": scope["native_company"]}
    by_delivery, missing = {}, []
    with localcontext() as ctx:
        ctx.prec = 80
        for voucher, source_rows in deliveries.items():
            result = _cogs_for_dispatch_scope({**ledger_scope, "delivery_note": voucher, "source_rows": source_rows})
            if result["shipped_cogs"] is None:
                missing.append(voucher)
            else:
                by_delivery[voucher] = Decimal(result["shipped_cogs"])
        if missing:
            return {**base, "shipped_cogs": None, "returned_cogs": None, "missing_vouchers": tuple(sorted(missing)),
                    "shipped_cogs_by_delivery": {}}
        return {**base, "shipped_cogs": format(sum(by_delivery.values(), Decimal(0)), "f"), "returned_cogs": "0",
                "missing_vouchers": (), "shipped_cogs_by_delivery": {key: format(v, "f") for key, v in by_delivery.items()}}


def _restocked_installment_provenance(company_id, order_id, return_id):
    """Find one inspected split return and its actual restock on an opted-in fixture."""
    sources = _restocked_installment_sources(company_id, order_id, return_id)
    return {key: sources[key] for key in ("company_id", "order_id", "currency", "return_id",
                                           "return_to_original", "restock_entry")}


def _restocked_installment_sources(company_id, order_id, return_id):
    import json

    from smartstock.invoice import QUARANTINE
    from smartstock.profitability import (PostedRestockDetail, PostedReturnDetail, RegisteredRestockedReturn,
                                          StockDispatchLine, match_restocked_return_scope)
    from smartstock.shipment_returns import SHIPMENT_RETURN
    from smartstock.shipments import SHIPMENT

    access = _order_cost_rehearsal_access(company_id)
    order_id = public_uuid(order_id, "order_id")
    return_id = public_uuid(return_id, "return_id")
    company = access.erpnext_company

    def unverified():
        return AccessError("return_cost_scope_unverified", 409, "Review the accepted return and restock before reading cost.")

    order = frappe.db.get_value(ORDER, {"name": order_id, "company": access.company_id},
                               ["status", "sales_order", "delivery_note", "delivery_return"], as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "Choose an order from this company.")
    if order.status != "dispatched" or not order.sales_order or order.delivery_note or order.delivery_return:
        raise unverified()
    source = frappe.db.get_value(SHIPMENT_RETURN, {"company": access.company_id, "order": order_id, "name": return_id},
                                 ["name", "company", "order", "shipment", "delivery_return", "disposition",
                                  "restock_location", "stock_entry", "request_json"], as_dict=True)
    if (not source or source.disposition != "restock" or not source.shipment or not source.delivery_return
            or not source.restock_location or not source.stock_entry):
        raise unverified()
    shipment = frappe.db.get_value(SHIPMENT, {"name": source.shipment, "company": access.company_id, "order": order_id},
                                   ["delivery_note", "status"], as_dict=True)
    if not shipment or not shipment.delivery_note or shipment.status not in ("partially_returned", "returned"):
        raise unverified()
    original, returned, restock = shipment.delivery_note, source.delivery_return, source.stock_entry
    if frappe.db.exists("Delivery Note", {"company": company, "docstatus": 1, "is_return": 1,
                                          "return_against": original, "name": ["!=", returned]}):
        raise unverified()
    if frappe.db.exists(SHIPMENT_RETURN, {"company": access.company_id, "order": order_id,
                                         "shipment": source.shipment, "name": ["!=", return_id]}):
        raise unverified()
    currency = frappe.db.get_value("Company", company, "default_currency")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise unverified()
    customer = frappe.db.get_value("Sales Order", {"name": order.sales_order, "company": company,
                                                    "currency": currency, "docstatus": 1}, "customer")
    document_scope = {"company": company, "currency": currency, "customer": customer,
                      "docstatus": 1, "is_internal_customer": 0}
    if (not customer or not frappe.db.exists("Delivery Note", {**document_scope, "name": original, "is_return": 0})
            or not frappe.db.exists("Delivery Note", {**document_scope, "name": returned, "is_return": 1,
                                                     "return_against": original})
            or frappe.db.exists("Packed Item", {"parenttype": "Delivery Note", "parent": ["in", [original, returned]]})
            or not frappe.db.exists("Stock Entry", {"company": company, "name": restock, "docstatus": 1,
                                                   "purpose": "Material Transfer", "stock_entry_type": "Material Transfer"})):
        raise unverified()
    quarantine = frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": QUARANTINE, "is_group": 0,
                                                    "disabled": 0}, "name")
    location = frappe.db.get_value(LOCATION, source.restock_location, ["warehouse", "erpnext_warehouse"], as_dict=True)
    location_ok = location and frappe.db.exists(WAREHOUSE, {"name": location.warehouse, "company": access.company_id})
    target = location.erpnext_warehouse if location_ok else None
    if (not quarantine or not target or quarantine == target
            or frappe.db.exists(LOCATION, {"erpnext_warehouse": quarantine})
            or not frappe.db.exists("Warehouse", {"name": target, "company": company, "is_group": 0, "disabled": 0})):
        raise unverified()
    try:
        plan = json.loads(source.request_json)
    except (ValueError, TypeError) as error:
        raise unverified() from error
    counts = plan.get("quantities") if isinstance(plan, dict) else None
    if not isinstance(counts, dict) or not counts or plan.get("tracked") or any(type(q) is not int for q in counts.values()):
        raise unverified()

    def whole(value, factor):
        try:
            qty, units = Decimal(str(value)), Decimal(str(factor))
        except (ValueError, InvalidOperation) as error:
            raise unverified() from error
        if not qty.is_finite() or not units.is_finite() or units != 1 or qty != qty.to_integral_value():
            raise unverified()
        return int(qty)

    def delivery_lines(voucher):
        rows = frappe.get_all("Delivery Note Item", {"parenttype": "Delivery Note", "parent": voucher, "docstatus": 1},
                             ["name", "item_code", "warehouse", "against_sales_order", "dn_detail", "stock_qty",
                              "conversion_factor", "serial_and_batch_bundle", "serial_no", "batch_no"],
                             order_by="idx asc, name asc", limit_page_length=101)
        if not 1 <= len(rows) <= 100 or any(
            row.serial_and_batch_bundle or row.serial_no or row.batch_no for row in rows
        ):
            raise unverified()
        return rows

    initial = delivery_lines(original)
    if any(row.against_sales_order != order.sales_order for row in initial):
        raise unverified()
    receipts = delivery_lines(returned)
    entries = frappe.get_all("Stock Entry Detail", {"parenttype": "Stock Entry", "parent": restock, "docstatus": 1},
                            ["name", "item_code", "s_warehouse", "t_warehouse", "transfer_qty", "conversion_factor",
                             "serial_and_batch_bundle", "serial_no", "batch_no"],
                            order_by="idx asc, name asc", limit_page_length=101)
    if not 1 <= len(entries) <= 100 or any(row.serial_and_batch_bundle or row.serial_no or row.batch_no for row in entries):
        raise unverified()
    stock_items = {row.item_code for row in initial}
    plain = frappe.get_all("Item", {"name": ["in", sorted(stock_items)], "is_stock_item": 1, "has_serial_no": 0,
                                   "has_batch_no": 0}, pluck="name")
    if set(plain) != stock_items:
        raise unverified()

    dispatches = {original: [StockDispatchLine(row.name, row.item_code, row.warehouse, str(whole(row.stock_qty, row.conversion_factor)))
                             for row in initial]}
    native_returns = [PostedReturnDetail(company, returned, original, row.name, row.dn_detail, row.item_code,
                                         row.warehouse, str(whole(row.stock_qty, row.conversion_factor))) for row in receipts]
    native_restock = [PostedRestockDetail(company, restock, row.name, row.item_code, row.s_warehouse, row.t_warehouse,
                                         str(whole(row.transfer_qty, row.conversion_factor))) for row in entries]

    try:
        result = match_restocked_return_scope(
            access.company_id, company, order_id, dispatches=dispatches, posted_returns=native_returns,
            restock_rows=native_restock, returns=[RegisteredRestockedReturn(
                source.company, source.order, return_id, original, returned, restock, quarantine, target,
                tuple((item, str(qty)) for item, qty in counts.items()),
            )],
        )
    except ValueError as error:
        raise unverified() from error

    def verify_moves(kind, voucher, expected):
        rows = frappe.get_all("Stock Ledger Entry", {"company": company, "voucher_type": kind, "voucher_no": voucher,
                                                     "is_cancelled": 0},
                             ["voucher_detail_no", "item_code", "warehouse", "actual_qty"], limit_page_length=201)
        actual = sorted((row.voucher_detail_no, row.item_code, row.warehouse, whole(row.actual_qty, 1)) for row in rows
                        if row.voucher_detail_no and row.item_code and row.warehouse)
        if len(rows) != len(actual) or actual != sorted(expected):
            raise unverified()

    verify_moves("Delivery Note", returned, [(row.detail, row.item, quarantine, -int(row.quantity)) for row in native_returns])
    verify_moves("Stock Entry", restock, [
        (row.detail, row.item, warehouse, sign * int(row.quantity))
        for row in native_restock for warehouse, sign in ((quarantine, -1), (target, 1))
    ])
    return {"company_id": access.company_id, "native_company": company, "order_id": order_id, "currency": currency,
            "return_id": return_id, "return_to_original": result, "restock_entry": restock,
            "return_sources": native_returns}


def _restocked_installment_cogs(company_id, order_id, return_id):
    """Read actual returned cost from two native ledgers, not from the price credit or transfer."""
    return _cogs_for_return_sources(_restocked_installment_sources(company_id, order_id, return_id))


def _cogs_for_return_sources(scope):
    from decimal import localcontext

    from smartstock.profitability import PostedDispatchGLRow, match_restocked_return_cogs

    ((voucher, original),) = scope["return_to_original"].items()
    company, currency = scope["native_company"], scope["currency"]
    result = {key: scope[key] for key in ("company_id", "order_id", "currency", "return_id")}
    result["delivery_return"] = voucher

    def unverified():
        return AccessError("returned_cogs_unverified", 409, "The posted returned goods cost needs review.")

    if frappe.db.exists("Repost Item Valuation", {"company": company, "docstatus": 1,
                                                 "status": ["not in", ["Completed", "Skipped"]]}):
        raise unverified()
    known = {row.detail: (row.item, row.warehouse, -Decimal(row.quantity)) for row in scope["return_sources"]}
    stock = frappe.get_all("Stock Ledger Entry", {"company": company, "voucher_type": "Delivery Note",
                                                "voucher_no": voucher, "is_cancelled": 0},
                           ["voucher_detail_no", "item_code", "warehouse", "actual_qty", "stock_value_difference"],
                           order_by="name asc", limit_page_length=101)

    def amount(value):
        number = Decimal(str(value))
        if not number.is_finite():
            raise unverified()
        return number.copy_abs() if number.is_zero() else number

    seen = set()
    with localcontext() as ctx:
        ctx.prec = 80
        inbound = Decimal(0)
        try:
            for row in stock:
                if (not row.voucher_detail_no or row.voucher_detail_no in seen or
                        known.get(row.voucher_detail_no) != (row.item_code, row.warehouse, amount(row.actual_qty))):
                    raise unverified()
                value = amount(row.stock_value_difference)
                if value < 0:
                    raise unverified()
                seen.add(row.voucher_detail_no)
                inbound += value
        except (InvalidOperation, ValueError) as error:
            raise unverified() from error
    if seen != set(known):
        return {**result, "returned_cogs": None, "missing_vouchers": (voucher,)}

    note = frappe.get_doc("Delivery Note", voucher)
    if (note.company != company or note.currency != currency or note.docstatus != 1
            or not note.is_return or note.return_against != original or note.get("is_internal_customer") or note.packed_items):
        raise unverified()
    if len(note.items) != len(known) or {row.name for row in note.items} != set(known):
        raise unverified()
    expense_accounts, inventory_accounts = set(), set()
    inventory_map = note.get_inventory_account_map()
    for row in note.items:
        if ((row.item_code, row.warehouse) != known[row.name][:2] or row.get("target_warehouse")
                or row.get("serial_and_batch_bundle") or row.get("serial_no") or row.get("batch_no")
                or not row.expense_account):
            raise unverified()
        inventory = note.get_inventory_account_dict(row, inventory_map, raise_error=False) or {}
        if not inventory.get("account") or inventory.get("account_currency") != currency:
            raise unverified()
        expense_accounts.add(row.expense_account)
        inventory_accounts.add(inventory["account"])
    for accounts, category in ((expense_accounts, "Cost of Goods Sold"), (inventory_accounts, "Stock")):
        enabled = frappe.get_all("Account", {"name": ["in", sorted(accounts)], "company": company, "account_type": category,
                                            "account_currency": currency, "disabled": 0, "is_group": 0}, pluck="name")
        if set(enabled) != accounts:
            raise unverified()
    ledger = frappe.get_all("GL Entry", {"company": company, "voucher_type": "Delivery Note",
                                         "voucher_no": voucher, "is_cancelled": 0},
                            ["name", "company", "voucher_no", "account", "account_currency", "debit", "credit"],
                            order_by="name asc", limit_page_length=401)
    try:
        projected = match_restocked_return_cogs(
            company, scope["order_id"], currency, original, voucher, stock_value_difference=format(inbound, "f"),
            expense_accounts=sorted(expense_accounts), inventory_accounts=sorted(inventory_accounts),
            entries=[PostedDispatchGLRow(row.name, row.company, row.voucher_no, row.account, row.account_currency,
                                         format(amount(row.debit), "f"), format(amount(row.credit), "f")) for row in ledger],
        )
    except (InvalidOperation, ValueError) as error:
        raise unverified() from error
    return {**result, **projected}


def _stocked_split_net_cogs(company_id, order_id, return_id):
    """Reconcile one fully delivered fixture order with one exact approved restock."""
    from decimal import localcontext

    accepted = _restocked_installment_sources(company_id, order_id, return_id)
    split = _split_dispatch_sources(company_id, order_id, approved_return=accepted)
    if split["currency"] != accepted["currency"]:
        raise AccessError("split_net_cost_unverified", 409, "The original order and return use different currencies.")
    shipped, returned = _cogs_for_split_sources(split), _cogs_for_return_sources(accepted)
    ((return_voucher, original),) = accepted["return_to_original"].items()
    public = {key: split[key] for key in ("company_id", "order_id", "currency")}
    missing = tuple(sorted(set(shipped["missing_vouchers"]) | set(returned["missing_vouchers"])))
    if missing:
        return {**public, "shipped_cogs": None, "returned_cogs": None, "net_cogs": None, "missing_vouchers": missing}
    with localcontext() as ctx:
        ctx.prec = 80
        gross = Decimal(shipped["shipped_cogs"])
        credit = Decimal(returned["returned_cogs"])
        if credit > Decimal(shipped["shipped_cogs_by_delivery"][original]):
            raise AccessError("split_net_cost_unverified", 409, "Review returned valuation against its original delivery.")
        return {**public, "shipped_cogs": format(gross, "f"), "returned_cogs": format(credit, "f"),
                "net_cogs": format(gross - credit, "f"), "return_voucher": return_voucher, "missing_vouchers": ()}


def _split_buyer_invoice_scope(company_id, order_id, return_id, *, approved_freight=None):
    """Verify goods and optional explicitly approved, retained freight lines, not amounts."""
    from smartstock.shipment_returns import SHIPMENT_RETURN
    from smartstock.shipments import SHIPMENT

    accepted = _restocked_installment_sources(company_id, order_id, return_id)
    outbound = _split_dispatch_sources(company_id, order_id, approved_return=accepted)
    tenant, company = outbound["company_id"], outbound["native_company"]
    currency, order_id = outbound["currency"], outbound["order_id"]
    ((return_note, original_delivery),) = accepted["return_to_original"].items()
    deliveries = outbound["deliveries"]

    def unverified():
        return AccessError("buyer_invoice_scope_unverified", 409, "Review the shipment invoices and linked buyer credit.")

    if currency != accepted["currency"] or not 2 <= len(deliveries) <= 10:
        raise unverified()
    freight_item = freight_account = None
    if approved_freight is not None:
        if (not isinstance(approved_freight, tuple) or len(approved_freight) != 2
                or any(not isinstance(value, str) or not value.strip() or value.strip() != value
                       for value in approved_freight)):
            raise unverified()
        freight_item, freight_account = approved_freight
        if (not frappe.db.exists("Item", {"name": freight_item, "is_stock_item": 0, "is_sales_item": 1,
                                          "disabled": 0, "has_serial_no": 0, "has_batch_no": 0})
                or not frappe.db.exists("Account", {"name": freight_account, "company": company,
                                                   "account_currency": currency, "root_type": "Income",
                                                   "disabled": 0, "is_group": 0})):
            raise unverified()
    records = frappe.get_all(SHIPMENT, {"company": tenant, "order": order_id},
                            ["delivery_note", "sales_invoice"], order_by="name asc", limit_page_length=11)
    invoices = {}
    for row in records:
        if row.delivery_note not in deliveries or row.delivery_note in invoices or not row.sales_invoice:
            raise unverified()
        invoices[row.delivery_note] = row.sales_invoice
    if set(invoices) != set(deliveries) or len(set(invoices.values())) != len(invoices):
        raise unverified()
    credit_note = frappe.db.get_value(SHIPMENT_RETURN, {"company": tenant, "order": order_id, "name": accepted["return_id"],
                                                        "delivery_return": return_note, "disposition": "restock"}, "credit_note")
    if not credit_note or credit_note in invoices.values():
        raise unverified()
    original_invoice = invoices[original_delivery]
    original_docs = sorted(invoices.values())
    if frappe.db.exists("Sales Invoice", {"company": company, "docstatus": 1, "is_return": 1,
                                          "return_against": ["in", original_docs], "name": ["!=", credit_note]}):
        raise unverified()
    if frappe.db.exists("Sales Invoice Item", {"parenttype": "Sales Invoice", "docstatus": 1,
                                              "delivery_note": ["in", sorted(deliveries)],
                                              "parent": ["not in", [*original_docs, credit_note]]}):
        raise unverified()

    def units(row):
        try:
            qty, factor = Decimal(str(row.qty)), Decimal(str(row.conversion_factor))
        except (InvalidOperation, ValueError) as error:
            raise unverified() from error
        if not qty.is_finite() or not factor.is_finite() or factor != 1 or qty != qty.to_integral_value() or qty == 0:
            raise unverified()
        return int(qty)

    def invoice_items(voucher):
        return frappe.get_all("Sales Invoice Item", {"parenttype": "Sales Invoice", "parent": voucher, "docstatus": 1},
                              ["name", "item_code", "qty", "conversion_factor", "delivery_note", "dn_detail",
                               "sales_invoice_item", "income_account", "sales_order", "so_detail"], order_by="idx asc, name asc", limit_page_length=101)

    shared_customer = None
    original_lines, freight_by_invoice = {}, {}
    for delivery, voucher in invoices.items():
        customer = frappe.db.get_value("Delivery Note", {"name": delivery, "company": company,
                                                         "currency": currency, "docstatus": 1}, "customer")
        if not customer or (shared_customer and customer != shared_customer):
            raise unverified()
        shared_customer = customer
        scope = {"name": voucher, "company": company, "customer": customer, "currency": currency,
                 "docstatus": 1, "is_return": 0, "update_stock": 0}
        if not frappe.db.exists("Sales Invoice", scope):
            raise unverified()
        expected = {line["detail"]: (line["item"], int(Decimal(line["quantity"]))) for line in deliveries[delivery]}
        lines = invoice_items(voucher)
        if not lines or len(lines) > 100 or len(lines) not in (len(expected), len(expected) + 1):
            raise unverified()
        seen, names = set(), set()
        for row in lines:
            if not row.name or row.name in names:
                raise unverified()
            names.add(row.name)
            if freight_item and row.item_code == freight_item:
                if (voucher in freight_by_invoice or row.income_account != freight_account or units(row) != 1
                        or any((row.delivery_note, row.dn_detail, row.sales_order, row.so_detail, row.sales_invoice_item))):
                    raise unverified()
                freight_by_invoice[voucher] = row.name
                continue
            if ((freight_account and row.income_account == freight_account)
                    or row.dn_detail in seen or row.delivery_note != delivery
                    or expected.get(row.dn_detail) != (row.item_code, units(row))):
                raise unverified()
            seen.add(row.dn_detail)
            if voucher == original_invoice:
                original_lines[row.name] = (row.item_code, row.dn_detail)
        if set(expected) != seen:
            raise unverified()

    if not frappe.db.exists("Sales Invoice", {"name": credit_note, "company": company, "customer": shared_customer,
                                              "currency": currency, "docstatus": 1, "is_return": 1, "update_stock": 0,
                                              "return_against": original_invoice}):
        raise unverified()
    returned = defaultdict(int)
    for row in accepted["return_sources"]:
        returned[(row.item, row.original_detail)] -= int(row.quantity)
    credit_lines = invoice_items(credit_note)
    if not 1 <= len(credit_lines) <= 100:
        raise unverified()
    seen = set()
    for row in credit_lines:
        link = original_lines.get(row.sales_invoice_item)
        quantity = units(row)
        if (not row.name or row.name in seen or not link or link[0] != row.item_code
                or (freight_account and row.income_account == freight_account)
                or (row.delivery_note and row.delivery_note != original_delivery)
                or (row.dn_detail and row.dn_detail != link[1]) or quantity >= 0 or -quantity > returned.get(link, 0)):
            raise unverified()
        returned[link] += quantity
        seen.add(row.name)
    if any(returned.values()):
        raise unverified()
    return {"company_id": tenant, "native_company": company, "order_id": order_id, "currency": currency,
            "invoice_by_delivery": dict(sorted(invoices.items())), "original_by_credit": {credit_note: original_invoice},
            "freight_by_invoice": dict(sorted(freight_by_invoice.items()))}


def _split_buyer_posted_revenue(company_id, order_id, return_id, *, approved_freight=None):
    """Reconcile invoice goods, approved retained freight and tax without writing."""
    from decimal import localcontext

    from smartstock.profitability import PostedOrderRevenueEvidence, match_order_revenue

    scope = _split_buyer_invoice_scope(company_id, order_id, return_id, approved_freight=approved_freight)
    freight_by_invoice = scope["freight_by_invoice"]
    company, currency = scope["native_company"], scope["currency"]
    invoice_by_delivery, original_by_credit = scope["invoice_by_delivery"], scope["original_by_credit"]
    delivery_by_invoice = {invoice: delivery for delivery, invoice in invoice_by_delivery.items()}

    def unverified():
        return AccessError("buyer_revenue_unverified", 409, "The posted buyer revenue needs review.")

    def amount(value):
        number = Decimal(str(value))
        if not number.is_finite():
            raise unverified()
        return number.copy_abs() if number.is_zero() else number

    def leaves(accounts, *, account_type=None, root_type=None):
        if not accounts:
            return
        filters = {"name": ["in", sorted(accounts)], "company": company, "account_currency": currency, "is_group": 0,
                   "disabled": 0}
        if account_type:
            filters["account_type"] = account_type
        if root_type:
            filters["root_type"] = root_type
        if set(frappe.get_all("Account", filters, pluck="name")) != accounts:
            raise unverified()

    def project(voucher, delivery, original=None):
        doc = frappe.get_doc("Sales Invoice", voucher)
        if (doc.company != company or doc.currency != currency or doc.docstatus != 1 or doc.update_stock
                or bool(doc.is_return) != bool(original) or (doc.return_against or None) != original
                or amount(doc.conversion_rate) != 1 or amount(doc.rounding_adjustment or 0) != 0
                or not doc.debit_to or not doc.customer or not doc.items or len(doc.items) > 100):
            raise unverified()

        freight_name = freight_by_invoice.get(voucher)
        freight_lines = [row for row in doc.items if freight_name and row.name == freight_name]
        goods_lines = [row for row in doc.items if not freight_name or row.name != freight_name]
        if freight_name and (original or len(freight_lines) != 1 or not approved_freight
                             or (freight_lines[0].item_code, freight_lines[0].income_account) != approved_freight):
            raise unverified()
        income_accounts = {row.income_account for row in goods_lines}
        freight_accounts = {row.income_account for row in freight_lines}
        tax_accounts = {row.account_head for row in doc.taxes}
        all_income = income_accounts | freight_accounts
        if (len(income_accounts) != 1 or len(tax_accounts) > 1 or not all(all_income | tax_accounts)
                or (approved_freight and approved_freight[1] in income_accounts)
                or income_accounts & freight_accounts or all_income & tax_accounts
                or doc.debit_to in all_income | tax_accounts
                or any(row.charge_type != "On Net Total" or row.included_in_print_rate for row in doc.taxes)):
            raise unverified()
        leaves(all_income, root_type="Income")
        leaves(tax_accounts, account_type="Tax")
        leaves({doc.debit_to}, account_type="Receivable")
        goods = sum((amount(row.net_amount) for row in goods_lines), Decimal(0))
        freight = sum((amount(row.net_amount) for row in freight_lines), Decimal(0))
        if freight_lines and freight <= 0:
            raise unverified()
        tax = sum((amount(row.tax_amount_after_discount_amount) for row in doc.taxes), Decimal(0))
        expected = (amount(doc.net_total), amount(doc.total_taxes_and_charges), amount(doc.grand_total))
        base_expected = (amount(doc.base_net_total), amount(doc.base_total_taxes_and_charges), amount(doc.base_grand_total))
        if (goods + freight, tax, goods + freight + tax) != expected or base_expected != expected:
            raise unverified()

        native = frappe.get_all("GL Entry", {"company": company, "voucher_type": "Sales Invoice", "voucher_no": voucher,
                                            "is_cancelled": 0},
                                ["name", "company", "voucher_no", "account", "account_currency",
                                 "party_type", "party", "debit", "credit"], order_by="name asc", limit_page_length=401)
        if not native:
            return None
        if len(native) > 400:
            raise unverified()
        seen, coverage = set(), set()
        goods_ledger = freight_ledger = tax_ledger = receivable = Decimal(0)
        for row in native:
            if (not row.name or row.name in seen or (row.company, row.voucher_no, row.account_currency) != (company, voucher, currency)):
                raise unverified()
            seen.add(row.name)
            coverage.add(row.account)
            debit, credit = amount(row.debit), amount(row.credit)
            if debit < 0 or credit < 0 or bool(debit) == bool(credit):
                raise unverified()
            if row.account == doc.debit_to and row.party_type == "Customer" and row.party == doc.customer:
                receivable += debit - credit
            elif row.account in income_accounts and not row.party_type and not row.party:
                goods_ledger += credit - debit
            elif row.account in freight_accounts and not row.party_type and not row.party:
                freight_ledger += credit - debit
            elif row.account in tax_accounts and not row.party_type and not row.party:
                tax_ledger += credit - debit
            else:
                raise unverified()
        if (doc.debit_to not in coverage or not coverage & income_accounts
                or (tax and not coverage & tax_accounts) or (freight and not coverage & freight_accounts)):
            return None
        return PostedOrderRevenueEvidence(company, scope["order_id"], currency, voucher, delivery, original,
                                           format(goods, "f"), format(freight, "f"), format(tax, "f"),
                                           format(goods_ledger + freight_ledger, "f"), format(tax_ledger, "f"),
                                           format(receivable, "f"), posted_goods=format(goods_ledger, "f"),
                                           posted_freight=format(freight_ledger, "f"))

    try:
        with localcontext() as ctx:
            ctx.prec = 80
            evidence = [project(invoice, delivery) for delivery, invoice in invoice_by_delivery.items()]
            evidence.extend(project(voucher, delivery_by_invoice[original], original)
                            for voucher, original in original_by_credit.items())
            totals = match_order_revenue(company, scope["order_id"], currency, invoice_by_delivery=invoice_by_delivery,
                                        original_by_credit=original_by_credit, entries=[row for row in evidence if row is not None])
    except (InvalidOperation, ValueError) as error:
        raise unverified() from error
    return {"company_id": scope["company_id"], "order_id": scope["order_id"], "currency": currency, **totals}


def _split_order_gross_profit(company_id, order_id, return_id, *, approved_freight=None):
    """Combine only the two fixture-verified ledgers for the same order."""
    from decimal import localcontext

    from smartstock.profitability import _percentage

    revenue = _split_buyer_posted_revenue(company_id, order_id, return_id, approved_freight=approved_freight)
    costs = _stocked_split_net_cogs(company_id, order_id, return_id)
    identifiers = {key: revenue[key] for key in ("company_id", "order_id", "currency")}
    if identifiers != {key: costs[key] for key in identifiers}:
        raise AccessError("split_gross_profit_unverified", 409, "Review the revenue and cost sources for this order.")
    result = {**identifiers, "net_revenue": revenue["net_revenue"], "net_cogs": costs["net_cogs"],
              "missing_revenue_vouchers": revenue["missing_vouchers"], "missing_cogs_vouchers": costs["missing_vouchers"],
              "gross_profit": None, "gross_profit_pct": None, "contribution_after_freight": None}
    if (result["missing_revenue_vouchers"] or result["missing_cogs_vouchers"]
            or result["net_revenue"] is None or result["net_cogs"] is None):
        return result
    with localcontext() as ctx:
        ctx.prec = 80
        net_revenue, net_cogs = Decimal(result["net_revenue"]), Decimal(result["net_cogs"])
        gross_profit = net_revenue - net_cogs
        percentage = _percentage(gross_profit, net_revenue)
    return {**result, "gross_profit": format(gross_profit, "f"),
            "gross_profit_pct": None if percentage is None else format(percentage, "f")}


def _split_order_posted_carrier_expense(company_id, order_id, return_id, *, approved_carrier,
                                       bills_by_movement, credits_by_original):
    """Read verified carrier bill and debit-note lines only in a disposable fixture."""
    from decimal import localcontext

    from smartstock.profitability import PostedCarrierChargeEvidence, match_order_carrier_cost

    accepted = _restocked_installment_sources(company_id, order_id, return_id)
    split = _split_dispatch_sources(company_id, order_id, approved_return=accepted)
    company, order, currency = (split[key] for key in ("native_company", "order_id", "currency"))

    def unverified():
        return AccessError("carrier_expense_unverified", 409, "Review the exact carrier bills and debit notes for this order.")

    if (accepted["currency"] != currency or not isinstance(approved_carrier, tuple) or len(approved_carrier) != 4
            or any(not isinstance(value, str) or not value.strip() or value.strip() != value for value in approved_carrier)):
        raise unverified()
    supplier, service, expense, payable = approved_carrier
    if expense == payable:
        raise unverified()
    mapping = {"shipments": tuple(split["deliveries"]), "original_by_return": accepted["return_to_original"],
               "bills_by_movement": bills_by_movement, "credits_by_original": credits_by_original}

    def amount(value):
        number = Decimal(str(value))
        if not number.is_finite():
            raise unverified()
        return abs(number) if number.is_zero() else number

    def project(movement, voucher, claim_line, original=None, original_line=None):
        scope = {"name": voucher, "company": company, "docstatus": 1, "currency": currency,
                 "supplier": supplier, "update_stock": 0, "is_return": int(original is not None)}
        if original is not None:
            scope["return_against"] = original
        if not frappe.db.exists("Purchase Invoice", scope):
            return None
        doc = frappe.get_doc("Purchase Invoice", voucher)
        if ((doc.name, doc.company, doc.currency, doc.supplier, doc.docstatus, doc.update_stock, bool(doc.is_return))
                != (voucher, company, currency, supplier, 1, 0, bool(original))
                or doc.credit_to != payable or (doc.return_against or None) != original
                or len(doc.items) != 1 or doc.taxes or amount(doc.conversion_rate) != 1
                or amount(doc.rounding_adjustment or 0) != 0):
            raise unverified()
        line = doc.items[0]
        if ((line.name, line.item_code, line.expense_account, line.purchase_invoice_item or None)
                != (claim_line, service, expense, original_line)
                or amount(line.conversion_factor) != 1 or amount(line.qty) != (-1 if original else 1)):
            raise unverified()
        charged = amount(line.net_amount)
        if any(amount(total) != charged for total in (doc.net_total, doc.base_net_total,
                                                       doc.grand_total, doc.base_grand_total)):
            raise unverified()
        rows = frappe.get_all("GL Entry", {"company": company, "voucher_type": "Purchase Invoice",
                                          "voucher_no": voucher, "is_cancelled": 0},
                              ["name", "company", "voucher_no", "account_currency", "account", "party_type",
                               "party", "debit", "credit"], order_by="name asc", limit_page_length=101)
        if len(rows) > 100:
            raise unverified()
        used, accounts = set(), set()
        cost = debt = Decimal(0)
        for row in rows:
            if (not row.name or row.name in used
                    or (row.company, row.voucher_no, row.account_currency) != (company, voucher, currency)):
                raise unverified()
            used.add(row.name)
            accounts.add(row.account)
            debit, credit = amount(row.debit), amount(row.credit)
            if debit < 0 or credit < 0 or bool(debit) == bool(credit):
                raise unverified()
            if row.account == expense and not row.party_type and not row.party:
                cost += debit - credit
            elif row.account == payable and (row.party_type, row.party) == ("Supplier", supplier):
                debt += credit - debit
            else:
                raise unverified()
        if accounts != {expense, payable}:
            return None
        return PostedCarrierChargeEvidence(company, order, currency, movement, voucher, claim_line, supplier,
                                           original, original_line, format(charged, "f"), format(cost, "f"), format(debt, "f"))

    try:
        match_order_carrier_cost(company, order, currency, **mapping, entries=[])
        if (not frappe.db.exists("Supplier", {"name": supplier, "disabled": 0})
                or not frappe.db.exists("Item", {"name": service, "is_stock_item": 0, "is_purchase_item": 1,
                                                  "has_serial_no": 0, "has_batch_no": 0, "disabled": 0})):
            raise unverified()
        for account, fields in ((expense, {"root_type": "Expense"}), (payable, {"account_type": "Payable"})):
            if not frappe.db.exists("Account", {"name": account, "company": company, "account_currency": currency,
                                                "disabled": 0, "is_group": 0, **fields}):
                raise unverified()
        if any(claim[2] != supplier for claim in bills_by_movement.values()):
            raise unverified()
        originals = {voucher: (movement, line) for movement, (voucher, line, _) in bills_by_movement.items()}
        approved_links = {(credit, original) for original, claims in credits_by_original.items() for credit, _ in claims}
        actual = frappe.get_all("Purchase Invoice", {"company": company, "docstatus": 1, "is_return": 1,
                                                     "return_against": ["in", sorted(originals)]},
                                ["name", "return_against"], order_by="name asc", limit_page_length=101)
        actual_links = {(row.name, row.return_against) for row in actual}
        if len(actual) > 100 or len(actual_links) != len(actual) or not actual_links <= approved_links:
            raise unverified()
        with localcontext() as ctx:
            ctx.prec = 80
            rows = [project(movement, voucher, line) for voucher, (movement, line) in originals.items()]
            rows.extend(project(originals[original][0], credit, credit_line, original, originals[original][1])
                        for original, claims in credits_by_original.items() for credit, credit_line in claims)
            result = match_order_carrier_cost(company, order, currency, **mapping,
                                              entries=[row for row in rows if row is not None])
    except (InvalidOperation, ValueError) as error:
        raise unverified() from error
    return {"company_id": split["company_id"], "order_id": order, "currency": currency, **result}


def _split_order_contribution(company_id, order_id, return_id, *, approved_carrier, bills_by_movement,
                              credits_by_original, approved_freight=None):
    """Compose the exact fixture order's verified gross profit and net carrier expense."""
    from decimal import localcontext

    from smartstock.profitability import _percentage

    gross = _split_order_gross_profit(company_id, order_id, return_id, approved_freight=approved_freight)
    carrier = _split_order_posted_carrier_expense(company_id, order_id, return_id, approved_carrier=approved_carrier,
                                                 bills_by_movement=bills_by_movement, credits_by_original=credits_by_original)
    keys = ("company_id", "order_id", "currency")
    if tuple(gross[key] for key in keys) != tuple(carrier[key] for key in keys):
        raise AccessError("split_contribution_unverified", 409, "Review the carrier and margin evidence for this order.")
    result = {**gross, "net_carrier_cost": carrier["net_carrier_cost"],
              "missing_carrier_vouchers": carrier["missing_vouchers"], "contribution_pct": None}
    if (gross["gross_profit"] is None or gross["missing_cogs_vouchers"] or gross["missing_revenue_vouchers"]
            or result["net_carrier_cost"] is None or result["missing_carrier_vouchers"]):
        return result
    with localcontext() as ctx:
        ctx.prec = 80
        contribution = Decimal(gross["gross_profit"]) - Decimal(result["net_carrier_cost"])
        percent = _percentage(contribution, Decimal(gross["net_revenue"]))
    return {**result, "contribution_after_freight": format(contribution, "f"),
            "contribution_pct": None if percent is None else format(percent, "f")}


ORDER_PROFITABILITY_REHEARSAL_PROFILE = "smartstock_order_profitability_rehearsal"
_ORDER_PROFITABILITY_PROFILE_FIELDS = {"order_id", "return_id", "buyer_freight", "carrier", "bills", "credits"}


def _profitability_rehearsal_profile(company_id, site):
    if not _order_cost_rehearsal_enabled(company_id, site):
        return None
    profiles = frappe.conf.get(ORDER_PROFITABILITY_REHEARSAL_PROFILE)
    profile = profiles.get(company_id) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict) or set(profile) != _ORDER_PROFITABILITY_PROFILE_FIELDS:
        return None
    carrier, freight, bills, credits = (profile[key] for key in ("carrier", "buyer_freight", "bills", "credits"))
    if (not isinstance(carrier, (tuple, list)) or len(carrier) != 4
            or (freight is not None and (not isinstance(freight, (tuple, list)) or len(freight) != 2))
            or not isinstance(bills, dict) or not 1 <= len(bills) <= 40
            or not isinstance(credits, dict) or len(credits) > 40):
        return None
    try:
        order = public_uuid(profile["order_id"], "order_id")
        return_id = public_uuid(profile["return_id"], "return_id")
    except AccessError:
        return None
    return {**profile, "order_id": order, "return_id": return_id}


def _profitability_rehearsal_order_id(company_id, site):
    profile = _profitability_rehearsal_profile(company_id, site)
    return profile["order_id"] if profile else None


def _order_profitability_rehearsal_snapshot(company_id, order_id):
    """Private fixture projection; caller selects an approved order, never ledger references."""
    access = _order_cost_rehearsal_access(company_id)
    order = public_uuid(order_id, "order_id")

    def unavailable():
        return AccessError("profitability_rehearsal_unavailable", 404, "No approved profitability rehearsal for this order.")

    profile = _profitability_rehearsal_profile(access.company_id, getattr(frappe.local, "site", None))
    if not profile or profile["order_id"] != order:
        raise unavailable()

    def fields(value, length):
        if (not isinstance(value, (tuple, list)) or len(value) != length
                or any(not isinstance(v, str) or not v or len(v) > 140 or v.strip() != v for v in value)):
            raise unavailable()
        return tuple(value)

    bills, credits = profile["bills"], profile["credits"]
    if not isinstance(bills, dict) or not 1 <= len(bills) <= 40 or not isinstance(credits, dict) or len(credits) > 40:
        raise unavailable()
    # Copy only bounded approved profiles. Do not return native voucher, line,
    # supplier, account or credit identifiers in the projected snapshot.
    reviewed_bills = {fields([movement], 1)[0]: fields(claim, 3) for movement, claim in bills.items()}
    reviewed_credits = {}
    for bill, claims in credits.items():
        if not isinstance(claims, (tuple, list)) or not 1 <= len(claims) <= 20:
            raise unavailable()
        reviewed_credits[fields([bill], 1)[0]] = tuple(fields(claim, 2) for claim in claims)
    return_ref = fields([profile["return_id"]], 1)[0]
    freight = fields(profile["buyer_freight"], 2) if profile["buyer_freight"] is not None else None
    result = _split_order_contribution(access.company_id, order, return_ref,
                                       approved_freight=freight, approved_carrier=fields(profile["carrier"], 4),
                                       bills_by_movement=reviewed_bills, credits_by_original=reviewed_credits)
    if (result["company_id"], result["order_id"]) != (access.company_id, order):
        raise unavailable()
    money = ("net_revenue", "net_cogs", "gross_profit", "gross_profit_pct", "net_carrier_cost",
             "contribution_after_freight", "contribution_pct")
    missing = tuple(label for label, key, value in (
        ("revenue", "missing_revenue_vouchers", "net_revenue"),
        ("cost", "missing_cogs_vouchers", "net_cogs"),
        ("carrier", "missing_carrier_vouchers", "net_carrier_cost"),
    ) if result[key] or result[value] is None)
    return {"company_id": access.company_id, "order_id": order, "currency": result["currency"],
            **{key: result[key] for key in money}, "missing_sources": missing, "rehearsal_only": True}


def audit(company_id, page=None, page_size=None):
    access = _access(company_id)
    page, size, offset = page_window(page, page_size)
    filters = {"company": access.company_id}
    rows = frappe.get_all(AUDIT, filters, ["name", "creation", "action", "actor", "target_user"], order_by="creation desc, name asc", limit_start=offset, limit_page_length=size)
    return {"company_id": access.company_id, "rows": rows, "page": page, "page_size": size,
            "total": frappe.db.count(AUDIT, filters)}


def stock_ageing(company_id, as_of):
    access = _access(company_id)
    cutoff = _date(as_of, "as_of")
    if cutoff > frappe.utils.getdate():
        raise _invalid("as_of", "Choose today or an earlier date.")
    warehouses = (
        frappe.get_all(WAREHOUSE, {"company": access.company_id}, pluck="name")
        if "manage_catalog" in access.capabilities else list(_assigned_warehouses(access))
    )
    labels = _warehouse_names(warehouses)
    shelves = {
        row.erpnext_warehouse: (labels[row.warehouse], row.location_code)
        for row in frappe.get_all(
            LOCATION, {"warehouse": ["in", list(labels)]}, ["erpnext_warehouse", "warehouse", "location_code"],
        )
    } if labels else {}
    skus = {
        row.item: row.sku for row in frappe.get_all(PRODUCT, {"company": access.company_id}, ["item", "sku"])
    }
    fields = ["qty", "average_age", "range1", "range2", "range3", "range4", "range1value", "range2value", "range3value", "range4value"]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["sku", "warehouse", "shelf", "quantity", "average_age_days", "qty_0_30", "qty_31_60", "qty_61_90", "qty_91_plus", "value_0_30", "value_31_60", "value_61_90", "value_91_plus"])
    if shelves and skus:
        from erpnext.stock.report.stock_ageing.stock_ageing import execute

        # Keep every company warehouse in the calculation to preserve the age of stock transferred onto a visible shelf.
        columns, rows, *_ = execute(frappe._dict(
            company=access.erpnext_company, to_date=str(cutoff), range="30, 60, 90", show_warehouse_wise_stock=1,
        ))
        names = [column["fieldname"] for column in columns]
        for row in rows:
            data = dict(zip(names, row))
            warehouse, sku = data.get("warehouse"), skus.get(data.get("item_code"))
            if warehouse in shelves and sku:
                label, shelf = shelves[warehouse]
                writer.writerow([_cell(sku), _cell(label), _cell(shelf), *(data[field] for field in fields)])
    return {"company_id": access.company_id, "as_of": str(cutoff),
            "filename": f"stock-ageing-{cutoff}.csv", "csv": output.getvalue()}
