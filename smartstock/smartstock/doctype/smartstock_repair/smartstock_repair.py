import frappe
from frappe.model.document import Document

from smartstock.portal_references import next_reference, validate_reference


class SmartStockRepair(Document):
    def validate(self):
        validate_reference(self)

    def before_insert(self):
        self.portal_reference = next_reference(self.doctype, self.company, self.creation)


def on_doctype_update() -> None:
    frappe.db.add_unique("SmartStock Repair", ["company", "portal_reference"])
