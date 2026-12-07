import frappe
from frappe.model.document import Document


class SmartStockLocation(Document):
    def validate(self) -> None:
        code = (self.get("location_code") or "").strip().upper()
        if not 1 <= len(code) <= 64:
            frappe.throw("Location code must contain 1 to 64 characters.")
        self.set("location_code", code)


def on_doctype_update() -> None:
    # A visible code repeats across facilities but is unique inside one warehouse.
    frappe.db.add_unique("SmartStock Location", ["warehouse", "location_code"])
