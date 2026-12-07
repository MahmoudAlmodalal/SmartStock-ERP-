import frappe
from frappe.model.document import Document


class SmartStockMembershipAudit(Document):
    def on_trash(self) -> None:
        frappe.throw("Membership audit records cannot be deleted.")
