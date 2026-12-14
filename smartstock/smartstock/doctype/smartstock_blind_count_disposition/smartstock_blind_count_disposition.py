import frappe
from frappe.model.document import Document


class SmartStockBlindCountDisposition(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Blind count rehearsal decisions are append-only.")

    def on_trash(self):
        frappe.throw("Blind count rehearsal decisions cannot be deleted.")
