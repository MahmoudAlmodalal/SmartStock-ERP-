import frappe
from frappe.model.document import Document

from smartstock.putaway_register import operation_key


class SmartStockPutaway(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw("Put-away records are append-only.")
        if self.operation_key != operation_key(self.company, self.operation_ref):
            frappe.throw("The company and operation reference must match the register key.")
        if type(self.quantity) is not int or self.quantity < 1 or self.incoming_hold == self.shelf:
            frappe.throw("Put-away requires positive whole units and a separate shelf.")

    def on_trash(self):
        frappe.throw("Put-away records cannot be deleted.")
