import frappe
from frappe.model.document import Document

from smartstock.pos_register import _APPEND


class SmartStockPOSEvent(Document):
    def validate(self):
        if not self.is_new() or self.flags.get("pos_append") is not _APPEND:
            frappe.throw("Only register commands may append POS events.")

    def on_trash(self):
        frappe.throw("POS events cannot be deleted.")
