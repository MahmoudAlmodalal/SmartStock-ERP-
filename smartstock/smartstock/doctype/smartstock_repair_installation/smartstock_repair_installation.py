import frappe
from frappe.model.document import Document


class SmartStockRepairInstallation(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Repair installation evidence is append-only.")
