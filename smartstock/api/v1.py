import frappe

from smartstock.access import AccessError, CompanyContext, get_context


@frappe.whitelist(allow_guest=True, methods=["GET"])
def context(company_id: str | None = None) -> CompanyContext | None:
    try:
        return get_context(company_id)
    except AccessError as error:
        frappe.response["http_status_code"] = error.status
        frappe.response["error"] = {"code": error.code, "message": str(error)}
        if error.fields is not None:
            frappe.response["error"]["fields"] = error.fields
