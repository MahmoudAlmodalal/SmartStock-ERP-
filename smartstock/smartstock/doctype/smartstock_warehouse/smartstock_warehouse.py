import frappe
from frappe.model.document import Document


class SmartStockWarehouse(Document):
    def validate(self) -> None:
        company = frappe.db.get_value(
            "SmartStock Company", self.get("company"), "company"
        )
        if company != frappe.db.get_value(
            "Warehouse", self.get("warehouse"), "company"
        ):
            frappe.throw("Warehouse must belong to the selected company.")
