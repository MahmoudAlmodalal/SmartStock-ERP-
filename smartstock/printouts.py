"""Language and layout shared by HTML print views and their PDF exports."""

from html import escape

from smartstock.access import AccessError

# Keep identifiers, amounts and product names exactly as recorded in ERPNext.
_LABELS = {
    "pick": ("Kommissionierliste", "Pick list", "قائمة الجمع"),
    "parts": ("Kommissionierliste Montage", "Parts list", "قائمة القطع"),
    "delivery": ("Lieferschein", "Delivery note", "إشعار التسليم"),
    "invoice": ("Rechnung", "Invoice", "فاتورة"),
    "order": ("Bestellung", "Order", "الطلب"),
    "work_order": ("Fertigungsauftrag", "Work order", "أمر التجميع"),
    "location": ("Lagerplatz", "Location", "موقع التخزين"),
    "sku": ("Artikelnummer", "SKU", "رمز المنتج"),
    "description": ("Bezeichnung", "Description", "الوصف"),
    "quantity": ("Menge", "Quantity", "الكمية"),
    "missing": ("Ersatz fehlt", "Replacement needed", "بانتظار البديل"),
    "price": ("Preis", "Unit price", "سعر الوحدة"),
    "amount": ("Betrag", "Amount", "المبلغ"),
    "address": ("Lieferadresse", "Shipping address", "عنوان الشحن"),
    "tracking": ("Sendungsnummer", "Tracking number", "رقم التتبع"),
    "test_tracking": ("Test-Sendungsnummer", "Test tracking number", "رقم التتبع التجريبي"),
    "serials": ("Seriennummern", "Serial numbers", "الأرقام التسلسلية"),
    "batches": ("Chargen", "Batches", "الدفعات"),
    "net": ("Netto", "Net", "المبلغ الصافي"),
    "tax": ("Umsatzsteuer", "VAT", "ضريبة القيمة المضافة"),
    "total": ("Gesamt", "Total", "الإجمالي"),
}


def labels(locale: str) -> dict[str, str]:
    if locale not in ("de", "en", "ar"):
        raise AccessError("validation_error", 400, "Invalid request.", {"locale": "Use de, en or ar."})
    index = ("de", "en", "ar").index(locale)
    return {key: values[index] for key, values in _LABELS.items()}


def identifier(value, locale: str) -> str:
    """Keep digit-led codes and punctuation together inside Arabic paragraphs."""
    # wkhtmltopdf's older Qt renders isolate marks as boxes. Use a bounded LTR embedding.
    return f"\u202a{value}\u202c" if locale == "ar" else str(value)


def page(title: str, reference: str, head: list[str], rows: list[list], details: str = "", *, locale="de") -> str:
    """Escape plain text. Only details contains pre-escaped markup."""
    direction = "rtl" if locale == "ar" else "ltr"
    cells = "".join(f'<th scope="col">{escape(h)}</th>' for h in head)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in row) + "</tr>" for row in rows)
    return (
        f'<!doctype html><html lang="{escape(locale)}" dir="{direction}"><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title>"
        "<style>body{font-family:sans-serif}table{border-collapse:collapse;width:100%}"
        "td,th{border:1px solid #555;padding:4px 8px;text-align:start;overflow-wrap:anywhere}"
        "tr{page-break-inside:avoid}thead{display:table-header-group}</style></head><body>"
        f"<h1>{escape(title)}</h1><p>{escape(reference)}</p>{details}"
        f"<table><thead><tr>{cells}</tr></thead><tbody>{body}</tbody></table></body></html>"
    )
