"""Non-interactive ERPNext identity for work order exceptions and inspected returns."""

from contextlib import contextmanager

import frappe

USER = "assembly-posting@smartstock.example.com"
ROLE = "SmartStock Assembly Posting"
RIGHTS = {
    "Item": {"read"},  # ERPNext checks this when recalculating available stock.
    "Stock Entry": {"read", "create", "write", "submit"},
    "Serial and Batch Bundle": {"read", "create", "write", "submit"},
    "Stock Reservation Entry": {"read", "create", "write", "submit", "cancel"},
}


def provision():
    from frappe.permissions import get_rights, setup_custom_perms
    from frappe.utils.password import remove_encrypted_password

    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 0}).insert()
    if not frappe.db.exists("User", USER):
        frappe.get_doc({"doctype": "User", "email": USER, "first_name": "Assembly Posting",
                        "enabled": 0, "send_welcome_email": 0, "user_type": "Website User",
                        "roles": [{"role": ROLE}]}).insert()
        remove_encrypted_password("User", USER)
    check_identity()
    for doctype, allowed in RIGHTS.items():
        setup_custom_perms(doctype)
        rule = {"parent": doctype, "role": ROLE, "permlevel": 0,
                "if_owner": int(doctype in ("Stock Entry", "Serial and Batch Bundle"))}
        permissions = {right: int(right in allowed) for right in get_rights(doctype)}
        name = frappe.db.get_value("Custom DocPerm", rule, "name")
        if name:
            frappe.db.set_value("Custom DocPerm", name, permissions, update_modified=False)
        else:
            frappe.get_doc({"doctype": "Custom DocPerm", "parenttype": "DocType",
                            "parentfield": "permissions", **rule, **permissions}).insert()
        frappe.clear_cache(doctype=doctype)


def check_identity():
    from frappe.permissions import get_roles
    from frappe.utils.password import has_password

    account = frappe.db.get_value("User", USER, ["enabled", "api_key", "api_secret"], as_dict=True)
    if (not account or account.enabled or account.api_key or account.api_secret
            or has_password(USER) or get_roles(USER, with_standard=False) != [ROLE]):
        raise RuntimeError("The assembly posting identity is unavailable.")


@contextmanager
def posting(wo):
    check_identity()
    user, sid, data, form = frappe.session.user, frappe.session.sid, frappe.session.data, frappe.local.form_dict
    frappe.set_user(USER)
    try:
        frappe.flags.assembly_work_order = wo
        yield
    finally:
        frappe.flags.pop("assembly_work_order", None)
        frappe.set_user(user)
        frappe.session.sid, frappe.session.data, frappe.local.form_dict = sid, data, form


def restrict(doc, _method):
    if frappe.session.user != USER:
        return
    wo = frappe.flags.assembly_work_order
    if not wo or doc.company != wo.company:
        frappe.throw("Expected an authorized assembly.", frappe.PermissionError)
    if doc.doctype == "Stock Reservation Entry":
        if doc.voucher_type != "Work Order" or doc.voucher_no != wo.name or doc.warehouse != wo.wip_warehouse:
            frappe.throw("Expected an assembly reservation.", frappe.PermissionError)
    elif doc.doctype == "Stock Entry":
        if (doc.stock_entry_type != "Material Transfer" or doc.purpose not in (None, "", "Material Transfer")
                or any(wo.wip_warehouse not in (row.s_warehouse, row.t_warehouse) for row in doc.items)):
            frappe.throw("Expected an assembly transfer.", frappe.PermissionError)
    elif doc.voucher_type != "Stock Entry" or not frappe.db.exists(
        "Stock Entry", {"name": doc.voucher_no, "owner": USER, "company": wo.company, "stock_entry_type": "Material Transfer"}
    ):
        frappe.throw("Expected an assembly transfer bundle.", frappe.PermissionError)
