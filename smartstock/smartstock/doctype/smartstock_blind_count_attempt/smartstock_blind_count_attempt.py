import frappe
from frappe.model.document import Document


class SmartStockBlindCountAttempt(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Blind count attempts are append-only.")

    def on_trash(self):
        frappe.throw("Blind count attempts cannot be deleted.")
