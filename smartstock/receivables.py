"""Project ERPNext allocations in selling currency and receive customer payments."""

import hashlib
import json
import re
from datetime import date
from decimal import Decimal

import frappe

from smartstock import shipments
from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.commerce import money
from smartstock.members import _record_audit
from smartstock.orders import _as_erpnext, _invalid, _locked_order

RECORD = "SmartStock Customer Payment"
TERMINAL = "card_terminal"
METHODS = {"cash": "Cash", "bank_transfer": "Bank", "check": "Bank", TERMINAL: "Bank"}
FIELDS = [
    "name",
    "currency",
    "conversion_rate",
    "party_account_currency",
    "grand_total",
    "rounded_total",
    "customer",
]
EMPTY = {
    "total_amount": None,
    "paid_amount": None,
    "outstanding_amount": None,
    "payment_status": None,
}


def _rate(doc):
    return (
        Decimal(str(doc.conversion_rate))
        if doc.party_account_currency and doc.party_account_currency != doc.currency
        else Decimal(1)
    )


def _total(doc):
    return money(doc.rounded_total or doc.grand_total)


def _summary(total, paid, due, currency):
    due = max(money(0), money(due))
    return {
        "currency": currency,
        "total_amount": str(total),
        "paid_amount": str(money(paid)),
        "outstanding_amount": str(due),
        "payment_status": "paid" if not due else "partial" if paid else "unpaid",
    }


def _payments(company, names, kind="Sales Invoice"):
    if not names:
        return {}
    p = frappe.qb.DocType("Payment Entry")
    r = frappe.qb.DocType("Payment Entry Reference")
    rows = (
        frappe.qb.from_(p)
        .join(r)
        .on(r.parent == p.name)
        .select(
            r.reference_name,
            r.allocated_amount,
            p.payment_type,
            p.paid_amount,
            p.received_amount,
            p.paid_to_account_currency,
        )
        .where(
            (p.company == company)
            & (p.docstatus == 1)
            & (p.party_type == "Customer")
            & (r.reference_doctype == kind)
            & r.reference_name.isin(names)
        )
        .run(as_dict=True)
    )
    amounts = {}
    for row in rows:
        amounts.setdefault(row.reference_name, []).append(row)
    return amounts


def _allocated(doc, payments):
    # ERPNext stores allocations in receivable currency. Keep the actual receipt
    # cents when conversion to that currency lost a fraction of a cent.
    party = received = Decimal(0)
    for row in payments.get(doc.name, []):
        amount = Decimal(str(row.allocated_amount))
        if row.payment_type == "Pay":
            amount = -amount
        party += amount
        if (
            row.payment_type == "Receive"
            and row.paid_to_account_currency == doc.currency
            and row.paid_amount
        ):
            received += (
                amount
                * Decimal(str(row.received_amount))
                / Decimal(str(row.paid_amount))
            )
        else:
            received += amount / _rate(doc)
    return party, money(received)


def invoice_balance(doc, payments=None):
    if payments is None:
        payments = _payments(doc.company, [doc.name])
    party, paid = _allocated(doc, payments)
    outstanding = Decimal(str(doc.outstanding_amount))
    due = money((outstanding + party) / _rate(doc)) - paid
    if outstanding <= 0:
        due = money(0)
    elif money(outstanding + party) == money(_total(doc) * _rate(doc)):
        due = _total(doc) - paid
    return _summary(_total(doc), paid, due, doc.currency)


def _invoices(company, names):
    if not names:
        return []
    return frappe.get_all(
        "Sales Invoice",
        {
            "company": company,
            "name": ["in", list(names)],
            "docstatus": 1,
            "is_return": 0,
        },
        FIELDS + ["outstanding_amount"],
        order_by="posting_date asc, creation asc, name asc",
    )


def _names(order, parts):
    return {row.sales_invoice for row in [order, *parts] if row.sales_invoice}


