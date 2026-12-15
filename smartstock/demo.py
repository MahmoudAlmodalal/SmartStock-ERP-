"""Bench-only Palestine pilot for a dedicated demo site. See docs/pilot/demo.md."""

import os
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

import frappe
from erpnext.setup.setup_wizard.setup_wizard import setup_complete

from smartstock import (
    assembly,
    catalog,
    commerce,
    direct_sales,
    exports,
    invoice,
    operations_report,
    pc_builds,
    picking,
    quotes,
    repairs,
    suppliers,
    workspace,
)
from smartstock.fixtures import _posting_identity
from smartstock.stock_reads import QUARANTINE

COMPANY = "شركة الأفق لتقنيات الحاسوب"
COMPANY_ID = "8ca76513-ff4b-4e51-ac65-1e477ba81bc6"
MAIN = "المستودع الرئيسي - غزة"
SHELVES = {
    "A-01": "معالجات ولوحات",
    "A-02": "كروت شاشة",
    "B-01": "ذواكر وتخزين",
    "C-01": "مزودات طاقة وصناديق",
}
STAFF = (
    ("owner", "محمود النجار", "Owner", "overview"),
    ("manager", "ليان الخطيب", "Administrator", "overview"),
    ("receiver", "أنس منصور", "Warehouse Employee", "inventory"),
    ("technician", "ياسر حمدان", "Warehouse Employee", "inventory"),
    ("accountant", "سارة عوض", "Administrator", "finance"),
)

# SKU, display name, shelf, opening units, USD cost, tax-inclusive price, serialized
PARTS = (
    ("CPU-R7-7800X3D", "معالج AMD Ryzen 7 7800X3D", "A-01", 18, 325, 409, True),
    ("GPU-RTX4070S", "بطاقة GeForce RTX 4070 SUPER 12GB", "A-02", 23, 545, 689, True),
    ("RAM-DDR5-32G", "طقم ذاكرة Kingston Fury DDR5 32GB", "B-01", 30, 88, 119, True),
    ("SSD-NVME-1TB", "قرص Samsung 990 EVO 1TB", "B-01", 32, 69, 95, True),
    ("MB-B650-PRO", "لوحة MSI PRO B650-S WiFi", "A-01", 20, 138, 179, True),
    ("PSU-750W-GOLD", "مزود طاقة Corsair RM750e Gold", "C-01", 20, 89, 119, True),
    ("CASE-ATX-MESH", "صندوق ATX بواجهة شبكية", "C-01", 25, 48, 69, False),
    ("CPU-R5-7600", "معالج AMD Ryzen 5 7600", "A-01", 22, 155, 199, True),
    ("GPU-RTX4060", "بطاقة GeForce RTX 4060 8GB", "A-02", 18, 265, 339, True),
    ("RAM-DDR4-16G", "ذاكرة Crucial DDR4 16GB", "B-01", 40, 32, 45, False),
    ("SSD-SATA-512G", "قرص تخزين SATA 512GB", "B-01", 40, 31, 45, False),
    ("FAN-PWM-120", "مروحة تبريد PWM 120mm", "C-01", 60, 7, 12, False),
    ("COOLER-AK400", "مبرد معالج DeepCool AK400", "C-01", 30, 24, 35, False),
    ("SSD-NVME-2TB", "قرص WD Black SN850X 2TB", "B-01", 26, 129, 169, True),
    ("PC-RTX4070", "تجميعة ألعاب RTX 4070", None, 0, 1254, 1649, True),
)


def _ref(label):
    return str(uuid5(NAMESPACE_URL, f"smartstock:palestine:{label}"))


def _insert(doctype, **fields):
    return frappe.get_doc(dict(doctype=doctype, **fields)).insert()


