"""Frappe identity and permission scope for SmartStock receiving."""

POSTING_USER = "posting@smartstock.example.com"
POSTING_ROLE = "SmartStock Stock Posting"
POSTING_ENTRY_TYPE = "Material Receipt"
BUNDLE = "Serial and Batch Bundle"


def ensure_bundle_permissions():
    """Permit the disabled posting identity to submit bundles for its authorized receipts."""
    import frappe
    from frappe.permissions import get_rights, setup_custom_perms

    if not frappe.db.exists("Role", POSTING_ROLE):
        return
    setup_custom_perms(BUNDLE)
    rule = {"parent": BUNDLE, "role": POSTING_ROLE, "permlevel": 0, "if_owner": 1}
    permissions = {field: int(field in ("read", "create", "write", "submit")) for field in get_rights(BUNDLE)}
    name = frappe.db.get_value("Custom DocPerm", rule, "name")
    if name:
        frappe.db.set_value("Custom DocPerm", name, permissions, update_modified=False)
    else:
        frappe.get_doc({"doctype": "Custom DocPerm", "parenttype": "DocType", "parentfield": "permissions",
                        **rule, **permissions}).insert(ignore_permissions=True)
    frappe.clear_cache(doctype=BUNDLE)


def restrict_bundle_identity(doc, _method):
    import frappe

    if frappe.session.user != POSTING_USER:
        return
    if (doc.type_of_transaction != "Inward" or doc.voucher_type != "Stock Entry"
            or frappe.db.get_value("Stock Entry", doc.voucher_no, "stock_entry_type") != POSTING_ENTRY_TYPE):
        frappe.throw("The SmartStock posting identity can only create bundles for Material Receipts.", frappe.PermissionError)