def balances(company, orders, groups, *, company_id=None):
    """Read once per page. An applied advance leaves the SO and enters the invoice."""
    ids = [row.sales_order for row in orders if row.sales_order]
    if not ids:
        return {}
    sales = {
        so.name: so
        for so in frappe.get_all(
            "Sales Order",
            {"company": company, "name": ["in", ids], "docstatus": 1},
            FIELDS,
        )
    }
    names = {o.name: _names(o, groups.get(o.name, [])) for o in orders}
    invoices = {
        doc.name: doc for doc in _invoices(company, set().union(*names.values()))
    }
    payments = _payments(company, list(invoices))
    advances = _payments(company, ids, "Sales Order")
    result = {}
    for order in orders:
        so = sales.get(order.sales_order)
        parts = groups.get(order.name, [])
        if not so or not names[order.name].issubset(invoices):
            continue
        docs = [invoices[name] for name in names[order.name]]
        if any(d.currency != so.currency or d.customer != so.customer for d in docs):
            continue
        billed = sum((_total(d) for d in docs), money(0))
        complete = bool(
            order.sales_invoice
            or (
                parts
                and all(p.sales_invoice for p in parts)
                and order.status != "partially_dispatched"
            )
        )
        if not complete and not order.agreed_currency:
            continue
        total = billed if complete else _total(so)
        if total <= 0:
            continue
        _, advance = _allocated(so, advances)
        views = [invoice_balance(d, payments) for d in docs]
        paid = advance + sum(Decimal(v["paid_amount"]) for v in views)
        billed_due = sum(Decimal(v["outstanding_amount"]) for v in views)
        due = max(0, total - billed) - advance + billed_due
        result[order.name] = _summary(total, paid, due, so.currency)
        if company_id and billed_due > 0 and due > 0:
            terminal = _method_config(company_id, so.currency, TERMINAL)
            if terminal.get("account") and terminal.get("mode"):
                result[order.name]["terminal_due"] = str(money(min(billed_due, due)))
    return result


def balance(company, order, parts=None):
    if parts is None:
        parts = shipments.list_for_orders(order.company, [order.name])
    return balances(company, [order], {order.name: parts}, company_id=order.company).get(order.name, EMPTY)


def _configuration():
    return AccessError(
        "receivables_configuration",
        409,
        "Check the payment mode, currency and company account.",
    )


def _method_config(company_id, currency, method):
    config = frappe.conf.get("smartstock_receivables")
    for key in (company_id, currency, method):
        config = config.get(key) if isinstance(config, dict) else None
    return config if isinstance(config, dict) else {}


def _post(company_id, so, docs, method, amount, number, day):
    from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

    config = _method_config(company_id, so.currency, method)
    account, mode = config.get("account"), config.get("mode")
    if (
        not account
        or not mode
        or not frappe.db.exists(
            "Mode of Payment", {"name": mode, "enabled": 1, "type": METHODS[method]}
        )
        or not frappe.db.exists(
            "Account",
            {
                "name": account,
                "company": so.company,
                "account_currency": so.currency,
                "account_type": METHODS[method],
                "disabled": 0,
                "is_group": 0,
            },
        )
    ):
        raise _configuration()
    from erpnext.accounts.party import get_party_account_currency

    so.party_account_currency = get_party_account_currency(
        "Customer", so.customer, so.company
    )
    remaining = amount
    allocations = []
    payments = _payments(so.company, [doc.name for doc in docs])
    for doc in docs:
        if not remaining:
            break
        due = Decimal(str(doc.outstanding_amount))
        if due <= 0:
            continue
        balance_due = Decimal(invoice_balance(doc, payments)["outstanding_amount"])
        portion = min(remaining, balance_due)
        allocations.append(
            (
                "Sales Invoice",
                doc.name,
                due if portion == balance_due else money(portion * _rate(doc)),
            )
        )
        remaining -= portion
    if remaining:
        if method == TERMINAL:
            raise _invalid("amount", "The terminal payment exceeds the invoiced balance.")
        allocations.append(("Sales Order", so.name, money(remaining * _rate(so))))
    party = sum(row[2] for row in allocations)
    if any(row[2] <= 0 for row in allocations):
        raise _invalid("amount", "Payment is below the accounting precision.")
    entry = get_payment_entry(
        *allocations[0][:2],
        bank_account=account,
        party_amount=float(party),
        bank_amount=float(amount),
    )
    if (
        entry.paid_to != account
        or entry.party != so.customer
        or entry.company != so.company
        or entry.paid_from_account_currency
        not in (
            so.currency,
            frappe.get_cached_value("Company", so.company, "default_currency"),
        )
    ):
        raise _configuration()
    entry.set("references", [])
    for kind, name, value in allocations:
        entry.append(
            "references",
            {
                "reference_doctype": kind,
                "reference_name": name,
                "allocated_amount": float(value),
            },
        )
    entry.mode_of_payment = mode
    entry.reference_no = number
    entry.reference_date = day
    entry.source_exchange_rate = (
        so.conversion_rate if entry.paid_from_account_currency == so.currency else 1
    )
    entry.target_exchange_rate = so.conversion_rate
    entry.paid_amount = float(party)
    entry.received_amount = float(amount)
    entry.insert(ignore_permissions=True)
    if (
        money(entry.received_amount) != amount
        or entry.paid_to != account
        or money(entry.paid_amount) != party
        or [
            (r.reference_doctype, r.reference_name, money(r.allocated_amount))
            for r in entry.references
        ]
        != allocations
        or money(entry.unallocated_amount)
        or money(entry.difference_amount)
    ):
        raise _configuration()
    entry.submit()
    return entry.name


