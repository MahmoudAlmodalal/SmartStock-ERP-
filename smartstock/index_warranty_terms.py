"""Index exact company, sale and serial lookups on existing installations."""
import frappe


def execute():
    frappe.db.add_index("SmartStock Membership Audit", ["company", "action", "membership", "target_user"],
                        "smartstock_warranty_lookup")
