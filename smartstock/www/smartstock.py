import frappe
from frappe.sessions import get_csrf_token


def get_context(context):
    # The page serves guests too. The app itself shows a sign-in notice on a 401.
    context.no_cache = 1
    context.sitename = frappe.local.site
    context.csrf_token = get_csrf_token() if frappe.session.user != "Guest" else ""
    return context
