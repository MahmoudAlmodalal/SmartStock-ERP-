import frappe
from frappe.model.document import Document


class SmartStockWarehouseAssignment(Document):
    def validate(self) -> None:
        company = frappe.db.get_value(
            "SmartStock Company Membership", self.get("membership"), "company"
        )
        if company != frappe.db.get_value(
            "SmartStock Warehouse", self.get("warehouse"), "company"
        ):
            frappe.throw("Warehouse assignment must belong to the member's company.")


def on_doctype_update() -> None:
    frappe.db.add_unique("SmartStock Warehouse Assignment", ["membership", "warehouse"])
