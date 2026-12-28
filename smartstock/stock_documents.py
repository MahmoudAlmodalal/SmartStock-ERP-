"""Render company-scoped current stock rows without changing their quantities."""
from decimal import Decimal
from io import BytesIO

from smartstock.access import AccessError
from smartstock.printouts import identifier, page
from smartstock.receipt_rules import format_quantity

_LABELS = {
    "de": ("Bestandsbericht", "Lager", "Platz", "SKU", "Einheit", "Bestand", "Reserviert", "Verfügbar", "Gesperrt", "Wert", "Währung"),
    "en": ("Stock report", "Warehouse", "Shelf", "SKU", "Unit", "On hand", "Reserved", "Available", "Unavailable", "Value", "Currency"),
    "ar": ("تقرير المخزون", "المستودع", "الرف", "رمز المنتج", "الوحدة", "الموجود", "المحجوز", "المتاح", "غير المتاح", "القيمة", "العملة"),
}


def render(company, stamp, rows, file_format, locale):
    title, *columns = _LABELS[locale]
    if file_format == "xlsx":
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.utils import get_column_letter

        book = Workbook(write_only=True)
        sheet = book.create_sheet(title)
        sheet.freeze_panes = "A3"
        sheet.sheet_view.rightToLeft = locale == "ar"
        for i in range(1, len(columns) + 1):
            sheet.column_dimensions[get_column_letter(i)].width = 28 if i < 4 else 18

        def cell(value):
            result = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                result.data_type = "s"
            return result

        sheet.append([cell(company), cell(stamp)])
        sheet.append(columns)
        for row in rows:
            sheet.append([cell(value) for value in row])
        stream = BytesIO()
        book.save(stream)
        return stream.getvalue()

    import pdfkit

    def display(value):
        text = format_quantity(value) if isinstance(value, Decimal) else str(value or "")
        return identifier(text, locale)

    html = page(title, f"{company} · {identifier(stamp, locale)}", columns,
                [[display(v) for v in row] for row in rows], locale=locale)
    try:
        return pdfkit.from_string(html, options={
            "encoding": "UTF-8", "orientation": "Landscape", "page-size": "A4",
            "disable-javascript": None, "disable-local-file-access": None,
        })
    except Exception as error:
        raise AccessError("pdf_unavailable", 503, "The stock report could not be rendered.") from error