def _setup(today):
    country = frappe.db.get_value("Country", {"code": "ps"})
    setup_complete(
        frappe._dict(
            company_name=COMPANY,
            company_abbr="UFQ",
            country=country,
            currency="USD",
            language="en",
            timezone="Asia/Gaza",
            fy_start_date=f"{today.year}-01-01",
            fy_end_date=f"{today.year}-12-31",
        )
    )
    if not frappe.db.exists("Company", {"name": COMPANY, "abbr": "UFQ", "default_currency": "USD"}):
        raise ValueError("Expected the USD pilot company.")
    start = today - timedelta(days=62)
    if not frappe.db.exists("Fiscal Year", {"year_start_date": ["<=", start], "year_end_date": [">=", start]}):
        _insert(
            "Fiscal Year",
            year=str(start.year),
            year_start_date=f"{start.year}-01-01",
            year_end_date=f"{start.year}-12-31",
        )
    frappe.get_doc({"doctype": "SmartStock Company", "company": COMPANY, "active": 1}).insert(set_name=COMPANY_ID)
    for flag in (
        "enable_stock_reservation",
        "enable_serial_and_batch_no_for_item",
        "auto_create_serial_and_batch_bundle_for_outward",
    ):
        frappe.db.set_single_value("Stock Settings", flag, 1)
    frappe.db.set_single_value(
        "Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
    )
    _posting_identity()
    _insert(
        "Currency Exchange",
        date=start,
        from_currency="ILS",
        to_currency="USD",
        exchange_rate=0.28,
        for_selling=1,
        for_buying=1,
    )
    parent = frappe.db.get_value("Account", {"company": COMPANY, "account_type": "Tax", "is_group": 1})
    tax = _insert(
        "Account",
        company=COMPANY,
        account_name="ضريبة المبيعات التجريبية",
        account_type="Tax",
        parent_account=parent
        or frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Liability", "is_group": 1}),
    )
    template = _insert(
        "Sales Taxes and Charges Template",
        company=COMPANY,
        title="ضريبة تجريبية شاملة",
        taxes=[
            {
                "charge_type": "On Net Total",
                "included_in_print_rate": 1,
                "rate": 16,
                "description": "ضريبة تجريبية",
                "account_head": tax.name,
            }
        ],
    )
    return template.name


def _warehouse():
    def warehouse(label, parent, group=False):
        return _insert(
            "Warehouse", company=COMPANY, warehouse_name=label, parent_warehouse=parent, is_group=int(group)
        ).name

    root = frappe.db.get_value(
        "Warehouse", {"company": COMPANY, "is_group": 1, "parent_warehouse": ["is", "not set"]}
    )
    main = warehouse(MAIN, root, True)
    site = _insert("SmartStock Warehouse", company=COMPANY_ID, warehouse=main, active=1)
    locations = {}
    for code, label in SHELVES.items():
        leaf = warehouse(f"{code} · {label}", main)
        locations[code] = _insert(
            "SmartStock Location",
            warehouse=site.name,
            location_code=code,
            label=label,
            erpnext_warehouse=leaf,
            active=1,
        ).name
    # Returns must never be mapped to an allocatable SmartStock Location.
    warehouse(QUARANTINE, warehouse("Q-01 · منطقة العزل والفحص", main, True))
    return site.name, locations


def _staff(warehouse):
    for job, name, role, view in STAFF:
        first, last = name.split()
        email = f"{job}@ufq.example"
        _insert(
            "User",
            email=email,
            first_name=first,
            last_name=last,
            language="ar",
            user_type="Website User",
            send_welcome_email=0,
            new_password=os.getenv("SMARTSTOCK_DEMO_PASSWORD") if job == "manager" else None,
        )
        member = _insert(
            "SmartStock Company Membership",
            company=COMPANY_ID,
            user=email,
            role=role,
            active=1,
            dashboard_view=view,
            assemble_pc=int(job == "technician"),
            can_receive=int(job in ("receiver", "manager")),
        )
        _insert("SmartStock Warehouse Assignment", membership=member.name, warehouse=warehouse)


@contextmanager
def _days_ago(days):
    # Native documents, ledgers and warranty
    # snapshots must all see the same business date at submission time.
    clock = frappe.utils.data.now_datetime

    def business_time():
        return clock() - timedelta(days=days)

    with (
        patch.object(frappe.utils.data, "now_datetime", business_time),
        patch("erpnext.utilities.transaction_base.now_datetime", business_time),
    ):
        yield


