"""Seed the two disposable ERP-002B sites with synthetic company access data."""

import os
import re
from datetime import date

import frappe
from erpnext.setup.setup_wizard.setup_wizard import setup_complete
from frappe.permissions import add_permission, add_user_permission, get_rights
from frappe.utils.password import check_password, remove_encrypted_password

from smartstock import fixture_data as data
from smartstock.posting import BUNDLE, POSTING_ENTRY_TYPE, POSTING_ROLE, POSTING_USER, ensure_bundle_permissions


def seed() -> dict[str, int]:
    site = re.fullmatch(
        r"fixture-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?-([ab])\.smartstock\.localhost",
        frappe.local.site,
    )
    if not site:
        raise ValueError("SmartStock fixtures require a disposable fixture site.")

    password = os.environ.get("SMARTSTOCK_FIXTURE_PASSWORD")
    if not password:
        raise ValueError(
            "Supply SMARTSTOCK_FIXTURE_PASSWORD through the fixture setup task."
        )

    if site[1] == "a":
        companies = (
            (data.COMPANY_A, "Fixture Company A", "SSA"),
            (data.COMPANY_B, "Fixture Company B", "SSB"),
        )
        warehouses = (
            (data.WAREHOUSE_A1, data.COMPANY_A, "North Receiving"),
            (data.WAREHOUSE_A2, data.COMPANY_A, "South Receiving"),
            (data.WAREHOUSE_B, data.COMPANY_B, "Central Receiving"),
        )
        locations = (
            (data.LOCATION_A1_A01, data.WAREHOUSE_A1, "A-01"),
            (data.LOCATION_A1_B03, data.WAREHOUSE_A1, "B-03"),
            (data.LOCATION_A2_A01, data.WAREHOUSE_A2, "A-01"),
            (data.LOCATION_B_A01, data.WAREHOUSE_B, "A-01"),
        )
        memberships = (
            (data.OWNER, data.COMPANY_A, "Owner", 1, (data.WAREHOUSE_A1,)),
            (data.OWNER, data.COMPANY_B, "Viewer", 1, ()),
            (data.ADMINISTRATOR, data.COMPANY_A, "Administrator", 1, ()),
            (
                data.SINGLE_RECEIVER,
                data.COMPANY_A,
                "Warehouse Employee",
                1,
                (data.WAREHOUSE_A1,),
            ),
            (
                data.BOTH_RECEIVER,
                data.COMPANY_A,
                "Warehouse Employee",
                1,
                (data.WAREHOUSE_A1, data.WAREHOUSE_A2),
            ),
            (data.VIEWER, data.COMPANY_A, "Viewer", 1, ()),
            (data.REVOKED, data.COMPANY_A, "Warehouse Employee", 0, ()),
            (data.INACTIVE_USER, data.COMPANY_A, "Owner", 1, ()),
        )
        products = (
            (data.PRODUCT_A, data.COMPANY_A, data.ITEM_A),
            (data.PRODUCT_B, data.COMPANY_B, data.ITEM_B),
        )
    else:
        companies = ((data.COMPANY_C, "Fixture Company C", "SSC"),)
        warehouses = ((data.WAREHOUSE_C, data.COMPANY_C, "West Receiving"),)
        locations = ()
        memberships = ((data.SITE_B_MEMBER, data.COMPANY_C, "Owner", 1, ()),)
        products = ()

    existing_companies = set(frappe.get_all("Company", pluck="name"))
    if existing_companies - {company for _, company, _ in companies}:
        raise ValueError("The fixture site contains an unexpected ERPNext Company.")

    for company_id, company, abbr in companies:
        _company(company, abbr, initialize=not existing_companies)
        existing_companies.add(company)
        _record("SmartStock Company", company_id, company=company, active=1)

    erp_company = {company_id: company for company_id, company, _ in companies}
    company_abbr = {company_id: abbr for company_id, _, abbr in companies}
    for warehouse_id, company_id, label in warehouses:
        company = erp_company[company_id]
        parent = frappe.db.get_value(
            "Warehouse",
            {"company": company, "is_group": 1, "parent_warehouse": ["is", "not set"]},
        )
        warehouse = _record(
            "Warehouse",
            f"{label} - {company_abbr[company_id]}",
            company=company,
            warehouse_name=label,
            parent_warehouse=parent,
            is_group=1,
            disabled=0,
        )
        _record(
            "SmartStock Warehouse",
            warehouse_id,
            company=company_id,
            warehouse=warehouse,
            active=1,
        )

    warehouse_row = {
        warehouse_id: (company_id, label)
        for warehouse_id, company_id, label in warehouses
    }
    for location_id, warehouse_id, code in locations:
        company_id, label = warehouse_row[warehouse_id]
        parent = frappe.db.get_value("SmartStock Warehouse", warehouse_id, "warehouse")
        leaf = _record(
            "Warehouse",
            f"{label} {code} - {company_abbr[company_id]}",
            company=erp_company[company_id],
            warehouse_name=f"{label} {code}",
            parent_warehouse=parent,
            is_group=0,
            disabled=0,
        )
        _record(
            "SmartStock Location",
            location_id,
            warehouse=warehouse_id,
            location_code=code,
            label=f"{label} {code}",
            erpnext_warehouse=leaf,
            active=1,
        )

    for user in {membership[0] for membership in memberships}:
        _user(user, enabled=user != data.INACTIVE_USER, password=password)

    for user, company, role, active, assigned in memberships:
        membership = _record(
            "SmartStock Company Membership",
            {"company": company, "user": user},
            role=role,
            active=active,
            can_receive=int(bool(assigned)),
            configure_pc=0,
            assemble_pc=0,
            pick_orders=0,
            dispatch_orders=0,
        )
        for warehouse in assigned:
            _record(
                "SmartStock Warehouse Assignment",
                {"membership": membership, "warehouse": warehouse},
            )

    for product_id, company, item in products:
        item_group = frappe.db.get_value("Item Group", {"is_group": 0})
        _record(
            "Item",
            item,
            item_code=item,
            item_name="Fixture memory module",
            item_group=item_group,
            stock_uom="Nos",
            is_stock_item=1,
            disabled=0,
        )
        _record(
            "SmartStock Company Product",
            product_id,
            company=company,
            sku="RAM-001",
            item=item,
            barcode="000918273645" if product_id == data.PRODUCT_A else None,
            unit_code="pcs",
            approved_rate=data.APPROVED_RATE,
            active=1,
        )

    frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
    _posting_identity()
    return {
        "companies": frappe.db.count("SmartStock Company"),
        "warehouses": frappe.db.count("SmartStock Warehouse"),
        "memberships": frappe.db.count("SmartStock Company Membership"),
        "products": frappe.db.count("SmartStock Company Product"),
        "assignments": frappe.db.count("SmartStock Warehouse Assignment"),
        "locations": frappe.db.count("SmartStock Location"),
    }


def _record(doctype: str, identity: str | dict[str, str], **fields) -> str:
    existing = frappe.db.exists(doctype, identity)
    if existing:
        doc = frappe.get_doc(doctype, existing)
        if any(doc.get(field) != value for field, value in fields.items()):
            doc.update(fields).save()
    else:
        doc = frappe.new_doc(doctype)
        if isinstance(identity, dict):
            doc.update(identity)
        doc.update(fields).insert(
            set_name=identity if isinstance(identity, str) else None
        )
    return str(doc.name)


def _company(name: str, abbr: str, *, initialize: bool) -> None:
    if initialize:
        year = date.today().year
        setup_complete(
            frappe._dict(
                company_name=name,
                company_abbr=abbr,
                country="Germany",
                currency="EUR",
                language="en",
                timezone="Europe/Berlin",
                fy_start_date=f"{year}-01-01",
                fy_end_date=f"{year}-12-31",
            )
        )
    elif not frappe.db.exists("Company", name):
        _record(
            "Company",
            name,
            company_name=name,
            abbr=abbr,
            default_currency="EUR",
            country="Germany",
            enable_perpetual_inventory=1,
            create_chart_of_accounts_based_on="Standard Template",
        )


def _user(
    email: str, *, enabled: bool, password: str | None = None, role: str | None = None
) -> None:
    if frappe.db.exists("User", email):
        doc = frappe.get_doc("User", email)
    else:
        doc = frappe.new_doc("User")
        doc.set("email", email)
        doc.set("first_name", email.split("@", 1)[0].replace("-", " ").title())

    doc.update(
        {
            "enabled": int(enabled),
            "send_welcome_email": 0,
            "user_type": "Website User",
            "role_profile_name": None,
            "role_profiles": [],
            "api_key": None,
            "api_secret": None,
        }
    )
    doc.set("roles", [{"role": role}] if role else [])
    if password:
        try:
            check_password(email, password, delete_tracker_cache=False)
        except frappe.AuthenticationError:
            doc.set("new_password", password)
    doc.save()


def _posting_identity() -> None:
    _record("Role", POSTING_ROLE, role_name=POSTING_ROLE, desk_access=0, disabled=0)
    stock_rule = {
        "parent": "Stock Entry",
        "role": POSTING_ROLE,
        "permlevel": 0,
        "if_owner": 0,
    }
    rule = frappe.db.exists("Custom DocPerm", stock_rule)
    allowed_grants = {"Stock Entry", BUNDLE}
    custom_grants = frappe.get_all("Custom DocPerm", {"role": POSTING_ROLE}, pluck="parent")
    if len(custom_grants) != len(set(custom_grants)) or set(custom_grants) - allowed_grants or frappe.db.exists("DocPerm", {"role": POSTING_ROLE}):
        raise ValueError(
            "The fixture posting role has an unexpected document permission."
        )
    if not rule:
        rule = add_permission("Stock Entry", POSTING_ROLE)
    rights = {
        right: int(right in ("read", "create", "write", "submit"))
        for right in get_rights("Stock Entry")
    }
    _record("Custom DocPerm", rule, **rights)
    ensure_bundle_permissions()

    _user(POSTING_USER, enabled=False, role=POSTING_ROLE)
    remove_encrypted_password("User", POSTING_USER)
    remove_encrypted_password("User", POSTING_USER, "api_secret")
    add_user_permission(
        "Stock Entry Type",
        POSTING_ENTRY_TYPE,
        POSTING_USER,
        applicable_for="Stock Entry",
    )


def ensure_device_bom() -> str:
    """For the HTTPS check of simultaneous builds: a BOM that needs every free piece of the fixture component. Returns "bom|free"."""
    from smartstock.orders import _shelves

    component = frappe.db.get_value("SmartStock Company Product", data.PRODUCT_A, "item")
    shelves = _shelves(data.COMPANY_A)
    bins = frappe.get_all("Bin", {"item_code": component, "warehouse": ["in", list(shelves) or [""]]}, ["actual_qty", "reserved_stock"])
    free = int(sum(b.actual_qty - (b.reserved_stock or 0) for b in bins))
    company = frappe.db.get_value("Warehouse", next(iter(shelves)), "company")
    if not frappe.db.exists("Item", "SS-HTTPS-DEVICE"):
        frappe.get_doc({"doctype": "Item", "item_code": "SS-HTTPS-DEVICE", "item_name": "HTTPS check device", "item_group": "All Item Groups", "stock_uom": "Nos", "is_stock_item": 1}).insert(ignore_permissions=True)
    bom = frappe.get_doc({"doctype": "BOM", "item": "SS-HTTPS-DEVICE", "quantity": 1, "company": company, "items": [{"item_code": component, "qty": free, "rate": 10}]})
    bom.flags.ignore_permissions = True
    bom.insert()
    bom.submit()
    frappe.db.commit()
    return f"{bom.name}|{free}"


