import frappe
from frappe.model.document import Document

from smartstock.portal_references import next_reference, validate_reference


class SmartStockOrder(Document):
    def validate(self):
        validate_reference(self)

    def before_insert(self):
        self.portal_reference = next_reference(self.doctype, self.company, self.creation)

    def on_trash(self) -> None:
        frappe.throw("Orders are part of the audit trail and cannot be deleted.")


def on_doctype_update() -> None:
    frappe.db.add_unique("SmartStock Order", ["dedupe_key"])
    frappe.db.add_unique("SmartStock Order", ["company", "portal_reference"])
