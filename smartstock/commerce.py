"""Company-scoped sales, valuation and export preferences."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.members import _record_audit
from smartstock.orders import _invalid, _manager

CURRENCIES = ("ILS", "USD", "EUR")
HEADERS = {
    "invoice": "رقم الفاتورة",
    "date": "التاريخ",
    "customer": "العميل",
    "tax": "الضريبة",
    "net": "الصافي",
    "total": "الإجمالي",
    "currency": "العملة",
    "cost_center": "مركز التكلفة",
    "account": "رقم الحساب",
    "base_currency": "عملة الشركة",
    "rate": "سعر الصرف",
    "base_total": "الإجمالي بعملة الشركة",
    "type": "نوع المستند",
}


def settings(access):
    base = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    saved = frappe.db.get_value(COMPANY, access.company_id, "commerce_settings")
    datev = access.company_id in (frappe.conf.get("smartstock_datev") or {})
    defaults = dict(
        currencies=[base],
        sales_currency=base,
        purchase_currency=base,
        country="DE" if datev else "",
        provider="datev" if datev else "legacy",
        tax_template="",
        delimiter=",",
        columns=[dict(key=key, title=title, enabled=i < 9) for i, (key, title) in enumerate(HEADERS.items())],
    )
    return {**defaults, **(frappe.parse_json(saved) if saved else {}), "base_currency": base}


def template(access, name):
    if (
        not isinstance(name, str)
        or not name
        or not frappe.db.exists(
            "Sales Taxes and Charges Template",
            {
                "name": name,
                "company": access.erpnext_company,
                "disabled": 0,
            },
        )
    ):
        raise _invalid("tax_template", "Choose an active company tax-inclusive sales template.")
    taxes = frappe.get_doc("Sales Taxes and Charges Template", name).taxes
    if not taxes or not all(t.included_in_print_rate for t in taxes):
        raise _invalid("tax_template", "All sales taxes must be included in the price.")
    return name


def get_settings(company_id):
    from smartstock.invoice import _finance

    access = _finance(public_uuid(company_id, "company_id"))
    templates = frappe.get_all(
        "Sales Taxes and Charges Template",
        filters={"company": access.erpnext_company, "disabled": 0},
        pluck="name",
    )
    return {**settings(access), "templates": templates}


def save_settings(payload):
    from smartstock.invoice import _finance

    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    old = settings(access)
    allowed = set(old) - {"base_currency"}
    if set(payload) - allowed - {"company_id"}:
        raise _invalid("settings", "Unknown setting.")
    data = {key: payload.get(key, old[key]) for key in allowed}
    currencies = data["currencies"]
    if (
        not isinstance(currencies, list)
        or not all(c in CURRENCIES for c in currencies)
        or any(
            c not in currencies
            for c in (old["base_currency"], data["sales_currency"], data["purchase_currency"])
        )
    ):
        raise _invalid("currencies", "Enable the company and transaction currencies.")
    if len(currencies) > 1 and not frappe.db.get_single_value(
        "Accounts Settings", "allow_multi_currency_invoices_against_single_party_account"
    ):
        raise _invalid(
            "currencies",
            "Enable multi-currency invoices against a single party account in ERPNext Accounts Settings.",
        )
    provider = data["provider"]
    if provider not in ("generic", "datev", "legacy") or data["delimiter"] not in (",", ";"):
        raise _invalid("provider", "Invalid provider or delimiter.")
    if provider != "legacy" and frappe.conf.get("smartstock_accounting_destination"):
        raise AccessError(
            "accounting_conflict", 409, "Disable automatic accounting delivery before manual export."
        )
    if provider == "datev" and (
        access.company_id not in (frappe.conf.get("smartstock_datev") or {}) or currencies != ["EUR"]
    ):
        raise _invalid("provider", "DATEV requires an approved profile and EUR only.")
    if data["tax_template"] is False:
        data["tax_template"] = ""
    country = data["country"]
    if not isinstance(country, str) or (
        country and (len(country) != 2 or not country.isascii() or not country.isalpha())
    ):
        raise _invalid("country", "Use a two-letter country code.")
    data["country"] = country.upper()
    if data["tax_template"] or data["country"] == "PS":
        template(access, data["tax_template"])
        if provider == "datev" or not country:
            raise _invalid("country", "Choose a country and a non-DATEV provider for local billing.")
    cols = data["columns"]
    if (
        not isinstance(cols, list)
        or len(cols) != len(HEADERS)
        or any(
            not isinstance(c, dict)
            or not isinstance(c.get("key"), str)
            or type(c.get("enabled")) is not bool
            or not isinstance(c.get("title"), str)
            or not 1 <= len(c["title"].strip()) <= 100
            for c in cols
        )
        or {c["key"] for c in cols} != set(HEADERS)
        or not any(c["enabled"] for c in cols)
        or len({c["title"].strip() for c in cols if c["enabled"]}) != sum(c["enabled"] for c in cols)
    ):
        raise _invalid("columns", "Choose columns with distinct non-empty headings.")
    frappe.db.set_value(COMPANY, access.company_id, "commerce_settings", frappe.as_json(data))
    _record_audit(
        access.company_id, access.membership, "commerce", access.actor, "commerce_settings_updated", old, data
    )
    return get_settings(access.company_id)


def amount(value, field="unit_price", minimum=Decimal("0.01")):
    try:
        number = Decimal(str(value))
        if (
            number.is_finite()
            and minimum <= number <= 999999999
            and number == number.quantize(Decimal(".01"))
        ):
            return number
    except InvalidOperation:
        pass
    raise _invalid(field, "Use a valid amount with at most two decimals.")


def money(value):
    return Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


def rate(config, currency, buying=False):
    if currency not in config["currencies"]:
        raise _invalid("currency", "Choose an enabled currency.")
    base = config["base_currency"]
    if base == currency:
        return Decimal(1)
    rows = frappe.get_all(
        "Currency Exchange",
        filters={
            "from_currency": currency,
            "to_currency": base,
            "date": ["<=", frappe.utils.nowdate()],
            "for_buying" if buying else "for_selling": 1,
        },
        pluck="exchange_rate",
        order_by="date desc, creation desc",
        limit_page_length=1,
    )
    if not rows or not rows[0] or rows[0] <= 0:
        raise AccessError(
            "exchange_rate_missing", 409, f"Set a Currency Exchange rate for {currency} → {base}."
        )
    return Decimal(str(rows[0]))


def currency_info(company_id, currency=None, buying=None):
    config = settings(_manager(public_uuid(company_id, "company_id")))
    result = {k: config[k] for k in ("base_currency", "sales_currency", "purchase_currency", "currencies")}
    if currency:
        result["rate"] = str(rate(config, currency, buying in ("1", "true", True)))
    return result


def apply_rate(doc, order):
    if order.locked_rate:
        doc.currency = order.agreed_currency
        doc.conversion_rate = order.locked_rate
        doc.ignore_pricing_rule = 1
        doc.disable_rounded_total = 1