def _require_browser_fixture():
    if not re.fullmatch(r"fixture-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?-a\.smartstock\.localhost", frappe.local.site):
        raise ValueError("Browser setup requires a disposable Company A fixture site.")


def configure_browser_fulfillment_rehearsal(mode: str) -> None:
    """Temporarily opt the disposable Company A site into the read-only HTTPS probe."""
    import json
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    from smartstock.picking import FULFILLMENT_REHEARSAL_PROFILE

    _require_browser_fixture()
    key = FULFILLMENT_REHEARSAL_PROFILE
    expected = {data.COMPANY_A: True}
    path = Path(frappe.get_site_path("site_config.json"))
    config = json.loads(path.read_text(encoding="utf-8"))
    if mode == "enable":
        if key in config:
            raise ValueError("Start the fulfillment HTTPS probe with no active profile.")
        config[key] = expected
    elif mode == "disable":
        if key not in config:
            return
        current = config[key]
        if not isinstance(current, dict) or set(current) != {data.COMPANY_A} or current[data.COMPANY_A] is not True:
            raise ValueError("Refuse to remove an unexpected fulfillment rehearsal profile.")
        del config[key]
    else:
        raise ValueError("Choose enable or disable for the fulfillment HTTPS probe.")

    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle, indent=2)
            handle.write("\n")
            handle.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def configure_browser_receivables_rehearsal(mode: str) -> None:
    """Temporarily opt in only the disposable fixture and seed one non-stock native invoice."""
    import json
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from uuid import uuid4

    from smartstock.access import COMPANY
    from smartstock.operations_report import RECEIVABLES_REHEARSAL_PROFILE
    from smartstock.orders import _as_erpnext
    from smartstock.quotes import CUSTOMER, create_customer
    from smartstock.test_invitations import acting_as

    _require_browser_fixture()
    if mode not in ("enable", "disable"):
        raise ValueError("Choose enable or disable for the synthetic fixture.")
    path = Path(frappe.get_site_path("site_config.json"))
    config = json.loads(path.read_text(encoding="utf-8"))
    result = None
    if mode == "enable":
        if RECEIVABLES_REHEARSAL_PROFILE in config:
            raise ValueError("Start the receivables browser rehearsal from its default-off configuration.")
        company = frappe.db.get_value(COMPANY, data.COMPANY_A, "company")
        currency = frappe.db.get_value("Company", company, "default_currency")
        cutoff = frappe.utils.nowdate()
        earlier = str(frappe.utils.add_days(cutoff, -1))
        with acting_as(data.ADMINISTRATOR):
            customer_id = create_customer({
                "company_id": data.COMPANY_A, "display_name": f"Synthetic HTTPS receivables {uuid4().hex[:10]}",
                "shipping_address": "Disposable fixture address", "destination_country": "DE",
            })["customer_id"]
        customer = frappe.db.get_value(CUSTOMER, customer_id, "erp_customer")
        with _as_erpnext():
            invoice = frappe.get_doc({
                "doctype": "Sales Invoice", "company": company, "customer": customer, "currency": currency,
                "posting_date": earlier, "due_date": cutoff, "set_posting_time": 1, "update_stock": 0,
                "remarks": "Synthetic HTTPS receivables rehearsal invoice",
                "items": [{"item_code": data.ITEM_A, "qty": 1, "rate": 80}],
            })
            invoice.flags.ignore_permissions = True
            invoice.insert()
            invoice.submit()
        if invoice.docstatus != 1 or invoice.update_stock or invoice.grand_total != 80:
            raise ValueError("The HTTPS fixture must be one posted non-stock invoice for 80.")
        posted, due = frappe.db.get_value("Sales Invoice", invoice.name, ["posting_date", "due_date"])
        if (str(posted), str(due)) != (earlier, cutoff):
            raise ValueError("The synthetic invoice must have different posted and due dates.")
        frappe.db.commit()
        config[RECEIVABLES_REHEARSAL_PROFILE] = {data.COMPANY_A: True}
        result = {"customer_id": customer_id, "cutoff": cutoff, "earlier": earlier, "posted_on": str(posted), "due_on": str(due),
                  "invoice": invoice.name, "currency": currency}
    else:
        config.pop(RECEIVABLES_REHEARSAL_PROFILE, None)

    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle, indent=2)
            handle.write("\n")
            handle.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    if result:
        print("SMARTSTOCK_RECEIVABLES_HTTPS " + json.dumps(result), flush=True)


