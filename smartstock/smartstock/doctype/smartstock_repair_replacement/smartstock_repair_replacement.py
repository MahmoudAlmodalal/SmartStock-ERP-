import frappe
from frappe.model.document import Document


class SmartStockRepairReplacement(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Repair replacement evidence is append-only.")
