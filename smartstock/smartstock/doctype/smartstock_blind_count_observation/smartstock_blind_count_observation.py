import frappe
from frappe.model.document import Document


class SmartStockBlindCountObservation(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Blind count observations are append-only.")

    def on_trash(self):
        frappe.throw("Blind count observations cannot be deleted.")