def post_browser_receivables_fixture_payments(invoice_id: str, customer_id: str) -> None:
    """Seed one allocated receipt and one independent advance on the disposable fixture."""
    import json
    from decimal import Decimal

    from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

    from smartstock.access import COMPANY, public_uuid
    from smartstock.operations_report import _receivables_rehearsal_enabled
    from smartstock.orders import _as_erpnext
    from smartstock.quotes import CUSTOMER

    _require_browser_fixture()
    if not _receivables_rehearsal_enabled(data.COMPANY_A, frappe.local.site):
        raise ValueError("Enable the disposable receivables fixture before seeding a payment.")
    company = frappe.db.get_value(COMPANY, data.COMPANY_A, "company")
    customer = frappe.db.get_value(CUSTOMER, {"name": public_uuid(customer_id, "customer_id"), "company": data.COMPANY_A}, "erp_customer")
    if not customer or not isinstance(invoice_id, str) or not invoice_id:
        raise ValueError("Expected one customer and invoice from the disposable fixture.")
    with _as_erpnext():
        invoice = frappe.get_doc("Sales Invoice", invoice_id)
        if (invoice.company != company or invoice.customer != customer or invoice.docstatus != 1
                or invoice.update_stock or invoice.is_return
                or invoice.remarks != "Synthetic HTTPS receivables rehearsal invoice"
                or Decimal(str(invoice.outstanding_amount)) != Decimal(80)):
            raise ValueError("Refusing to post outside the exact unpaid synthetic invoice.")
        cash = frappe.db.get_value("Company", company, "default_cash_account")
        today = frappe.utils.nowdate()
        entry = get_payment_entry("Sales Invoice", invoice.name, bank_account=cash, party_amount=35, reference_date=today)
        entry.update({"posting_date": today, "reference_date": today, "reference_no": "SYNTH-HTTPS-RECEIVABLES-35"})
        if (entry.payment_type != "Receive" or entry.party != customer or len(entry.references) != 1
                or entry.references[0].reference_name != invoice.name
                or Decimal(str(entry.references[0].allocated_amount)) != Decimal(35)):
            raise ValueError("The synthetic receipt must apply 35 to the exact fixture invoice.")
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
        advance = get_payment_entry("Sales Invoice", invoice.name, bank_account=cash, party_amount=25, reference_date=today)
        advance.set("references", [])
        advance.update({"posting_date": today, "reference_date": today, "reference_no": "SYNTH-HTTPS-RECEIVABLES-ADVANCE-25",
                        "paid_amount": 25, "received_amount": 25})
        if advance.payment_type != "Receive" or advance.party != customer or advance.references:
            raise ValueError("The 25 advance must be unallocated and belong to the exact synthetic customer.")
        advance.flags.ignore_permissions = True
        advance.insert()
        advance.submit()
        if advance.docstatus != 1 or advance.references or Decimal(str(advance.unallocated_amount)) != Decimal(25):
            raise ValueError("The posted synthetic advance must retain all 25 without any allocations.")
        if Decimal(str(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount"))) != Decimal(45):
            raise ValueError("The fixture invoice must retain 45 outstanding after the independent advance.")
    frappe.db.commit()
    print("SMARTSTOCK_RECEIVABLES_ADVANCE " + json.dumps({"advance": advance.name}), flush=True)



def post_browser_receivables_fixture_credit(invoice_id: str, customer_id: str, advance_id: str) -> None:
    """Seed a stand-alone credit only after the exact isolated invoice and advance have been verified."""
    import json
    from decimal import Decimal

    from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

    from smartstock.access import COMPANY, public_uuid
    from smartstock.operations_report import _receivables_rehearsal_enabled
    from smartstock.orders import _as_erpnext
    from smartstock.quotes import CUSTOMER

    _require_browser_fixture()
    if not _receivables_rehearsal_enabled(data.COMPANY_A, frappe.local.site):
        raise ValueError("Enable the disposable receivables fixture before seeding a credit.")
    company = frappe.db.get_value(COMPANY, data.COMPANY_A, "company")
    customer = frappe.db.get_value(CUSTOMER, {"name": public_uuid(customer_id, "customer_id"), "company": data.COMPANY_A}, "erp_customer")
    if not customer or not all(isinstance(key, str) and key for key in (invoice_id, advance_id)):
        raise ValueError("Expected one customer, invoice, and advance from the disposable fixture.")
    with _as_erpnext():
        invoice = frappe.get_doc("Sales Invoice", invoice_id)
        advance = frappe.get_doc("Payment Entry", advance_id)
        if (invoice.company != company or invoice.customer != customer or invoice.docstatus != 1
                or invoice.update_stock or invoice.is_return or invoice.remarks != "Synthetic HTTPS receivables rehearsal invoice"
                or Decimal(str(invoice.grand_total)) != Decimal(80)
                or Decimal(str(invoice.outstanding_amount)) != Decimal(45)):
            raise ValueError("Refusing to credit outside the exact partially paid synthetic invoice.")
        if (advance.company != company or advance.party != customer or advance.party_type != "Customer"
                or advance.payment_type != "Receive" or advance.docstatus != 1 or advance.references
                or advance.reference_no != "SYNTH-HTTPS-RECEIVABLES-ADVANCE-25"
                or Decimal(str(advance.unallocated_amount)) != Decimal(25)):
            raise ValueError("The exact synthetic advance must still be independent and unallocated.")
        if frappe.db.exists("Sales Invoice", {"company": company, "return_against": invoice.name, "docstatus": ["!=", 2]}):
            raise ValueError("Do not create a second credit for this synthetic invoice.")

        credit = make_sales_return(invoice.name)
        credit.update({"posting_date": frappe.utils.nowdate(), "set_posting_time": 1, "update_stock": 0,
                       "update_outstanding_for_self": 1, "ignore_pricing_rule": 1})
        if len(credit.items) != 1 or credit.return_against != invoice.name:
            raise ValueError("Expected one non-stock credit line linked to the fixture invoice.")
        credit.items[0].rate = credit.items[0].price_list_rate = 20
        credit.flags.ignore_permissions = True
        credit.insert()
        credit.submit()
        if (credit.docstatus != 1 or credit.update_stock or Decimal(str(credit.grand_total)) != Decimal(-20)
                or Decimal(str(frappe.db.get_value("Sales Invoice", credit.name, "outstanding_amount"))) != Decimal(-20)
                or Decimal(str(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount"))) != Decimal(45)
                or Decimal(str(frappe.db.get_value("Payment Entry", advance.name, "unallocated_amount"))) != Decimal(25)):
            raise ValueError("The separate 20 credit must not alter the 45 invoice balance or the 25 advance.")
    frappe.db.commit()
    print("SMARTSTOCK_RECEIVABLES_CREDIT " + json.dumps({"credit": credit.name}), flush=True)



def post_browser_receivables_fixture_review_entry(invoice_id: str, customer_id: str) -> None:
    """Seed one legitimate but unsupported Journal Entry for the isolated Finance browser's fail-closed check."""
    from decimal import Decimal

    from erpnext.accounts.report.accounts_receivable.accounts_receivable import execute

    from smartstock.access import COMPANY, public_uuid
    from smartstock.operations_report import _receivables_rehearsal_enabled
    from smartstock.orders import _as_erpnext
    from smartstock.quotes import CUSTOMER

    _require_browser_fixture()
    if not _receivables_rehearsal_enabled(data.COMPANY_A, frappe.local.site):
        raise ValueError("Enable the exact disposable company before seeding a review-only receivable.")
    company = frappe.db.get_value(COMPANY, data.COMPANY_A, "company")
    customer = frappe.db.get_value(CUSTOMER, {"name": public_uuid(customer_id, "customer_id"), "company": data.COMPANY_A}, "erp_customer")
    if not customer or not isinstance(invoice_id, str) or not invoice_id:
        raise ValueError("Expected the fixture customer and its exact invoice.")
    today = frappe.utils.nowdate()
    with _as_erpnext():
        invoice = frappe.get_doc("Sales Invoice", invoice_id)
        if (invoice.company != company or invoice.customer != customer or invoice.docstatus != 1 or invoice.update_stock
                or invoice.is_return or invoice.remarks != "Synthetic HTTPS receivables rehearsal invoice"
                or Decimal(str(invoice.grand_total)) != Decimal(80) or Decimal(str(invoice.outstanding_amount)) != Decimal(45)
                or len(invoice.items) != 1):
            raise ValueError("Refusing to create a review-only receivable outside the exact synthetic invoice.")
        remark = f"Synthetic receivables review only for {invoice.name}"
        if frappe.db.exists("Journal Entry", {"company": company, "user_remark": remark, "docstatus": ["!=", 2]}):
            raise ValueError("A review-only entry already exists for the fixture invoice.")
        account = invoice.items[0].income_account
        cost_center = invoice.items[0].cost_center
        if not all((invoice.debit_to, account, cost_center)) or invoice.debit_to == account:
            raise ValueError("The synthetic invoice needs separate receivable and income accounts.")
        entry = frappe.get_doc({
            "doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": company, "posting_date": today,
            "user_remark": remark, "accounts": [
                {"account": invoice.debit_to, "party_type": "Customer", "party": customer, "debit_in_account_currency": 5},
                {"account": account, "cost_center": cost_center, "credit_in_account_currency": 5},
            ],
        })
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
        self_contained = {"company": company, "party_type": "Customer", "party": [customer],
                          "report_date": today, "ageing_based_on": "Due Date", "age_as_on": "Report Date",
                          "show_future_payments": 0, "in_party_currency": 1}
        _, rows, *_ = execute(self_contained)
        journal = [(row.get("party"), row.get("account_currency"), Decimal(str(row.get("outstanding"))))
                   for row in rows if row and row.get("voucher_type") == "Journal Entry" and row.get("voucher_no") == entry.name]
        if (entry.docstatus != 1 or journal != [(customer, invoice.currency, Decimal(5))]
                or Decimal(str(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount"))) != Decimal(45)):
            raise ValueError("Native ERPNext must see exactly the independent review entry without altering the original invoice.")
    frappe.db.commit()


def enable_browser_blind_count():
    """Enable the workspace and read-only reservation context on the isolated browser fixture."""
    import json
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    from smartstock.blind_count_disposition import DISPOSITION_PROFILE
    from smartstock.blind_count_profiles import REHEARSAL_PROFILE, WORKSPACE_PROFILE
    from smartstock.blind_count_review import RESERVATION_CONTEXT_PROFILE

    _require_browser_fixture()
    path = Path(frappe.get_site_path("site_config.json"))
    config = json.loads(path.read_text(encoding="utf-8"))
    for key in (REHEARSAL_PROFILE, WORKSPACE_PROFILE, RESERVATION_CONTEXT_PROFILE, DISPOSITION_PROFILE):
        config[key] = {data.COMPANY_A: True}
    # Keep credentials out of CI output. Swap atomically while the web stack runs.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle, indent=2)
            handle.write("\n")
            handle.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def set_browser_blind_count_labels(language: str):
    """Swap only the two synthetic warehouse display names, not their identities."""
    _require_browser_fixture()
    if language not in {"en", "ar"}:
        raise ValueError("Choose the synthetic English or Arabic labels.")
    labels = (
        (data.WAREHOUSE_A1, "North Receiving", "المستودع الشمالي"),
        (data.WAREHOUSE_A2, "South Receiving", "المستودع الجنوبي"),
    )
    for warehouse, english, arabic in labels:
        name = frappe.db.get_value("SmartStock Warehouse", {"name": warehouse, "company": data.COMPANY_A}, "warehouse")
        if not name or frappe.db.get_value("Warehouse", name, "warehouse_name") not in {english, arabic}:
            raise ValueError("Expected the synthetic browser warehouse.")
        frappe.db.set_value("Warehouse", name, "warehouse_name", arabic if language == "ar" else english)
    frappe.db.commit()


def record_browser_zero_count_rehearsal(baseline_id: str):
    """Prepare one verified zero decision from the exact disposable handoff case."""
    from uuid import uuid4

    from smartstock.access import AccessError, public_uuid
    from smartstock.blind_count_attempts import ATTEMPT
    from smartstock.blind_count_baseline import BASELINE, recapture_quantity_baseline
    from smartstock.blind_count_discrepancies import require_no_open_discrepancy
    from smartstock.blind_count_disposition import record_zero_adjustment
    from smartstock.blind_count_workspace import resume_count, save_first_count, save_recount
    from smartstock.orders import _as_erpnext
    from smartstock.test_invitations import acting_as

    _require_browser_fixture()
    baseline_id = public_uuid(baseline_id, "baseline_id")
    scope = {"company": data.COMPANY_A, "location": data.LOCATION_A1_B03, "product": data.PRODUCT_A}
    baseline = frappe.db.get_value(BASELINE, {"name": baseline_id, **scope},
                                   ["opened_by", "recaptured_from"], as_dict=True, for_update=True)
    expected_actors = {"first": data.BOTH_RECEIVER, "recount": data.SINGLE_RECEIVER}
    if not baseline or baseline.recaptured_from or baseline.opened_by != expected_actors["first"]:
        raise ValueError("Expected the original synthetic handoff discrepancy.")
    pair = frappe.get_all(ATTEMPT, {"company": data.COMPANY_A, "baseline": baseline_id},
                          ["phase", "counted_by", "observed_quantity"], limit_page_length=4)
    if len(pair) != 2 or {row.phase: (row.counted_by, row.observed_quantity) for row in pair} != {
        "first": (expected_actors["first"], 0), "recount": (expected_actors["recount"], 2),
    }:
        raise ValueError("Expected the exact unverified handoff observations.")

    location = frappe.db.get_value("SmartStock Location", {"name": scope["location"], "active": 1},
                                   ["warehouse", "erpnext_warehouse"], as_dict=True)
    if not location or not frappe.db.exists("SmartStock Warehouse", {
        "name": location.warehouse, "company": scope["company"], "active": 1,
    }):
        raise ValueError("The synthetic handoff shelf is unavailable.")
    warehouse = location.erpnext_warehouse
    item = frappe.db.get_value("SmartStock Company Product", {"name": scope["product"], "company": scope["company"]}, "item")
    company = frappe.db.get_value("SmartStock Company", scope["company"], "company")
    if not (warehouse and item and company) or frappe.db.get_value("Warehouse", warehouse, "company") != company:
        raise ValueError("The synthetic handoff shelf is unavailable.")
    # This separate setup receipt invalidates the old snapshot. The decision
    # itself must leave stock, reservations and financial records untouched.
    receipt = frappe.get_doc({
        "doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": company, "to_warehouse": warehouse,
        "items": [{"item_code": item, "qty": 1, "t_warehouse": warehouse, "basic_rate": 10,
                   "set_basic_rate_manually": 1}],
    })
    with _as_erpnext():
        receipt.flags.ignore_permissions = True
        receipt.insert()
        receipt.submit()
    observed = frappe.db.get_value("Bin", {"warehouse": warehouse, "item_code": item}, "actual_qty")
    if observed is None or observed != int(observed) or observed < 1:
        raise ValueError("Expected a positive whole-piece synthetic balance.")

    with acting_as(data.OWNER):
        replacement = recapture_quantity_baseline({
            "company_id": data.COMPANY_A, "baseline_id": baseline_id,
            "investigation_reference": "BROWSER-ZERO-REHEARSAL", "operation_reference": str(uuid4()),
        })["baseline_id"]
    fresh = {"company_id": data.COMPANY_A, "baseline_id": replacement}
    with acting_as(expected_actors["first"]):
        resume_count(fresh)
        first = save_first_count({**fresh, "operation_reference": str(uuid4()), "quantity": int(observed)})
    with acting_as(expected_actors["recount"]):
        recount = save_recount({**fresh, "operation_reference": str(uuid4()), "quantity": int(observed)})
    doc_types = ("Stock Entry", "Stock Ledger Entry", "Stock Reservation Entry", "GL Entry")
    before = [frappe.db.count(doctype) for doctype in doc_types]
    with acting_as(data.OWNER):
        record_zero_adjustment({**fresh, "first_attempt_id": first["attempt_id"],
                                "recount_attempt_id": recount["attempt_id"], "operation_reference": str(uuid4())})
    if before != [frappe.db.count(doctype) for doctype in doc_types]:
        raise ValueError("The zero-adjustment rehearsal unexpectedly changed stock or accounting.")
    try:
        require_no_open_discrepancy(scope["company"], scope["location"], scope["product"])
    except AccessError as error:
        if error.code != "count_discrepancy_pending":
            raise
    else:
        raise ValueError("The rehearsal unexpectedly released its discrepancy hold.")
    frappe.db.commit()


def age_browser_blind_count_lease(baseline_id: str, stage: str):
    """Age the one synthetic lease so the browser can check real idle boundaries."""
    from datetime import timedelta

    from smartstock.access import public_uuid
    from smartstock.blind_count_baseline import BASELINE
    from smartstock.blind_count_discrepancies import ATTEMPT
    from smartstock.blind_count_lease import LEASE, _utc_now

    _require_browser_fixture()
    ages = {"warn": 11, "expire": 16}
    if stage not in ages:
        raise ValueError("Use a supported synthetic lease stage.")
    baseline_id = public_uuid(baseline_id, "baseline_id")
    if not frappe.db.exists(BASELINE, {
        "name": baseline_id, "company": data.COMPANY_A, "location": data.LOCATION_A1_A01, "product": data.PRODUCT_A,
    }) or frappe.db.exists(ATTEMPT, {"baseline": baseline_id, "phase": "first"}):
        raise ValueError("Expected the unsubmitted blind browser fixture count.")
    lease = frappe.db.get_value(LEASE, {
        "baseline": baseline_id, "scope_key": f"{data.COMPANY_A}:{data.LOCATION_A1_A01}:{data.PRODUCT_A}",
    }, "name", for_update=True)
    if not lease:
        raise ValueError("Expected the blind browser fixture lease.")
    frappe.db.set_value(LEASE, lease, "last_activity", _utc_now() - timedelta(minutes=ages[stage]))
    frappe.db.commit()


def seed_browser_recount_stock(scope: str = "primary"):
    """Ensure both synthetic observations differ from the private opening balance."""
    from decimal import Decimal

    _require_browser_fixture()
    locations = {"primary": data.LOCATION_A1_A01, "handoff": data.LOCATION_A1_B03}
    if scope not in locations:
        raise ValueError("Choose one of the disposable browser stock scopes.")
    warehouse = frappe.db.get_value("SmartStock Location", locations[scope], "erpnext_warehouse")
    item = frappe.db.get_value("SmartStock Company Product", {"name": data.PRODUCT_A, "company": data.COMPANY_A}, "item")
    company = frappe.db.get_value("SmartStock Company", data.COMPANY_A, "company")
    if not (item and warehouse and company) or frappe.db.get_value("Warehouse", warehouse, "company") != company:
        raise ValueError("Expected the disposable blind-count stock scope.")
    current = Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0))
    if current != current.to_integral_value():
        raise ValueError("Expected whole-piece synthetic stock.")
    if current >= 5:
        return
    entry = frappe.get_doc({
        "doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": company, "to_warehouse": warehouse,
        "items": [{"item_code": item, "qty": int(5 - current), "t_warehouse": warehouse,
                   "basic_rate": 10, "set_basic_rate_manually": 1}],
    })
    entry.flags.ignore_permissions = True
    entry.insert()
    entry.submit()
    frappe.db.commit()


def verify_browser_blind_count_evidence(baseline_id: str, attempt_id: str, recount_id: str, scope: str = "primary"):
    """Verify exactly two synthetic observations, still requiring investigation."""
    from smartstock.access import public_uuid
    from smartstock.blind_count_baseline import BASELINE
    from smartstock.blind_count_discrepancies import ATTEMPT

    _require_browser_fixture()
    baseline_id = public_uuid(baseline_id, "baseline_id")
    locations = {"primary": data.LOCATION_A1_A01, "handoff": data.LOCATION_A1_B03}
    if scope not in locations or not frappe.db.exists(BASELINE, {
        "name": baseline_id, "company": data.COMPANY_A, "location": locations[scope], "product": data.PRODUCT_A,
    }):
        raise ValueError("Expected a disposable browser baseline in the exact test scope.")
    attempt_id = public_uuid(attempt_id, "attempt_id")
    recount_id = public_uuid(recount_id, "recount_id")
    saved = frappe.get_all(
        ATTEMPT, filters={"company": data.COMPANY_A, "baseline": baseline_id},
        fields=["name", "phase", "observed_quantity", "review_state", "counted_by"], limit=3,
    )
    evidence = {r.phase: (r.name, r.observed_quantity, r.review_state) for r in saved}
    if len(saved) != 2 or evidence != {
        "first": (attempt_id, 0, "recount_required"), "recount": (recount_id, 2, "investigation_required"),
    }:
        raise ValueError("Expected one first count and one recount, with the discrepancy still open.")
    if scope == "handoff" and {row.phase: row.counted_by for row in saved} != {
        "first": data.BOTH_RECEIVER, "recount": data.SINGLE_RECEIVER,
    }:
        raise ValueError("Expected the two distinct browser fixture counters.")


def reset_browser_memberships():
    """Restore whichever scoped membership was deactivated by the preceding HTTPS race."""
    _require_browser_fixture()
    for user, role in ((data.OWNER, "Owner"), (data.ADMINISTRATOR, "Administrator")):
        key = {"company": data.COMPANY_A, "user": user}
        membership = frappe.db.get_value("SmartStock Company Membership", key, "name")
        if not membership:
            raise ValueError("Expected browser fixture membership is missing.")
        frappe.db.set_value("SmartStock Company Membership", membership, {"role": role, "active": 1})
    frappe.db.commit()


def set_browser_profitability_viewer(mode: str) -> None:
    """Test a real Viewer without leaking the owner-transfer test role into it."""
    _require_browser_fixture()
    transition = {"enter": ("Administrator", "Viewer"), "restore": ("Viewer", "Administrator")}
    if mode not in transition:
        raise ValueError("Use a supported profitability fixture role transition.")
    if frappe.db.get_value("SmartStock Company", data.COMPANY_A, "company") != "Fixture Company A":
        raise ValueError("The exact synthetic company is required.")
    table = "SmartStock Company Membership"
    member = frappe.db.get_value(
        table, {"company": data.COMPANY_A, "user": data.VIEWER, "active": 1},
        ["name", "role"], as_dict=True,
    )
    before, after = transition[mode]
    if not member or member.role != before:
        raise ValueError("The profitability fixture user must have the expected active role.")
    frappe.db.set_value(table, member.name, "role", after)
    frappe.db.commit()


def set_browser_diagnosis_membership(action: str):
    """Temporarily grant the synthetic administrator access for Company B browser tests."""
    _require_browser_fixture()
    if action not in ("grant", "revoke"):
        raise ValueError("Use grant or revoke for the browser fixture membership.")
    table = "SmartStock Company Membership"
    scope = {"company": data.COMPANY_B, "user": data.ADMINISTRATOR}
    existing = frappe.db.get_value(table, scope, ["name", "role", "can_receive"], as_dict=True)
    if action == "grant":
        if existing:
            raise ValueError("Unexpected diagnosis-only membership already exists.")
        frappe.get_doc({"doctype": table, **scope, "role": "Administrator", "active": 1, "can_receive": 0}).insert(ignore_permissions=True)
    elif existing:
        if existing.role != "Administrator" or existing.can_receive:
            raise ValueError("Refusing to remove a membership that does not match the diagnosis fixture.")
        frappe.delete_doc(table, existing.name, ignore_permissions=True)
    frappe.db.commit()


def seed_browser_assembly(profile="untracked") -> str:
    """Seed a separate one-device BOM and component balance for each browser profile."""
    _require_browser_fixture()
    if profile not in ("untracked", "tracked", "component_check", "planning"):
        raise ValueError("Use a supported disposable browser fixture profile.")
    gated = profile == "tracked"
    tracked = profile in ("tracked", "component_check")
    company_id = data.COMPANY_B if gated else data.COMPANY_A
    location_id = data.LOCATION_B_A01 if gated else data.LOCATION_A1_A01
    code_family = {"untracked": "BUILD", "tracked": "TRACKED", "component_check": "CHECK", "planning": "PLAN"}[profile]
    prefix = {"untracked": "SS-BROWSER", "tracked": "SS-BROWSER-TRACKED", "component_check": "SS-BROWSER-CHECK",
              "planning": "SS-BROWSER-PLAN"}[profile]
    part_item, device_item = f"{prefix}-PART", f"{prefix}-DEVICE"
    first_product = {"untracked": 1, "tracked": 3, "component_check": 6, "planning": 8}[profile]
    if gated and frappe.conf.get("smartstock_require_assembly_inspection", {}).get(company_id) is not True:
        raise ValueError("The tracked browser fixture requires Company B's inspection policy.")
    if tracked:
        frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
    group = frappe.db.get_value("Item Group", {"is_group": 0})
    for number, (item, sku, name, rates) in enumerate((
        (part_item, f"SMOKE-{code_family}-PART", "Synthetic assembly part", {"approved_rate": 10}),
        (device_item, f"SMOKE-{code_family}-DEVICE", "Synthetic assembled device", {"sales_rate": 40}),
    ), start=first_product):
        _record("Item", item, item_code=item, item_name=name, item_group=group, stock_uom="Nos", is_stock_item=1,
                disabled=0, has_serial_no=int(tracked and item == device_item))
        _record("SmartStock Company Product", f"a0000000-0000-4000-8f00-{number:012d}", company=company_id,
                sku=sku, item=item, unit_code="pcs", active=1, **rates)

    shelf = frappe.db.get_value("SmartStock Location", location_id, "erpnext_warehouse")
    company = frappe.db.get_value("Warehouse", shelf, "company")
    receipt = frappe.get_doc({
        "doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": company, "to_warehouse": shelf,
        "items": [{"item_code": part_item, "qty": 5, "t_warehouse": shelf, "basic_rate": 10, "set_basic_rate_manually": 1}],
    })
    receipt.flags.ignore_permissions = True
    receipt.insert()
    receipt.submit()
    bom = frappe.get_doc({
        "doctype": "BOM", "item": device_item, "quantity": 1, "company": company, "is_active": 1, "is_default": 1,
        "items": [{"item_code": part_item, "qty": 2, "rate": 10}],
    })
    bom.flags.ignore_permissions = True
    bom.insert()
    bom.submit()
    frappe.db.commit()
    return bom.name


def set_browser_planning_role(role: str) -> None:
    """Switch the one synthetic planner between two known roles on the disposable site."""
    _require_browser_fixture()
    if role not in ("Administrator", "Viewer"):
        raise ValueError("Use a supported planner fixture role.")
    if frappe.db.get_value("SmartStock Company", data.COMPANY_A, "company") != "Fixture Company A":
        raise ValueError("The exact synthetic company is required.")
    table = "SmartStock Company Membership"
    member = frappe.db.get_value(
        table, {"company": data.COMPANY_A, "user": data.ADMINISTRATOR, "active": 1},
        ["name", "role"], as_dict=True,
    )
    if not member or member.role not in ("Administrator", "Viewer"):
        raise ValueError("The exact active planner fixture membership is required.")
    if member.role != role:
        frappe.db.set_value(table, member.name, "role", role)
        frappe.db.commit()


def seed_browser_planning_capacity(work_order: str, day: str) -> None:
    """Add report-only workstation data to the exact disposable planning work order."""
    from datetime import datetime, time, timedelta

    _require_browser_fixture()
    schedule_day = date.fromisoformat(day)
    work = frappe.db.get_value("Work Order", work_order, [
        "company", "production_item", "docstatus", "planned_start_date", "produced_qty",
    ], as_dict=True)
    if (not work or work.company != "Fixture Company A" or work.production_item != "SS-BROWSER-PLAN-DEVICE"
            or work.docstatus != 1 or work.produced_qty or not work.planned_start_date
            or frappe.utils.getdate(work.planned_start_date) != schedule_day):
        raise ValueError("The exact unproduced browser planning fixture is required.")
    start = datetime.combine(schedule_day, time(9))
    for tag, label, hours, minutes in (
        ("OVER", "Synthetic overloaded station", 1, 90),
        ("ZERO", "Synthetic zero-capacity station", 0, 30),
        ("FULL", "Synthetic full station", 1, 60),
    ):
        job_name = f"FIXTURE-BROWSER-PLAN-{tag}"
        if frappe.db.exists("Workstation", label) or frappe.db.exists("Job Card", job_name):
            raise ValueError("Use a fresh browser planning capacity fixture.")
        frappe.get_doc({"doctype": "Workstation", "name": label, "workstation_name": label,
                        "total_working_hours": hours, "production_capacity": 1}).db_insert()
        job = frappe.get_doc({"doctype": "Job Card", "name": job_name, "company": work.company,
                              "work_order": work_order, "workstation": label, "operation": "Synthetic planning slot"})
        job.db_insert()
        job.append("scheduled_time_logs", {"name": frappe.generate_hash(length=12), "from_time": start,
                                            "to_time": start + timedelta(minutes=minutes)}).db_insert()
    frappe.db.commit()


def seed_browser_repair_invoice_item() -> str:
    """Create a non-stock service item only on the isolated browser fixture."""
    _require_browser_fixture()
    company = frappe.db.get_value("SmartStock Company", data.COMPANY_A, "company")
    if company != "Fixture Company A":
        raise ValueError("The exact synthetic company is required for the repair service item.")
    item = "SS-BROWSER-REPAIR-SERVICE"
    if not frappe.db.exists("Item", item):
        group = frappe.db.get_value("Item Group", {"is_group": 0})
        _record("Item", item, item_code=item, item_name="Synthetic browser repair service", item_group=group,
                stock_uom="Nos", is_stock_item=0, is_sales_item=1, disabled=0)
        frappe.db.commit()
    return item


def seed_browser_repair_serials() -> str:
    """Put two synthetic, individually tracked repair parts on a fixture shelf."""
    _require_browser_fixture()
    profile = frappe.conf.get("smartstock_repairs", {}).get(data.COMPANY_A, {})
    if profile.get("require_approval") is not True:
        raise ValueError("The repair scan fixture needs Company A's approval policy.")
    frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
    item = "SS-BROWSER-REPAIR-SERIAL"
    product = "a0000000-0000-4000-8f00-000000000005"
    if frappe.db.exists("SmartStock Company Product", product):
        raise ValueError("Start this browser check with a fresh fixture site.")
    group = frappe.db.get_value("Item Group", {"is_group": 0})
    _record("Item", item, item_code=item, item_name="Synthetic serialized repair part", item_group=group,
            stock_uom="Nos", is_stock_item=1, has_serial_no=1, disabled=0)
    _record("SmartStock Company Product", product, company=data.COMPANY_A, sku="SMOKE-SERIAL-REPAIR",
            item=item, unit_code="pcs", active=1, approved_rate=10)
    shelf = frappe.db.get_value("SmartStock Location", data.LOCATION_A1_A01, "erpnext_warehouse")
    company = frappe.db.get_value("Warehouse", shelf, "company")
    receipt = frappe.get_doc({
        "doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": company,
        "items": [{"item_code": item, "qty": 2, "t_warehouse": shelf, "basic_rate": 10,
                   "set_basic_rate_manually": 1, "use_serial_batch_fields": 1,
                   "serial_no": "FIXTURE-BROWSER-REPAIR-A\nFIXTURE-BROWSER-REPAIR-B"}],
    })
    receipt.flags.ignore_permissions = True
    receipt.insert()
    receipt.submit()
    frappe.db.commit()
    return receipt.name


def prepare_partial_bill_catalog_browser():
    """Seed only a dedicated disposable site for the real read-only Catalog test."""
    import json
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from unittest.mock import patch
    from uuid import uuid4

    from smartstock.catalog import create_product
    from smartstock.orders import _as_erpnext
    from smartstock.supplier_amendment_requests import propose_outstanding_price
    from smartstock.supplier_amendment_reviews import approve_supplier_proposal
    from smartstock.supplier_partial_bills import (BROWSER_REVIEW_PROFILE, PROFILE, record_partial_bill_fixture,
                                                     record_partial_bill_payment_fixture)
    from smartstock.suppliers import add_supplier, create_supplier_order, receive_supplier_order
    from smartstock.test_invitations import acting_as

    if frappe.local.site != "fixture-partial-bill-ui-ci-a.smartstock.localhost":
        raise ValueError("Use the dedicated disposable partial-bill browser site.")
    company = frappe.db.get_value("SmartStock Company", data.COMPANY_A, "company")
    if company != "Fixture Company A":
        raise ValueError("Expected the disposable purchasing company.")
    company_doc = frappe.get_doc("Company", company)
    if company_doc.default_currency != "EUR":
        raise ValueError("Expected the synthetic EUR accounting sample.")
    name = "Synthetic partial bill browser vendor"
    if frappe.db.exists("Supplier", name):
        raise ValueError("Expected a fresh partial-bill fixture.")
    with _as_erpnext():
        native_supplier = frappe.get_doc({
            "doctype": "Supplier", "supplier_name": name, "supplier_type": "Company",
            "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True)
    with acting_as(data.ADMINISTRATOR):
        supplier = add_supplier({"company_id": data.COMPANY_A, "name": name})["supplier_id"]
        product = create_product({"company_id": data.COMPANY_A, "sku": "SYNTH-PARTIAL-BILL-BROWSER",
                                  "name": "Synthetic partial-bill browser product", "unit_code": "pcs"})["product_id"]
    profile = {
        PROFILE: {data.COMPANY_A: True}, BROWSER_REVIEW_PROFILE: {data.COMPANY_A: True},
        "smartstock_supplier_payables": {data.COMPANY_A: {
            "suppliers": {supplier: native_supplier.name}, "receipt_clearing_account": company_doc.stock_adjustment_account,
            "payable_account": company_doc.default_payable_account, "payment_account": company_doc.default_cash_account,
        }},
    }
    with patch.dict(frappe.conf, profile), patch.object(frappe, "in_test", True), acting_as(data.ADMINISTRATOR):
        scope = {"company_id": data.COMPANY_A}
        order = create_supplier_order({**scope, "supplier_id": supplier, "agreed_currency": "EUR",
                                      "operation_reference": str(uuid4()),
                                      "lines": [{"product_id": product, "quantity": 10, "agreed_unit_rate": "100"}]})["order_id"]
        intake = {**scope, "order_id": order, "location_id": data.LOCATION_A1_A01}
        first = receive_supplier_order({**intake, "reference": "BROWSER-SYNTH-A", "lines": [{"product_id": product, "quantity": 6}]})
        def bill(delivery, reference, quantity, amount):
            line = frappe.get_doc("Stock Entry", delivery["receipt_stock_entry"]).items[0].name
            return record_partial_bill_fixture({**scope, "order_id": order, "reference": reference, "amount": amount,
                                                "lines": [{"receipt_line_id": line, "quantity": quantity}]})
        bill_a = bill(first, "BROWSER-FIXTURE-BILL-A", 6, "600.00")
        proposal = propose_outstanding_price({**scope, "order_id": order, "product_id": product,
            "operation_reference": str(uuid4()), "expected_open_units": 4, "expected_price_revision": 1, "expected_currency": "EUR",
            "expected_unit_rate": "100", "proposed_unit_rate": "110", "reason": "Synthetic browser price change"})
        with acting_as(data.OWNER):
            approve_supplier_proposal({**scope, "proposal_id": proposal["proposal_id"], "review_reason": "Fixture approval"})
        second = receive_supplier_order({**intake, "reference": "BROWSER-SYNTH-B"})
        bill(second, "BROWSER-FIXTURE-BILL-B", 4, "440.00")
        record_partial_bill_payment_fixture({**scope, "order_id": order, "purchase_invoice": bill_a["purchase_invoice"],
                                              "amount": "200.00", "reference": "BROWSER-SYNTH-PAYMENT-A"})
    frappe.db.commit()

    # Opt in only on the exact isolated marker site; never log site credentials.
    path = Path(frappe.get_site_path("site_config.json"))
    config = json.loads(path.read_text(encoding="utf-8"))
    for key, value in profile.items():
        config[key] = value
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle, indent=2)
            handle.write("\n")
            handle.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return order


def verify_partial_bill_catalog_browser(order_id: str):
    """Verify the authorized browser read did not change the dedicated native records."""
    from decimal import Decimal
    from smartstock.supplier_partial_bills import review_partial_bill_fixture
    from smartstock.test_invitations import acting_as

    if frappe.local.site != "fixture-partial-bill-ui-ci-a.smartstock.localhost":
        raise ValueError("Use the dedicated disposable partial-bill browser site.")
    with acting_as(data.ADMINISTRATOR):
        review = review_partial_bill_fixture(data.COMPANY_A, order_id, browser_read=True)
    if (review["currency"] != "EUR"
        or [(row["reference"], row["amount"], row["outstanding_amount"]) for row in review["invoices"]]
        != [("BROWSER-FIXTURE-BILL-A", "600.00", "400.00"), ("BROWSER-FIXTURE-BILL-B", "440.00", "440.00")]
        or sorted((row["received_quantity"], row["billed_quantity"], row["unbilled_quantity"]) for row in review["receipt_lines"])
        != [(4, 4, 0), (6, 6, 0)]):
        raise ValueError("The isolated invoice or lot evidence changed.")
    payment_count = frappe.db.count("Payment Entry", {"reference_no": "BROWSER-SYNTH-PAYMENT-A",
                                                      "company": "Fixture Company A", "docstatus": 1})
    item = frappe.db.get_value("SmartStock Company Product", {"company": data.COMPANY_A,
                               "sku": "SYNTH-PARTIAL-BILL-BROWSER"}, "item")
    warehouse = frappe.db.get_value("SmartStock Location", data.LOCATION_A1_A01, "erpnext_warehouse")
    if not item or not warehouse:
        raise ValueError("The exact synthetic product and shelf must remain mapped.")
    balance = Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0))
    moves = frappe.db.count("Stock Ledger Entry", {"company": "Fixture Company A", "item_code": item,
                                                    "warehouse": warehouse, "is_cancelled": 0})
    if payment_count != 1 or balance != 10 or moves != 2:
        raise ValueError("The browser rehearsal changed stock or payments.")
    print("PASS native Catalog review leaves two actual lot bills, one fixture payment, and ten units unchanged", flush=True)



def prepare_partial_bill_native_preview_browser():
    """Create a single partly billed synthetic order on the dedicated preview site."""
    import json
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from unittest.mock import patch
    from uuid import uuid4

    from smartstock.catalog import create_product
    from smartstock.orders import _as_erpnext
    from smartstock.supplier_partial_bills import (BROWSER_NATIVE_PREVIEW_PROFILE, BROWSER_NATIVE_PREVIEW_SITE,
                                                     BROWSER_REVIEW_PROFILE, PROFILE, record_partial_bill_fixture)
    from smartstock.suppliers import (SUPPLIER_PRICE_AGREEMENT_PROFILE, add_supplier, create_supplier_order,
                                     receive_supplier_order)
    from smartstock.test_invitations import acting_as

    if frappe.local.site != BROWSER_NATIVE_PREVIEW_SITE:
        raise ValueError("Prepare only the exact disposable partial bill native preview site.")
    company = frappe.db.get_value("SmartStock Company", data.COMPANY_A, "company")
    if company != "Fixture Company A":
        raise ValueError("Expected the disposable purchasing company.")
    company_doc = frappe.get_doc("Company", company)
    vendor = "Synthetic native partial bill preview vendor"
    if company_doc.default_currency != "EUR" or frappe.db.exists("Supplier", vendor):
        raise ValueError("Expected a fresh synthetic EUR fixture.")
    with _as_erpnext():
        native = frappe.get_doc({"doctype": "Supplier", "supplier_name": vendor, "supplier_type": "Company",
                                 "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")}).insert()
        parent = frappe.db.get_value("Account", {"company": company, "root_type": "Liability",
                                                 "parent_account": ["is", "not set"], "is_group": 1}, "name")
        tax = frappe.get_doc({"doctype": "Account", "account_name": "Fixture browser partial bill tax",
                              "company": company, "parent_account": parent, "account_type": "Tax", "is_group": 0}).insert()
        template = frappe.get_doc({"doctype": "Purchase Taxes and Charges Template", "title": "Synthetic browser 10%",
                                   "company": company, "is_default": 0, "taxes": [
                                     {"charge_type": "On Net Total", "account_head": tax.name, "rate": 10,
                                      "category": "Total", "add_deduct_tax": "Add", "description": "Synthetic fixture tax"},
                                   ]}).insert()
    scope = {"company_id": data.COMPANY_A}
    with acting_as(data.ADMINISTRATOR):
        supplier = add_supplier({**scope, "name": vendor})["supplier_id"]
        product = create_product({**scope, "sku": "SYNTH-NATIVE-BILL-PREVIEW", "name": "Synthetic native preview item",
                                  "unit_code": "pcs"})["product_id"]
    profile = {
        PROFILE: {data.COMPANY_A: True}, BROWSER_REVIEW_PROFILE: {data.COMPANY_A: True},
        BROWSER_NATIVE_PREVIEW_PROFILE: {data.COMPANY_A: True},
        SUPPLIER_PRICE_AGREEMENT_PROFILE: {data.COMPANY_A: True},
        "smartstock_supplier_payables": {data.COMPANY_A: {
            "suppliers": {supplier: native.name}, "receipt_clearing_account": company_doc.stock_adjustment_account,
            "payable_account": company_doc.default_payable_account, "purchase_tax_template": template.name,
        }},
    }
    with patch.dict(frappe.conf, profile), patch.object(frappe, "in_test", True), acting_as(data.ADMINISTRATOR):
        order = create_supplier_order({**scope, "supplier_id": supplier, "agreed_currency": "EUR",
                                      "operation_reference": str(uuid4()), "lines": [
                                        {"product_id": product, "quantity": 8, "agreed_unit_rate": "10"},
                                      ]})["order_id"]
        received = receive_supplier_order({**scope, "order_id": order, "reference": "BROWSER-NATIVE-PREVIEW-DELIVERY",
                                          "location_id": data.LOCATION_A1_A01,
                                          "lines": [{"product_id": product, "quantity": 6}]})
        line = frappe.get_doc("Stock Entry", received["receipt_stock_entry"]).items[0].name
        record_partial_bill_fixture({**scope, "order_id": order, "reference": "BROWSER-PREVIEW-PREVIOUS-BILL", "amount": "22",
                                    "lines": [{"receipt_line_id": line, "quantity": 2}]})
    frappe.db.commit()
    path = Path(frappe.get_site_path("site_config.json"))
    config = json.loads(path.read_text(encoding="utf-8"))
    config.update(profile)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle, indent=2)
            handle.write("\n")
            handle.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return order


def verify_partial_bill_native_preview_browser(order_id: str):
    """Reconcile the exact order, native bill, payments and stock after preview."""
    from decimal import Decimal

    from smartstock.supplier_partial_bills import BROWSER_NATIVE_PREVIEW_SITE, review_partial_bill_fixture
    from smartstock.test_invitations import acting_as

    if frappe.local.site != BROWSER_NATIVE_PREVIEW_SITE:
        raise ValueError("Verify only the exact disposable partial bill native preview site.")
    with acting_as(data.ADMINISTRATOR):
        result = review_partial_bill_fixture(data.COMPANY_A, order_id, browser_read=True)
    if (result["currency"] != "EUR" or result.get("native_preview_available") is not True
        or [(row["reference"], row["amount"], row["outstanding_amount"]) for row in result["invoices"]]
        != [("BROWSER-PREVIEW-PREVIOUS-BILL", "22.00", "22.00")]
        or [(row["received_quantity"], row["billed_quantity"], row["unbilled_quantity"]) for row in result["receipt_lines"]]
        != [(6, 2, 4)]):
        raise ValueError("The single native bill and exact lot must remain unchanged.")
    invoice = result["invoices"][0]["purchase_invoice"]
    if frappe.db.exists("Payment Entry Reference", {"reference_doctype": "Purchase Invoice", "reference_name": invoice}):
        raise ValueError("The read-only preview must not create any payment allocation.")
    if frappe.db.get_value("SmartStock Supplier Order", order_id, "status") != "partial":
        raise ValueError("The read-only preview must not change the order status.")
    item = frappe.db.get_value("SmartStock Company Product", {"company": data.COMPANY_A,
                               "sku": "SYNTH-NATIVE-BILL-PREVIEW"}, "item")
    warehouse = frappe.db.get_value("SmartStock Location", data.LOCATION_A1_A01, "erpnext_warehouse")
    if not item or not warehouse:
        raise ValueError("The exact synthetic product and shelf must remain mapped.")
    on_hand = Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0))
    moves = frappe.db.count("Stock Ledger Entry", {"company": "Fixture Company A", "item_code": item,
                                                    "warehouse": warehouse, "is_cancelled": 0})
    if on_hand != 6 or moves != 1:
        raise ValueError("The read-only preview must leave six units in the original shelf.")
    print("PASS native partial bill browser preview leaves one bill, zero payments and six units unchanged", flush=True)