def _terminal_key(company_id, number, confirmed):
    # The processor transaction ID is the only terminal data we accept.
    if confirmed is not True:
        raise _invalid("terminal_confirmed", "Confirm the approved amount on the terminal.")
    if (not isinstance(number, str)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{2,63}", number)
            or re.search(r"\d{12}", re.sub(r"[._/-]", "", number))):
        raise _invalid("reference_number", "Enter a unique terminal transaction ID without card details.")
    return hashlib.sha256(f"{company_id}:{number.upper()}".encode()).hexdigest()


def daily_receipts(company_id, day):
    """Gross receipts by tender on the ERPNext posting day, excluding cancelled entries."""
    from smartstock.datev import _date
    from smartstock.invoice import _finance

    access = _finance(public_uuid(company_id, "company_id"))
    posting_day = _date(day, "day")
    if posting_day > frappe.utils.getdate():
        raise _invalid("day", "Choose today or an earlier date.")
    rows = frappe.db.sql(
        """
        SELECT p.payment_method, p.currency, COUNT(*), SUM(p.amount),
               SUM(CASE WHEN e.received_amount = p.amount AND e.paid_to_account_currency = p.currency
                         AND e.payment_type = 'Receive' AND e.party_type = 'Customer'
                        THEN 0 ELSE 1 END)
          FROM `tabSmartStock Customer Payment` p
          JOIN `tabPayment Entry` e ON e.name = p.payment_entry
         WHERE p.company = %(company)s AND e.company = %(erp)s
           AND e.posting_date = %(day)s AND e.docstatus = 1
           AND p.payment_method IN ('cash', 'card_terminal')
         GROUP BY p.payment_method, p.currency
         ORDER BY p.currency, p.payment_method
        """,
        {"company": access.company_id, "erp": access.erpnext_company, "day": posting_day},
    )
    return {
        "day": str(posting_day),
        "totals": [
            {"method": method, "currency": currency, "count": int(count),
             "amount": str(money(amount)), "exceptions": int(mismatches)}
            for method, currency, count, amount, mismatches in rows
        ],
    }


def record_customer_payment(payload):
    from smartstock.invoice import _finance

    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    return _record_customer_payment(access, payload, allow_replay=True)


