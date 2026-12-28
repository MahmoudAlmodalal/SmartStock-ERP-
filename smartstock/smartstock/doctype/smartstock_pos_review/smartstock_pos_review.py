import frappe
from frappe.model.document import Document

from smartstock.pos_register import _APPEND


class SmartStockPOSReview(Document):
    def validate(self):
        if not self.is_new() or self.flags.get("pos_review") is not _APPEND:
            frappe.throw("Only the independent register review can record a resolution.")

    def on_trash(self):
        frappe.throw("Register decisions cannot be deleted.")