def _confirm_partial_preview_worker(site, sites_path, payload, gate):
    from unittest.mock import patch
    from smartstock.access import AccessError
    from smartstock.supplier_partial_bills import BROWSER_NATIVE_PREVIEW_SITE, confirm_reviewed_partial_bill_fixture
    from smartstock.test_receiving import signed_in_as

    if site != BROWSER_NATIVE_PREVIEW_SITE:
        raise ValueError("Partial-bill race worker needs the dedicated disposable site.")
    try:
        frappe.init(site=site, sites_path=sites_path)
        frappe.connect()
        if frappe.conf.get("allow_tests") is not True:
            raise ValueError("Partial-bill race worker requires explicit test permission.")
        get_value = frappe.db.get_value

        def synchronize(*args, **kwargs):
            if args[:3] == ("SmartStock Company", data.COMPANY_A, "name") and kwargs.get("for_update"):
                gate.wait(timeout=35)
            return get_value(*args, **kwargs)

        with signed_in_as(data.ADMINISTRATOR), patch.object(frappe.local.db, "get_value", side_effect=synchronize):
            native = confirm_reviewed_partial_bill_fixture(payload)
            frappe.db.commit()
        return native, None
    except AccessError as error:
        frappe.db.rollback()
        return None, error.code
    finally:
        frappe.destroy()