def _record_customer_payment(access, payload, *, allow_replay):
    """Shared posting after Finance or register authorization. POS replays its whole event."""
    unknown = set(payload) - {
        "company_id",
        "order_id",
        "operation_reference",
        "payment_method",
        "amount",
        "reference_number",
        "reference_date",
        "terminal_confirmed",
    }
    if unknown:
        raise _invalid(min(unknown), "Not accepted.")
    ref = public_uuid(payload.get("operation_reference"), "operation_reference")
    method = payload.get("payment_method")
    if not isinstance(method, str) or method not in METHODS:
        raise _invalid("payment_method", "Choose a payment method.")
    raw = str(payload.get("amount"))
    if not re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,2})?", raw) or money(raw) <= 0:
        raise _invalid("amount", "Enter a positive amount with up to two decimals.")
    amount = money(raw)
    number = payload.get("reference_number")
    day = payload.get("reference_date")
    terminal_key = None
    if method == TERMINAL:
        number = number.strip() if isinstance(number, str) else None
        terminal_key = _terminal_key(access.company_id, number, payload.get("terminal_confirmed"))
    elif "terminal_confirmed" in payload:
        raise _invalid("terminal_confirmed", "Select the standalone terminal first.")
    if method != "cash" and (
        not isinstance(number, str) or not 1 <= len(number.strip()) <= 100
    ):
        raise _invalid("reference_number", "Enter a transfer or check number.")
    if method == "check":
        try:
            day = date.fromisoformat(day).isoformat()
        except (TypeError, ValueError):
            raise _invalid("reference_date", "Enter a valid check date.") from None
    else:
        day = None
    number = number.strip() if method != "cash" else ref
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    key = f"{access.company_id}-{ref}"
    digest = hashlib.sha256(
        json.dumps([order.name, str(amount), method, number, day]).encode()
    ).hexdigest()
    prior = frappe.db.get_value(
        RECORD, key, ["request_hash", "payment_entry"], as_dict=True, for_update=True
    )
    company = access.erpnext_company
    parts = shipments.list_for_orders(access.company_id, [order.name])
    view = balance(company, order, parts)
    if prior:
        if not allow_replay or prior.request_hash != digest:
            raise AccessError(
                "idempotency_conflict",
                409,
                "This reference identifies a different payment.",
            )
        return dict(view, payment_entry=prior.payment_entry)
    if terminal_key:
        if frappe.db.get_value(
            RECORD, {"company": access.company_id, "terminal_key": terminal_key}, "name", for_update=True
        ):
            raise AccessError("terminal_duplicate", 409, "This terminal transaction was already recorded.")
        if amount > Decimal(view.get("terminal_due", "0")):
            raise _invalid("amount", "Choose an open invoice with a configured terminal account.")
    if (
        status in ("cancelled", "return_pending", "returned", "return_inspection")
        or not view["payment_status"]
    ):
        raise AccessError("order_state", 409, "Select a priced, active order.")
    if amount > Decimal(view["outstanding_amount"]):
        raise _invalid("amount", "Payment exceeds the remaining balance.")
    with _as_erpnext():
        so = frappe.get_doc("Sales Order", order.sales_order, for_update=True)
        entry = _post(
            access.company_id,
            so,
            _invoices(company, _names(order, parts)),
            method,
            amount,
            number,
            day or frappe.utils.nowdate(),
        )
    current = balance(company, order, parts)
    if (
        Decimal(current["paid_amount"]) != Decimal(view["paid_amount"]) + amount
        or Decimal(current["outstanding_amount"])
        != Decimal(view["outstanding_amount"]) - amount
    ):
        raise AccessError(
            "receivables_configuration",
            409,
            "The allocated amount differs from the receipt.",
        )
    frappe.get_doc(
        {
            "doctype": RECORD,
            "operation_key": key,
            "company": access.company_id,
            "order": order.name,
            "operation_reference": ref,
            "request_hash": digest,
            "payment_entry": entry,
            "payment_method": method,
            "terminal_key": terminal_key,
            "amount": float(amount),
            "currency": so.currency,
        }
    ).insert(ignore_permissions=True)
    _record_audit(
        access.company_id,
        order.name,
        order.external_order_id,
        access.actor,
        "customer_payment_recorded",
        {},
        {
            "payment_entry": entry,
            "amount": str(amount),
            "currency": so.currency,
            "method": method,
        },
    )
    return dict(current, payment_entry=entry)
