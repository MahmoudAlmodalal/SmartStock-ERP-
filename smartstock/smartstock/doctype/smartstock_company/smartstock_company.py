import frappe
from frappe.model.document import Document


class SmartStockCompany(Document):
    def before_insert(self):
        if self.commerce_settings or not self.company:
            return
        country, base = frappe.db.get_value("Company", self.company, ["country", "default_currency"])
        if country and frappe.db.get_value("Country", country, "code") in ("ps", "PS"):
            self.commerce_settings = frappe.as_json({
                "country": "PS", "currencies": list(dict.fromkeys([base, "ILS", "USD", "EUR"])),
                "sales_currency": "ILS", "purchase_currency": "USD", "provider": "generic",
            })