def verify_partial_bill_concurrent_confirmation(order_id: str):
    """Verify only one reviewed write in independent transactions on the synthetic site."""
    from concurrent.futures import ThreadPoolExecutor
    from decimal import Decimal
    from threading import Barrier
    from unittest.mock import patch

    from smartstock.supplier_partial_bills import (BROWSER_NATIVE_PREVIEW_SITE, confirm_reviewed_partial_bill_fixture,
                                                     preview_partial_bill_native_total_fixture, review_partial_bill_fixture)
    from smartstock.test_invitations import acting_as

    site = frappe.local.site
    if site != BROWSER_NATIVE_PREVIEW_SITE or frappe.conf.get("allow_tests") is not True:
        raise ValueError("Confirm only on the exact disposable site with tests enabled.")
    verify_partial_bill_native_preview_browser(order_id)
    scope = {"company_id": data.COMPANY_A, "order_id": order_id}
    with patch.object(frappe, "in_test", True):
        with acting_as(data.ADMINISTRATOR):
            before = review_partial_bill_fixture(data.COMPANY_A, order_id)
            lot, = before["receipt_lines"]
            payloads = []
            for reference in ("SYNTHETIC-CONFIRM-RACE-A", "SYNTHETIC-CONFIRM-RACE-B"):
                request = {**scope, "reference": reference,
                           "lines": [{"receipt_line_id": lot["receipt_line_id"], "quantity": 4}]}
                preview = preview_partial_bill_native_total_fixture(request)
                if preview["receipt_subtotal"] != "40.00" or preview["native_grand_total"] != "44.00":
                    raise ValueError("The two reviews must see the same four units and native totals.")
                payloads.append({**request, "amount": "44", "confirmation": preview["confirmation"]})
        frappe.db.rollback()
        gate = Barrier(2)
        sites_path = frappe.local.sites_path
        with ThreadPoolExecutor(max_workers=2) as pool:
            work = [pool.submit(_confirm_partial_preview_worker, site, sites_path, payload, gate) for payload in payloads]
            results = [task.result(timeout=120) for task in work]
        winners = [(payload, invoice) for payload, (invoice, error) in zip(payloads, results, strict=True)
                   if invoice and not error]
        rejected = [error for invoice, error in results if not invoice]
        if len(winners) != 1 or rejected != ["bill_exceeds_unbilled"]:
            raise ValueError("Exactly one reviewed bill must submit; the other must find the receipt exhausted.")
        payload, winner = winners[0]
        frappe.db.rollback()
        with acting_as(data.ADMINISTRATOR):
            if (winner["replayed"] or confirm_reviewed_partial_bill_fixture(payload) != {**winner, "replayed": True}):
                raise ValueError("The successful reference must recover the same native invoice when retried.")
            after = review_partial_bill_fixture(data.COMPANY_A, order_id)
        bills = {row["purchase_invoice"]: row for row in after["invoices"]}
        prior, = before["invoices"]
        new = bills.get(winner["purchase_invoice"], {})
        if (len(bills) != 2 or bills.get(prior["purchase_invoice"]) != prior
            or (new.get("reference"), new.get("amount"), new.get("outstanding_amount")) != (payload["reference"], "44.00", "44.00")
            or [(row["receipt_line_id"], row["received_quantity"], row["billed_quantity"], row["unbilled_quantity"])
                for row in after["receipt_lines"]] != [(lot["receipt_line_id"], 6, 6, 0)]):
            raise ValueError("The receipt and invoice ledger must show one new bill and no excess allocation.")
        company = "Fixture Company A"
        if frappe.db.exists("Payment Entry Reference", {"reference_doctype": "Purchase Invoice", "reference_name": ["in", list(bills)]}):
            raise ValueError("Confirming invoices must not allocate payments.")
        if frappe.db.get_value("SmartStock Supplier Order", order_id, "status") != "partial":
            raise ValueError("Confirming invoices must not mark an open order fully received.")
        item = frappe.db.get_value("SmartStock Company Product", {"company": data.COMPANY_A,
                                   "sku": "SYNTH-NATIVE-BILL-PREVIEW"}, "item")
        warehouse = frappe.db.get_value("SmartStock Location", data.LOCATION_A1_A01, "erpnext_warehouse")
        if not item or not warehouse:
            raise ValueError("The synthetic product and shelf must remain mapped.")
        balance = Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0))
        moves = frappe.db.count("Stock Ledger Entry", {"company": company, "item_code": item,
                                                        "warehouse": warehouse, "is_cancelled": 0})
        if balance != 6 or moves != 1:
            raise ValueError("Concurrent billing must not receive or move stock.")
        print("PASS concurrent reviewed partial billing commits one native invoice and exact retry without stock or payment", flush=True)


