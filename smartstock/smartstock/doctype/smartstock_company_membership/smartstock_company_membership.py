import frappe
from frappe.model.document import Document


class SmartStockCompanyMembership(Document):
    pass


def on_doctype_update() -> None:
    frappe.db.add_unique("SmartStock Company Membership", ["company", "user"])