def _catalog(locations, today):
    products = {}
    for sku, name, _, _, cost, price, serial in PARTS:
        product = catalog.create_product(
            {
                "company_id": COMPANY_ID,
                "sku": sku,
                "name": name,
                "unit_code": "pcs",
                "approved_rate": str(cost),
                "sales_rate": str(price),
                "tracking": "serial" if serial else "none",
            }
        )
        products[sku] = product["product_id"]
        if serial:
            item = frappe.db.get_value("SmartStock Company Product", products[sku], "item")
            frappe.db.set_value("Item", item, "warranty_period", 365)

    name = "شركة المدار لتوريد الحاسوب"
    supplier = suppliers.add_supplier({"company_id": COMPANY_ID, "name": name})["supplier_id"]
    native = _insert(
        "Supplier",
        supplier_name=name,
        supplier_type="Company",
        supplier_group=frappe.db.get_value("Supplier Group", {"is_group": 0}),
    )
    company = frappe.get_doc("Company", COMPANY)
    profile = {
        "suppliers": {supplier: native.name},
        "payable_account": company.default_payable_account,
        "receipt_clearing_account": company.stock_received_but_not_billed,
    }
    with patch.dict(frappe.conf, smartstock_supplier_payables={COMPANY_ID: profile}):
        # The historical baskets use B and C stock. The CPU and GPU deliveries
        # straddle the reporting boundary so both periods show purchases.
        for shelf, age in (("B-01", 62), ("C-01", 62), ("A-01", today.day), ("A-02", 0)):
            lines, total = [], 0
            for sku, _, code, qty, cost, _, serial in PARTS:
                if code == shelf:
                    line = {"product_id": products[sku], "quantity": qty}
                    if serial:
                        line["serial_numbers"] = [f"UFQ-{sku}-{n:03}" for n in range(1, qty + 1)]
                    lines.append(line)
                    total += cost * qty
            with _days_ago(age):
                ordered = [{k: v for k, v in line.items() if k != "serial_numbers"} for line in lines]
                order = suppliers.create_supplier_order(
                    {"company_id": COMPANY_ID, "supplier_id": supplier, "lines": ordered}
                )
                base = {"company_id": COMPANY_ID, "order_id": order["order_id"], "reference": f"UFQ-{shelf}"}
                suppliers.receive_supplier_order(dict(base, location_id=locations[shelf], lines=lines))
                suppliers.record_supplier_invoice(dict(base, amount=str(total)))
    suppliers.create_supplier_order(
        {
            "company_id": COMPANY_ID,
            "supplier_id": supplier,
            "product_id": products["SSD-SATA-512G"],
            "quantity": 12,
        }
    )
    return products


def _customers():
    return [
        quotes.create_customer(
            {
                "company_id": COMPANY_ID,
                "display_name": name,
                "shipping_address": address,
                "destination_country": "PS",
                "buyer_type": "b2c",
            }
        )["customer_id"]
        for name, address in (
            ("هبة سالم", "غزة، حي الرمال، شارع الوحدة"),
            ("محمد الزين", "دير البلح، شارع النخيل"),
            ("نور شاهين", "غزة، تل الهوى"),
            ("عمر أبو عودة", "خان يونس، حي الأمل"),
            ("ريم الحسن", "غزة، شارع الجلاء"),
            ("باسل الدحدوح", "غزة، حي النصر"),
        )
    ]


def _sales(products, buyers, today):
    prices = {sku: price for sku, _, _, _, _, price, _ in PARTS}

    def sale(label, buyer, basket, stage="invoice", *, ils=False, notes=""):
        currency = "ILS" if ils else "USD"
        fx = commerce.rate(commerce.settings(invoice._finance(COMPANY_ID)), currency)
        lines = [
            {"product_id": products[sku], "quantity": qty, "unit_price": str(commerce.money(prices[sku] / fx))}
            for sku, qty in basket.items()
        ]
        order = direct_sales.create(
            {
                "company_id": COMPANY_ID,
                "customer_id": buyers[buyer],
                "operation_reference": _ref(label),
                "source": "whatsapp" if stage != "invoice" else "store",
                "currency": currency,
                "lines": lines,
                "notes": notes,
            }
        )
        if order["status"] != "confirmed":
            raise ValueError(f"Unable to reserve {label}: {order}")
        base = {"company_id": COMPANY_ID, "order_id": order["order_id"]}
        if stage == "confirmed":
            return base
        picking.confirm_pick(base)
        if stage == "picked":
            return base
        picking.dispatch_order(base)
        result = invoice.issue_invoice(dict(base, operation_reference=label))
        if label.startswith("history-"):
            return base
        # Simulate the connector response locally. Never enqueue a delivery.
        key = invoice._transfer_key(COMPANY_ID, result["invoice"])
        state = (
            {"last_failure_code": "missing_account_mapping"}
            if label == "failed"
            else {"status": "confirmed", "external_reference": f"UFQ-{result['invoice']}"}
        )
        frappe.db.set_value(invoice.TRANSFER, key, state)
        return base

    # Include the last day before month start, even on the first of a month.
    baskets = (
        {"CASE-ATX-MESH": 2, "FAN-PWM-120": 4},
        {"SSD-SATA-512G": 3},
        {"RAM-DDR4-16G": 4, "COOLER-AK400": 1},
        {"COOLER-AK400": 2, "CASE-ATX-MESH": 1},
    )
    for i, days in enumerate(sorted({56, 44, 35, 29, 24, 18, 12, 7, 3, 1, today.day}, reverse=True)):
        with _days_ago(days):
            sale(f"history-{days}", i % len(buyers), baskets[i % len(baskets)])

    batch = exports.prepare(
        {
            "company_id": COMPANY_ID,
            "provider": "generic",
            "period_start": str(today - timedelta(days=56)),
            "period_end": str(today - timedelta(days=1)),
        },
        save=True,
    )
    exports.decide(
        {"company_id": COMPANY_ID, "batch_id": batch["batch_id"], "status": "accepted", "reference": "UFQ-001"}
    )
    commerce.save_settings({"company_id": COMPANY_ID, "provider": "legacy"})
    returned = sale("defect", 1, {"SSD-SATA-512G": 1}, notes="القرص لا يظهر عند التشغيل")
    invoice.return_shipment(dict(returned, operation_reference="Q-01"))
    sale("synced", 2, {"CASE-ATX-MESH": 1, "FAN-PWM-120": 3}, ils=True)
    sale("failed", 3, {"RAM-DDR4-16G": 2, "SSD-SATA-512G": 1})
    sale("staging", 4, {"CASE-ATX-MESH": 1, "COOLER-AK400": 1}, "picked", notes="جاهز للاستلام من الفرع")
    sale("whatsapp-1", 0, {"CPU-R5-7600": 1, "MB-B650-PRO": 1}, "confirmed", ils=True)
    sale("whatsapp-2", 5, {"GPU-RTX4060": 1, "SSD-NVME-2TB": 1}, "confirmed")