def verify_partial_bill_same_reference_concurrent_retry(order_id: str):
    """Prove two simultaneous confirmations of the same review share one native invoice."""
    from concurrent.futures import ThreadPoolExecutor
    from decimal import Decimal
    from threading import Barrier
    from unittest.mock import patch

    from smartstock.supplier_partial_bills import (BROWSER_NATIVE_PREVIEW_SITE, preview_partial_bill_native_total_fixture,
                                                     review_partial_bill_fixture)
    from smartstock.suppliers import receive_supplier_order
    from smartstock.test_invitations import acting_as

    site = frappe.local.site
    if site != BROWSER_NATIVE_PREVIEW_SITE or frappe.conf.get("allow_tests") is not True:
        raise ValueError("Confirm only on the exact disposable site with tests enabled.")
    scope = {"company_id": data.COMPANY_A, "order_id": order_id}
    with patch.object(frappe, "in_test", True):
        with acting_as(data.ADMINISTRATOR):
            before = review_partial_bill_fixture(data.COMPANY_A, order_id)
            if (sorted(row["amount"] for row in before["invoices"]) != ["22.00", "44.00"]
                or [(row["received_quantity"], row["billed_quantity"], row["unbilled_quantity"])
                    for row in before["receipt_lines"]] != [(6, 6, 0)]):
                raise ValueError("First complete the distinct-reference race on the same dedicated fixture.")
            delivered = receive_supplier_order({**scope, "location_id": data.LOCATION_A1_A01,
                                                "reference": "SYNTHETIC-CONCURRENT-RETRY-RECEIPT"})
            entry = delivered["receipt_stock_entry"]
            lot, = frappe.get_doc("Stock Entry", entry).items
            draft = {**scope, "reference": "SYNTHETIC-CONCURRENT-RETRY-BILL",
                     "lines": [{"receipt_line_id": lot.name, "quantity": 2}]}
            preview = preview_partial_bill_native_total_fixture(draft)
            if (preview["receipt_subtotal"], preview["native_grand_total"]) != ("20.00", "22.00"):
                raise ValueError("The later two units must preview EUR 22.00 in the same fixture.")
            payload = {**draft, "amount": "22", "confirmation": preview["confirmation"]}
        frappe.db.commit()
        gate = Barrier(2)
        sites_path = frappe.local.sites_path
        with ThreadPoolExecutor(max_workers=2) as pool:
            work = [pool.submit(_confirm_partial_preview_worker, site, sites_path, payload, gate) for _ in range(2)]
            results = [task.result(timeout=120) for task in work]
        if any(not invoice or error for invoice, error in results):
            raise ValueError("Both callers must see the successful same-reference native response.")
        replies = [invoice for invoice, _ in results]
        if len({reply["purchase_invoice"] for reply in replies}) != 1 or sorted(reply["replayed"] for reply in replies) != [False, True]:
            raise ValueError("Expected exactly one initial bill and one recovered response for that same invoice.")
        frappe.db.rollback()
        with acting_as(data.ADMINISTRATOR):
            after = review_partial_bill_fixture(data.COMPANY_A, order_id)
        bills = {row["purchase_invoice"]: row for row in after["invoices"]}
        new = bills.get(replies[0]["purchase_invoice"], {})
        if (len(bills) != 3 or any(bills.get(row["purchase_invoice"]) != row for row in before["invoices"])
            or (new.get("reference"), new.get("amount"), new.get("outstanding_amount")) != (draft["reference"], "22.00", "22.00")
            or sorted((row["received_quantity"], row["billed_quantity"], row["unbilled_quantity"])
                      for row in after["receipt_lines"]) != [(2, 2, 0), (6, 6, 0)]):
            raise ValueError("Same-reference retry must not duplicate the invoice or receipt allocation.")
        if frappe.db.exists("Payment Entry Reference", {"reference_doctype": "Purchase Invoice", "reference_name": ["in", list(bills)]}):
            raise ValueError("The later bill must not create a payment.")
        item = frappe.db.get_value("SmartStock Company Product", {"company": data.COMPANY_A,
                                   "sku": "SYNTH-NATIVE-BILL-PREVIEW"}, "item")
        warehouse = frappe.db.get_value("SmartStock Location", data.LOCATION_A1_A01, "erpnext_warehouse")
        if not item or not warehouse:
            raise ValueError("The exact disposable item and warehouse are required.")
        balance = Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0))
        moves = frappe.db.count("Stock Ledger Entry", {"company": "Fixture Company A", "item_code": item,
                                                        "warehouse": warehouse, "is_cancelled": 0})
        if balance != 8 or moves != 2 or frappe.db.get_value("SmartStock Supplier Order", order_id, "status") != "received":
            raise ValueError("The two supplier receipts must be the only source of eight units.")
        print("PASS simultaneous exact partial bill retries share one native invoice with no payment or stock change", flush=True)


