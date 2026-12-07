import frappe
from frappe.model.document import Document


class SmartStockInvitation(Document):
    def on_trash(self) -> None:
        frappe.throw("Invitations are part of the audit trail and cannot be deleted.")


def on_doctype_update() -> None:
    frappe.db.add_unique("SmartStock Invitation", ["token_hash"])
