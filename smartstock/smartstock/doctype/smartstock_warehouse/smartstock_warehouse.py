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
        if self.get("active") and (self.is_new() or not self.get_doc_before_save().active):
            from smartstock.subscriptions import require_warehouse_expansion

            require_warehouse_expansion()