def _workshop(products, buyers):
    order = pc_builds.create_order(
        {
            "company_id": COMPANY_ID,
            "customer_id": buyers[5],
            "product_id": products["PC-RTX4070"],
            "operation_ref": _ref("gaming"),
        }
    )
    parts = ("CPU-R7-7800X3D", "GPU-RTX4070S", "RAM-DDR5-32G", "SSD-NVME-1TB", "MB-B650-PRO", "PSU-750W-GOLD")
    components = [{"product_id": products[sku], "quantity": 1} for sku in parts]
    build = assembly.assemble_order(
        {"company_id": COMPANY_ID, "order_id": order["order_id"], "components": components}
    )
    if build["status"] != "assembling":
        raise ValueError(f"Unable to release PC: {build}")
    for buyer, device, serial, fault in (
        (0, "حاسوب مكتبي Ryzen 5", "UFQ-SVC-021", "انطفاء مفاجئ أثناء اللعب"),
        (4, "حاسوب محمول Lenovo ThinkPad", "UFQ-SVC-022", "ضجيج المروحة وارتفاع الحرارة"),
    ):
        ticket = repairs.intake(
            {
                "company_id": COMPANY_ID,
                "customer_id": buyers[buyer],
                "device": device,
                "serial_number": serial,
                "intake_condition": fault,
                "operation_reference": _ref(serial),
            }
        )
    repairs.status_update(
        {
            "company_id": COMPANY_ID,
            "repair_id": ticket["repair_id"],
            "status": "in_repair",
            "diagnosis": "تحتاج المروحة إلى الاستبدال وتنظيف فتحات التهوية",
        }
    )


def seed_palestine_pilot():
    """Create a single transactional snapshot. Replays preserve live demo changes."""
    if frappe.session.user != "Administrator" or frappe.conf.get("smartstock_accounting_destination"):
        raise ValueError("Run as Administrator on an isolated demo site without an accounting connector.")
    if frappe.db.exists("SmartStock Company", {"name": COMPANY_ID, "company": COMPANY}):
        return {"company_id": COMPANY_ID, "created": False}
    if frappe.db.exists("Company", {}) or frappe.db.exists("SmartStock Company", {}):
        raise ValueError("Use an empty demo site. This command initializes site-wide ERPNext settings.")
    today = frappe.utils.getdate()
    template = _setup(today)
    warehouse, locations = _warehouse()
    _staff(warehouse)
    # Bench has no web session. Retain all membership and capability checks.
    actor = {"login": "manager@ufq.example", "name": "ليان الخطيب"}
    with patch("smartstock.access._active_actor", return_value=actor):
        commerce.save_settings(
            {
                "company_id": COMPANY_ID,
                "currencies": ["USD", "ILS"],
                "country": "PS",
                "provider": "generic",
                "tax_template": template,
                "sales_currency": "USD",
            }
        )
        products = _catalog(locations, today)
        buyers = _customers()
        _sales(products, buyers, today)
        _workshop(products, buyers)
        workspace.snapshot()
        return {
            "company_id": COMPANY_ID,
            "created": True,
            "manager": actor["login"],
            "summary": operations_report.summary(COMPANY_ID),
        }
