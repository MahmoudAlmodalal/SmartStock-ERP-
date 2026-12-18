"""Render real order templates with synthetic records, independent of a Frappe site."""

import os
import sys
import unittest
from html import escape
from pathlib import Path
from types import SimpleNamespace as Record
from unittest.mock import patch

import conftest  # noqa: F401  (installs the frappe stub)
import frappe

from smartstock.access import AccessError


class PrintoutTests(unittest.TestCase):
    def setUp(self):
        # These dependencies need a live site but are never used in the print path.
        self.use(
            patch.dict(
                sys.modules,
                {
                    "smartstock.inventory_trace": Record(delivery_identities=None),
                    "smartstock.notifications": Record(),
                },
            )
        )

    def use(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def test_quote_locales_keep_identifiers_price_and_safe_address_lines(self):
        from smartstock.printouts import quote_page

        quote = {"quote_id": "QT-09-100", "valid_until": "2026-12-21", "currency": "EUR",
                 "total": "31.00", "lines": [{"sku": "09-GPU-1", "quantity": 2, "unit_price": "15.50"}]}
        for language, direction, title in (("ar", "rtl", "عرض سعر"), ("en", "ltr", "Quote"), ("de", "ltr", "Angebot")):
            with self.subTest(language=language):
                output = quote_page(quote, "Synthetic shop", "شارع <sample>\n10A-B", language)
                self.assertIn(f'lang="{language}" dir="{direction}"', output)
                self.assertIn(f"<h1>{title}</h1>", output)
                for value in ("QT-09-100", "2026-12-21", "09-GPU-1", "15.50", "31.00", "EUR"):
                    self.assertIn(value, output)
                self.assertIn('<div dir="auto">شارع &lt;sample&gt;</div><div dir="auto">10A-B</div>', output)
                self.assertNotIn("<sample>", output)
                if language == "ar":
                    self.assertIn("\u202a09-GPU-1\u202c", output)
                    self.assertIn("\u202a2026-12-21\u202c", output)
        with self.assertRaises(AccessError):
            quote_page(quote, "Synthetic shop", None, "xx")

    def test_documents(self):
        from smartstock import assembly, carrier_labels, invoice, picking

        sku, shelf, name = "GPU-09", "40-10-2", "بطاقة <GPU>"
        line = {"location_code": shelf, "sku": sku, "name": name, "quantity": 2}
        self.use(
            patch.object(
                picking,
                "get_pick_list",
                return_value={"order_id": "1", "external_order_id": "SO-1", "display_code": "SO-2026-0001", "lines": [line]},
            )
        )
        self.use(patch.object(frappe, "utils", Record(escape_html=escape), create=True))
        self.use(
            patch.object(
                frappe, "db", Record(get_value=lambda table, *_: name if table == "Item" else sku), create=True
            )
        )
        wo = Record(name="WO-1", production_item="pc", qty=1)
        self.use(patch.object(assembly, "_order_lock", return_value=(Record(company_id="company"), wo)))
        self.use(patch.object(assembly, "_state", return_value="released"))
        self.use(patch.object(assembly, "_shelves", return_value={"warehouse": {"code": shelf}}))
        self.use(
            patch.object(
                assembly,
                "_reservations",
                return_value=[Record(name="SRE-1", item_code="gpu", warehouse="warehouse", reserved_qty=2)],
            )
        )
        self.use(patch.object(assembly.assembly_parts, "reservation_units", return_value={
            "SRE-1": [("09-GPU-1", None), ("09-GPU-2", None)],
        }))
        order = Record(
            name="1",
            company="company",
            delivery_note="DN-1",
            external_order_id="SO-1", portal_reference="SO-2026-0001",
            shipping_address="عميل <name> PILOT-ARABIC-LINE\nPILOT-LATIN-LINE",
        )
        note = Record(
            name="DN-1", company="Co", posting_date="2026-12-13", items=[Record(name="line", item_code="gpu", qty=2, item_name=name)]
        )
        self.use(patch("smartstock.inventory_trace.delivery_identities", return_value={"line": {"serial_numbers": ["09-GPU-1", "09-GPU-2"]}}))
        self.use(patch.object(frappe, "get_doc", return_value=note, create=True))
        self.use(
            patch.object(
                carrier_labels,
                "tracking_for_delivery",
                return_value=Record(credential_id="test", carrier="DHL", tracking_number="10-20"),
            )
        )
        data = {
            "invoice": "INV-1",
            "delivery_note": "DN-1",
            "order_id": "1",
            "currency": "EUR",
            "total": "23.80",
            "net_total": "20.00",
            "tax_total": "3.80",
            "billing": {"name": "عميل <name>", "country": "DE", "vat_id": "1234"},
            "lines": [
                {
                    "item_code": "gpu",
                    "quantity": 2,
                    "rate": "10.00",
                    "amount": "20.00",
                    "serial_numbers": ["09-GPU-1", "09-GPU-2"],
                }
            ],
        }
        for locale, direction, titles, serials, vat in (
            (
                "de",
                "ltr",
                ("Kommissionierliste", "Kommissionierliste Montage", "Lieferschein", "Rechnung"),
                "Seriennummern",
                "Umsatzsteuer",
            ),
            ("en", "ltr", ("Pick list", "Parts list", "Delivery note", "Invoice"), "Serial numbers", "VAT"),
            (
                "ar",
                "rtl",
                ("قائمة الجمع", "قائمة القطع", "إشعار التسليم", "فاتورة"),
                "الأرقام التسلسلية",
                "ضريبة القيمة المضافة",
            ),
        ):
            with self.subTest(locale=locale):
                pick = picking.print_pick_list("company", "1", locale=locale)["html"]
                parts = assembly.print_build_pick_list("company", "WO-1", locale=locale)["html"]
                self.assertIn(serials, parts)
                self.assertIn("09-GPU-2", parts)
                delivery = picking.render_delivery_note(order, None, "html", locale)["html"]
                self.assertIn("09-GPU-2", delivery)
                self.assertIn(serials, delivery)
                bill = invoice.render_invoice(data, None, "html", locale=locale)["html"]
                repair_bill = invoice.render_invoice({**data, "delivery_note": "REPAIR-009"}, None, "html",
                                                     locale=locale, reference_kind="repair")["html"]
                repair_label = {"ar": "الصيانة", "en": "Repair", "de": "Reparatur"}[locale]
                self.assertIn(f'lang="{locale}" dir="{direction}"', repair_bill)
                for value in (repair_label, "INV-1", "REPAIR-009", "23.80", "09-GPU-1"):
                    self.assertIn(value, repair_bill)
                self.assertNotIn("DN-1", repair_bill)
                align = "right" if locale == "ar" else "left"
                self.assertIn(
                    f'<div style="text-align:{align};margin-bottom:0.6em">'
                    '<div dir="auto">عميل &lt;name&gt; PILOT-ARABIC-LINE</div>'
                    '<div dir="auto">PILOT-LATIN-LINE</div></div>',
                    delivery,
                )
                for kind, doc, title in zip(
                    ("pick", "parts", "delivery", "invoice"), (pick, parts, delivery, bill), titles
                ):
                    if os.environ.get("SMARTSTOCK_PRINT_SAMPLES"):
                        path = Path(os.environ["SMARTSTOCK_PRINT_SAMPLES"])
                        path.mkdir(parents=True, exist_ok=True)
                        (path / f"{locale}-{kind}.html").write_text(doc, encoding="utf-8")
                    self.assertIn(f'<html lang="{locale}" dir="{direction}">', doc)
                    self.assertIn(f"<h1>{title}</h1>", doc)
                    self.assertIn("<td>2</td>", doc)
                    self.assertIn("بطاقة &lt;GPU&gt;", doc)
                    self.assertNotIn("<GPU>", doc)
                for doc in (pick, parts):
                    self.assertIn(shelf, doc)
                    self.assertIn(sku, doc)
                for doc in (delivery, bill):
                    self.assertNotIn(shelf, doc)
                    self.assertIn("عميل &lt;name&gt;", doc)
                self.assertIn("10-20", delivery)
                self.assertIn(sku, delivery)
                for value in (serials, vat, "09-GPU-1", "EUR", "20.00", "3.80", "23.80", "DN-1"):
                    self.assertIn(value, bill)
                if locale == "ar":
                    self.assertIn("\u202a40-10-2\u202c", parts)
                    self.assertIn("\u202a09-GPU-1\u202c", bill)
                if locale == "de":
                    self.assertEqual(picking.print_pick_list("company", "1")["html"], pick)

    def test_rejects_unknown_locale(self):
        from smartstock import picking

        with patch.object(picking, "get_pick_list", return_value={}), self.assertRaises(AccessError) as error:
            picking.print_pick_list("company", "1", locale="xx")
        self.assertEqual(error.exception.status, 400)
        self.assertIn("locale", error.exception.fields)
