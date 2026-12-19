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
from smartstock.shipment_returns import credit_notes
from smartstock.shipments import financial_rows
from smartstock.repairs import financial_rows as repair_financial_rows
from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE, _assigned_warehouses
from smartstock.stock_report import _cell, _warehouse_names, stock_report
from smartstock.suppliers import SUPPLIER_ORDER


def _access(company_id):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if not ({"manage_memberships", "manage_non_owner_memberships"} & set(access.capabilities)):
        raise AccessError("permission_denied", 403, "Operational reporting requires company administration access.")
    return access


def _financial_totals(doctype, identifiers, access, start, end):
    if not identifiers:
        return []
    rows = frappe.get_all(doctype, {
        "company": access.erpnext_company, "name": ["in", sorted(identifiers)],
        "docstatus": 1, "posting_date": ["between", [start, end]],
    }, ["currency", "grand_total"])
    currencies = defaultdict(Decimal)
    for row in rows:
        currencies[row.currency] += Decimal(str(row.grand_total))
    return [{"currency": currency, "total": str(value)} for currency, value in sorted(currencies.items())]


def summary(company_id, period_start=None, period_end=None):
    access = _access(company_id)
    business_date = frappe.utils.getdate()
    if period_start is None and period_end is None:
        start, end = business_date.replace(day=1), business_date
    else:
        start, end = _date(period_start, "period_start"), _date(period_end, "period_end")
    if end < start:
        raise _invalid("period_end", "Choose an end date on or after the start date.")
    orders = frappe.get_all(ORDER, {"company": access.company_id}, ["status", "sales_invoice", "credit_note"])
    purchases = frappe.get_all(SUPPLIER_ORDER, {"company": access.company_id}, ["status", "purchase_invoice", "purchase_credit"])
    shipments = financial_rows(access.company_id)
    sales_docs = {ref for row in orders + shipments + repair_financial_rows(access.company_id) for ref in (row.sales_invoice, row.credit_note) if ref}
    sales_docs.update(row.credit_note for row in credit_notes(access.company_id))
    purchase_docs = {ref for row in purchases for ref in (row.purchase_invoice, row.purchase_credit) if ref}
    inventory = stock_report(access.company_id)
    return {
        "business_date": str(business_date), "period_start": str(start), "period_end": str(end),
        "sales": _financial_totals("Sales Invoice", sales_docs, access, start, end),
        "purchases": _financial_totals("Purchase Invoice", purchase_docs, access, start, end),
        "orders_waiting": sum(row.status in WAITING for row in orders),
        "supplier_orders_waiting": sum(row.status in ("draft", "partial") for row in purchases),
        "stock": {"on_hand": inventory["total_on_hand"], "reserved": inventory["total_reserved"], "unavailable": inventory["total_unavailable"],
                  "value": inventory["stock_value"], "currency": inventory["currency"]},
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


def audit(company_id, page=None, page_size=None):
    access = _access(company_id)
    page, size, offset = page_window(page, page_size)
    filters = {"company": access.company_id}
    rows = frappe.get_all(AUDIT, filters, ["name", "creation", "action", "actor", "target_user"], order_by="creation desc, name asc", limit_start=offset, limit_page_length=size)
    return {"rows": rows, "page": page, "page_size": size, "total": frappe.db.count(AUDIT, filters)}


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
    return {"filename": f"stock-ageing-{cutoff}.csv", "csv": output.getvalue()}
