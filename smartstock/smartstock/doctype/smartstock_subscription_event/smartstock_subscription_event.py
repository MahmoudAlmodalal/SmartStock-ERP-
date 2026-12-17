import frappe
from frappe.model.document import Document

from smartstock.subscriptions import _APPEND


class SmartStockSubscriptionEvent(Document):
    def validate(self):
        if not self.is_new() or self.flags.get("subscription_append") is not _APPEND:
            frappe.throw("Subscription history can only be extended by an operator command.")

    def on_trash(self):
        frappe.throw("Subscription events cannot be deleted.")
