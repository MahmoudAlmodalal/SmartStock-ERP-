import frappe
from frappe.model.document import Document


class SmartStockReceipt(Document):
    def on_trash(self) -> None:
        frappe.throw(
            "Receipt records are part of the audit trail and cannot be deleted."
        )


def on_doctype_update() -> None:
    frappe.db.add_unique("SmartStock Receipt", ["company", "operation_ref"])
