import frappe
from frappe.model.document import Document


class SmartStockBlindCountBaseline(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Blind count baselines are append-only.")

    def on_trash(self):
        frappe.throw("Blind count baselines cannot be deleted.")
