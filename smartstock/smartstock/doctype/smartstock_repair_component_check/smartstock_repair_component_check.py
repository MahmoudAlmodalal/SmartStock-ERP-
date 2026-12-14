import frappe
from frappe.model.document import Document


class SmartStockRepairComponentCheck(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Physical component checks are append-only.")