def verify_native_partial_preview_distinct_lot_rates(order_id: str, verify_only: bool = False):
    """Verify a browser-facing preview over two differently priced synthetic posted lots."""
    from unittest.mock import patch
    from uuid import uuid4

    from smartstock.supplier_amendment_requests import PROPOSAL_PROFILE, propose_outstanding_price
    from smartstock.supplier_amendment_reviews import APPROVED_PRICE_PROFILE, approve_supplier_proposal
    from smartstock.supplier_partial_bills import (BROWSER_NATIVE_PREVIEW_SITE, preview_partial_bill_for_browser_fixture,
                                                     review_partial_bill_fixture)
    from smartstock.suppliers import receive_supplier_order
    from smartstock.test_invitations import acting_as

    if frappe.local.site != BROWSER_NATIVE_PREVIEW_SITE or frappe.conf.get("allow_tests") is not True:
        raise ValueError("Use only the dedicated native preview fixture with tests allowed.")
    if not isinstance(verify_only, bool):
        raise ValueError("verify_only must be a boolean.")
    if not verify_only:
        verify_partial_bill_native_preview_browser(order_id)
    scope = {"company_id": data.COMPANY_A, "order_id": order_id}
    product = frappe.db.get_value("SmartStock Company Product", {"company": data.COMPANY_A,
                                   "sku": "SYNTH-NATIVE-BILL-PREVIEW"}, "name")
    if not product:
        raise ValueError("Expected the exact fixture SKU.")
    if not verify_only:
        with patch.dict(frappe.conf, {PROPOSAL_PROFILE: {data.COMPANY_A: True}, APPROVED_PRICE_PROFILE: {data.COMPANY_A: True}}):
            with acting_as(data.ADMINISTRATOR):
                proposal = propose_outstanding_price({**scope, "product_id": product,
                    "operation_reference": str(uuid4()), "expected_open_units": 2, "expected_price_revision": 1,
                    "expected_currency": "EUR", "expected_unit_rate": "10", "proposed_unit_rate": "12",
                    "reason": "Synthetic two-rate native preview"})
            with acting_as(data.OWNER):
                result = approve_supplier_proposal({"company_id": data.COMPANY_A, "proposal_id": proposal["proposal_id"],
                                                   "review_reason": "Synthetic independent approval of the later two units"})
                if result["status"] != "approved":
                    raise ValueError("Expected independent approval for the two units still open.")
            with acting_as(data.ADMINISTRATOR):
                receive_supplier_order({**scope, "location_id": data.LOCATION_A1_A01,
                                        "reference": "SYNTHETIC-PREVIEW-LATER-RATE"})
    with acting_as(data.ADMINISTRATOR):
        before = review_partial_bill_fixture(data.COMPANY_A, order_id, browser_read=True)
        lots = {row["received_quantity"]: row for row in before["receipt_lines"]}
        if set(lots) != {2, 6} or len(before["invoices"]) != 1 or before.get("native_preview_available") is not True:
            raise ValueError("Expected two different posted lots with only the earlier bill recorded.")
        lines = [{"receipt_line_id": lots[6]["receipt_line_id"], "quantity": 4},
                 {"receipt_line_id": lots[2]["receipt_line_id"], "quantity": 2}]
        preview = preview_partial_bill_for_browser_fixture({**scope, "reference": "SYNTHETIC-COMBINED-PREVIEW", "lines": lines})
        after = review_partial_bill_fixture(data.COMPANY_A, order_id, browser_read=True)
    rows = {row["receipt_line_id"]: row for row in preview["lines"]}
    from decimal import Decimal
    values = [(rows[line["receipt_line_id"]]["stock_entry"], rows[line["receipt_line_id"]]["quantity"],
               Decimal(rows[line["receipt_line_id"]]["unit_rate"]), rows[line["receipt_line_id"]]["subtotal"]) for line in lines]
    if (len(rows) != 2 or values != [(lots[6]["stock_entry"], 4, Decimal(10), "40.00"),
                                    (lots[2]["stock_entry"], 2, Decimal(12), "24.00")]
        or (preview["currency"], preview["receipt_subtotal"], preview["native_grand_total"], preview["posted"])
        != ("EUR", "64.00", "70.40", False) or "confirmation" in preview or after != before):
        raise ValueError("The calculation must retain each receipt's original rate and leave the existing bill unchanged.")
    invoice = before["invoices"][0]["purchase_invoice"]
    if frappe.db.exists("Payment Entry Reference", {"reference_doctype": "Purchase Invoice", "reference_name": invoice}):
        raise ValueError("The combined preview must not create a payment allocation.")
    item = frappe.db.get_value("SmartStock Company Product", product, "item")
    warehouse = frappe.db.get_value("SmartStock Location", data.LOCATION_A1_A01, "erpnext_warehouse")
    if not item or not warehouse:
        raise ValueError("Expected the exact fixture stock mapping.")
    balance = Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0))
    moves = frappe.db.count("Stock Ledger Entry", {"company": "Fixture Company A", "item_code": item,
                                                    "warehouse": warehouse, "is_cancelled": 0})
    if balance != 8 or moves != 2:
        raise ValueError("The two synthetic receipts must remain the only stock movement.")
    if not verify_only:
        frappe.db.commit()
    print("PASS native combined preview retains two posted rates and EUR 70.40 without changing the bill or stock", flush=True)
    if verify_only:
        print("PASS after browser multi-rate preview one existing invoice eight units and no payments stay unchanged", flush=True)



def verify_native_partial_preview_distinct_lot_rates_after_browser(order_id: str):
    """Read back the fixture without passing a JSON boolean to Bench's Python CLI parser."""
    return verify_native_partial_preview_distinct_lot_rates(order_id, verify_only=True)


def _settle_browser_profitability_valuation(company: str) -> None:
    """Let the native CI worker settle submitted valuations before reading costs."""
    from collections import Counter
    from time import monotonic, sleep

    _require_browser_fixture()
    filters = {"docstatus": 1, "status": ["not in", ["Completed", "Skipped"]]}

    def pending():
        return frappe.get_all("Repost Item Valuation", filters=filters,
                              fields=["company", "status", "voucher_type"], limit_page_length=51)

    def summary(rows):
        return dict(sorted(Counter(f"{row.status}:{row.voucher_type or 'item/warehouse'}" for row in rows).items()))

    # This is a disposable fixture. The worker can only see these synthetic postings after the seed transaction commits.
    frappe.db.commit()
    rows = pending()
    scoped = [row for row in rows if row.company == company]
    if not scoped and len(rows) < 51:
        print("PASS profitability fixture valuation is settled before the cost read", flush=True)
        return
    print(f"Fixture valuation before cost read: {summary(rows)}", flush=True)
    if len(rows) >= 51 or any(row.company != company for row in rows):
        raise ValueError("The synthetic valuation jobs are outside the bounded company scope.")
    if any(row.status not in {"Queued", "In Progress"} for row in rows):
        raise ValueError("A synthetic valuation needs attention before the cost read.")
    if frappe.db.get_single_value("Stock Reposting Settings", "enable_parallel_reposting"):
        raise ValueError("The browser fixture expects the serial stock valuation worker.")

    method = "erpnext.stock.doctype.repost_item_valuation.repost_item_valuation.repost_entries"
    job = frappe.get_doc("Scheduled Job Type", {"method": method})
    # Reuse ERPNext's own scheduled job ID, so an already queued/running job
    # is not duplicated. Only request a run when something is still queued.
    if any(row.status == "Queued" for row in rows):
        job.enqueue(force=True)
    deadline = monotonic() + 50
    while True:
        # Poll fresh committed worker state, never alter job status directly.
        frappe.db.rollback()
        rows = pending()
        if not rows and not job.is_job_in_queue():
            print("PASS profitability fixture valuation is settled before the cost read", flush=True)
            return
        if (len(rows) >= 51 or any(row.company != company or row.status not in {"Queued", "In Progress"} for row in rows)
                or monotonic() >= deadline):
            print(f"Fixture valuation did not settle: {summary(rows)}", flush=True)
            raise ValueError("The synthetic valuation worker did not settle before the cost read.")
        sleep(1)


