import frappe
from frappe.model.document import Document

from smartstock.transfer_operations import _WRITE


class SmartStockTransfer(Document):
    def validate(self):
        if not self.is_new() or self.flags.get("transfer_command") is not _WRITE:
            frappe.throw("Use SmartStock transfer operations.")

    def on_trash(self):
        frappe.throw("Transfers are part of the audit trail.")
