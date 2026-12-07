import frappe
from frappe.model.document import Document


class SmartStockCompanyProduct(Document):
    def validate(self) -> None:
        sku = (self.get("sku") or "").strip().upper()
        if not 1 <= len(sku) <= 64:
            frappe.throw(
                "SKU must contain 1 to 64 characters after trimming and uppercasing."
            )
        self.set("sku", sku)
        unit = (self.get("unit_code") or "").strip()
        if not 1 <= len(unit) <= 16:
            frappe.throw("Unit must contain 1 to 16 characters.")
        self.set("unit_code", unit)
        # The stock unit is fixed once a movement exists for the product.
        if (
            not self.is_new()
            and self.has_value_changed("unit_code")
            and frappe.db.exists("SmartStock Receipt", {"product": self.name})
        ):
            frappe.throw("The unit cannot change after the first stock movement.")


def on_doctype_update() -> None:
    collation = frappe.db.sql(
        """SELECT collation_name FROM information_schema.columns
           WHERE table_schema = DATABASE() AND table_name = 'tabSmartStock Company Product'
             AND column_name = 'sku'"""
    )
    # Canonical SKUs retain accents and distinguish composed and decomposed code points.
    if collation[0][0] != "utf8mb4_bin":
        frappe.db.sql_ddl(
            """ALTER TABLE `tabSmartStock Company Product`
               MODIFY COLUMN sku VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin"""
        )
    frappe.db.add_unique("SmartStock Company Product", ["company", "sku"])