def configure_browser_profitability_rehearsal(mode: str) -> None:
    """Build one synthetic registered order for the disposable browser rehearsal only."""
    import json
    from decimal import Decimal
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from unittest.mock import patch
    from uuid import uuid4

    from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
    from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice
    from erpnext.selling.doctype.sales_order import sales_order
    from smartstock.catalog import PRODUCT, create_product
    from smartstock.invoice import inspect_return, issue_invoice, return_shipment
    from smartstock.operations_report import (ORDER_COST_SCOPE_REHEARSAL_PROFILE, ORDER_PROFITABILITY_REHEARSAL_PROFILE,
                                               _order_profitability_rehearsal_snapshot)
    from smartstock.orders import ORDER, _as_erpnext, confirm_order, import_orders
    from smartstock.picking import confirm_pick, dispatch_order, shipment_options
    from smartstock.test_invitations import acting_as

    _require_browser_fixture()
    if mode not in ("enable", "disable"):
        raise ValueError("Choose enable or disable for the synthetic fixture.")
    path = Path(frappe.get_site_path("site_config.json"))
    config = json.loads(path.read_text(encoding="utf-8"))
    fixture_marker = "smartstock_browser_profitability_rehearsal"
    keys = (ORDER_COST_SCOPE_REHEARSAL_PROFILE, ORDER_PROFITABILITY_REHEARSAL_PROFILE)
    result = None
    if mode == "enable":
        if fixture_marker in config or any(key in config for key in keys):
            raise ValueError("Start the browser profitability rehearsal with no active profile.")
        from smartstock.fixture_data import COMPANY_A, LOCATION_A1_A01

        with acting_as(data.ADMINISTRATOR):
            seed = uuid4().hex[:10]
            source = f"SYNTH-HTTPS-PROFIT-{seed}"
            sku = f"HTTPS-PROFIT-{seed.upper()}"
            product = create_product({"company_id": COMPANY_A, "sku": sku, "name": "Synthetic review item",
                                      "unit_code": "pcs", "approved_rate": "10", "sales_rate": "10"})
            item = frappe.db.get_value(PRODUCT, product["product_id"], "item")
            warehouse = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            native = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            if frappe.db.get_value("Company", native, "default_currency") != "EUR":
                raise ValueError("The browser profitability fixture expects EUR.")
            with _as_erpnext():
                stock = frappe.get_doc({"doctype": "Stock Entry", "company": native, "stock_entry_type": "Material Receipt",
                    "to_warehouse": warehouse, "items": [{"item_code": item, "qty": 5, "t_warehouse": warehouse,
                                                          "basic_rate": 10, "set_basic_rate_manually": 1}]})
                stock.flags.ignore_permissions = True
                stock.insert()
                stock.submit()
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            header = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased"
            row = f"{source}\ti1\t{frappe.utils.today()}\t{sku}\t3"
            import_orders({"company_id": COMPANY_A, "seller_account": "Synthetic Finance fixture", "marketplace": "DE",
                           "file_text": f"{header}\n{row}"})
            order = frappe.db.get_value(ORDER, {"company": COMPANY_A, "external_order_id": source}, "name")
            if not order:
                raise ValueError("The synthetic order was not imported.")
            params = {"company_id": COMPANY_A, "order_id": order}
            confirm_order(params)
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            center = frappe.db.get_value("Company", company, "cost_center")
            income = frappe.db.get_value("Company", company, "default_income_account")
            income_root = frappe.db.get_value("Account", {"company": company, "root_type": "Income", "is_group": 1,
                                                           "parent_account": ["is", "not set"]}, "name")
            tax_root = frappe.db.get_value("Account", {"company": company, "root_type": "Liability", "is_group": 1,
                                                        "parent_account": ["is", "not set"]}, "name")
            expense = frappe.db.get_value("Account", {"company": company, "account_type": "Cost of Goods Sold",
                                                      "account_currency": "EUR", "disabled": 0, "is_group": 0}, "name")
            if not all((center, income, income_root, tax_root, expense)):
                raise ValueError("The disposable fixture is missing its accounting accounts.")
            mapper = sales_order.make_delivery_note

            def fixture_expense(*args, **kwargs):
                draft = mapper(*args, **kwargs)
                for row in draft.items:
                    row.expense_account = expense
                return draft

            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            with patch.object(sales_order, "make_delivery_note", side_effect=fixture_expense):
                first = dispatch_order({**params, "operation_reference": str(uuid4()),
                                        "lines": [{"item_code": line["item_code"], "quantity": 2}]})
                second = dispatch_order({**params, "operation_reference": str(uuid4())})
            sale = {**params, "shipment_id": first["shipment_id"]}
            group, unit = frappe.db.get_value("Item", line["item_code"], ["item_group", "stock_uom"])
            with _as_erpnext():
                tax_account = frappe.get_doc({"doctype": "Account", "company": company,
                    "account_name": f"Synthetic tax on goods and freight {seed}", "parent_account": tax_root,
                    "is_group": 0, "account_type": "Tax", "account_currency": "EUR"}).insert(ignore_permissions=True).name
                freight_account = frappe.get_doc({"doctype": "Account", "company": company,
                    "account_name": f"Synthetic buyer freight income {seed}", "parent_account": income_root,
                    "is_group": 0, "account_currency": "EUR"}).insert(ignore_permissions=True).name
                freight_item = frappe.get_doc({"doctype": "Item", "item_code": f"SYNTH-SPLIT-FREIGHT-{seed}",
                    "item_name": "Synthetic buyer freight", "item_group": group, "stock_uom": unit,
                    "is_stock_item": 0, "is_sales_item": 1, "has_serial_no": 0, "has_batch_no": 0,
                }).insert(ignore_permissions=True).name

            insert = SalesInvoice.insert
            def add_freight(doc, *args, **kwargs):
                if doc.is_return or doc.update_stock or doc.company != company:
                    raise ValueError("Cannot append synthetic freight to this invoice.")
                doc.append("items", {"item_code": freight_item, "qty": 1, "rate": 10, "income_account": freight_account,
                                     "cost_center": center, "uom": unit, "stock_uom": unit, "conversion_factor": 1})
                doc.set("taxes", [{"charge_type": "On Net Total", "account_head": tax_account, "rate": 10,
                                   "description": "Synthetic tax on approved freight and goods", "cost_center": center}])
                return insert(doc, *args, **kwargs)

            with patch.object(SalesInvoice, "insert", new=add_freight):
                bills = [issue_invoice({**params, "shipment_id": shipment["shipment_id"], "operation_reference": ref})["invoice"]
                         for shipment, ref in ((first, "freight-proof-a"), (second, "freight-proof-b"))]
            returned = return_shipment({**sale, "operation_reference": "freight-proof-return",
                                        "lines": [{"item_code": line["item_code"], "quantity": 1}]})
            inspected = inspect_return({**sale, "return_id": returned["return_id"], "operation_reference": "freight-proof-restock",
                                       "disposition": "restock", "location_id": LOCATION_A1_A01})
            if not inspected["credit_note"]:
                raise ValueError("The synthetic buyer credit did not post.")
            expense_root = frappe.db.get_value("Account", {"company": company, "root_type": "Expense", "is_group": 1,
                                                           "parent_account": ["is", "not set"]}, "name")
            payable = frappe.db.get_value("Company", company, "default_payable_account")
            supplier_group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
            if not all((expense_root, payable, supplier_group)):
                raise ValueError("The disposable fixture is missing its purchasing accounts.")
            today = frappe.utils.today()
            with _as_erpnext():
                carrier_expense = frappe.get_doc({"doctype": "Account", "company": company, "parent_account": expense_root,
                    "account_name": f"Fixture split carrier expense {seed}", "is_group": 0, "account_currency": "EUR",
                }).insert(ignore_permissions=True).name
                carrier = frappe.get_doc({"doctype": "Supplier", "supplier_name": f"Fixture split carrier {seed}",
                    "supplier_group": supplier_group, "supplier_type": "Company",
                }).insert(ignore_permissions=True).name
                carrier_item = frappe.get_doc({"doctype": "Item", "item_code": f"SYNTH-SPLIT-CARRIER-{seed}",
                    "item_group": group, "stock_uom": unit, "is_stock_item": 0, "is_sales_item": 0, "is_purchase_item": 1,
                    "has_serial_no": 0, "has_batch_no": 0,
                }).insert(ignore_permissions=True).name

                def carrier_bill(label, amount):
                    bill = frappe.get_doc({"doctype": "Purchase Invoice", "company": company, "supplier": carrier,
                        "currency": "EUR", "conversion_rate": 1, "update_stock": 0, "credit_to": payable,
                        "posting_date": today, "bill_date": today, "due_date": today, "bill_no": f"FIXTURE-{seed}-{label}",
                        "items": [{"item_code": carrier_item, "qty": 1, "rate": amount, "expense_account": carrier_expense,
                                   "cost_center": center}],
                    })
                    bill.flags.ignore_permissions = True
                    bill.insert()
                    bill.submit()
                    return bill

                carrier_a, carrier_b, carrier_r = (carrier_bill(label, amount) for label, amount in
                                                    (("out-a", 8), ("out-b", 6), ("return", 2)))
                debit = make_debit_note(carrier_r.name)
                debit.update({"posting_date": today, "bill_date": today, "bill_no": f"FIXTURE-{seed}-credit",
                              "update_stock": 0, "update_outstanding_for_self": 1, "ignore_pricing_rule": 1})
                debit.flags.ignore_permissions = True
                debit.insert()
                debit.submit()
            claims = {movement: (bill.name, bill.items[0].name, carrier) for movement, bill in
                      ((first["delivery_note"], carrier_a), (second["delivery_note"], carrier_b),
                       (returned["delivery_return"], carrier_r))}
            linked = {carrier_r.name: [(debit.name, debit.items[0].name)]}
            profile = {"order_id": order, "return_id": returned["return_id"],
                       "buyer_freight": [freight_item, freight_account],
                       "carrier": [carrier, carrier_item, carrier_expense, payable], "bills": claims, "credits": linked}
            settings = {keys[0]: {COMPANY_A: True}, keys[1]: {COMPANY_A: profile}}
            _settle_browser_profitability_valuation(company)
            with patch.dict(frappe.conf, settings):
                snapshot = _order_profitability_rehearsal_snapshot(COMPANY_A, order)
            if tuple(Decimal(snapshot[key]) for key in ("net_revenue", "gross_profit", "net_carrier_cost",
                                                         "contribution_after_freight", "contribution_pct")) != (40, 20, 14, 6, 15):
                raise ValueError("The synthetic order did not reconcile to the browser rehearsal amounts.")
        frappe.db.commit()
        config.update(settings)
        config[fixture_marker] = True
        result = {"company_id": COMPANY_A, "order_id": order}
    elif config.get(fixture_marker) is True:
        for key in (*keys, fixture_marker):
            config.pop(key, None)
    else:
        return

    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(config, handle, indent=2)
            handle.write("\n")
            handle.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    if result:
        print("SMARTSTOCK_PROFITABILITY_HTTPS " + json.dumps(result), flush=True)
