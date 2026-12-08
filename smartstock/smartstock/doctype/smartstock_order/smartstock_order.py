import frappe
from frappe.model.document import Document


class SmartStockOrder(Document):
    def on_trash(self) -> None:
        frappe.throw("Orders are part of the audit trail and cannot be deleted.")


def on_doctype_update() -> None:
    frappe.db.add_unique("SmartStock Order", ["dedupe_key"])
