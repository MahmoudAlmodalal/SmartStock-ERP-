from dataclasses import dataclass
from typing import NotRequired, TypedDict
from urllib.parse import unquote
from uuid import UUID

import frappe

from smartstock.approval_policy import READ_CAPABILITIES, READ_ONLY_ROLES, ROLE_CAPABILITIES
from smartstock.blind_count_profiles import REVIEWER_ROLES, workspace_enabled

COMPANY = "SmartStock Company"
MEMBERSHIP = "SmartStock Company Membership"
RECEIVE_STOCK = "receive_stock"
FULFILLMENT_GRANTS = ("pick_orders", "dispatch_orders")


class AccessError(Exception):
    def __init__(
        self, code: str, status: int, message: str, fields: dict[str, str] | None = None
    ):
        super().__init__(message)
        self.code = code
        self.status = status
        self.fields = fields


class ContextUser(TypedDict):
    login: str
    name: str


class ContextCompany(TypedDict):
    company_id: str
    name: str
    role: str


class CompanyContext(TypedDict):
    user: ContextUser
    site_timezone: NotRequired[str]
    companies: list[ContextCompany]
    company_id: NotRequired[str]
    capabilities: NotRequired[tuple[str, ...]]
    dashboard_view: NotRequired[str]
    sales_billing_required: NotRequired[bool]
    blind_count_workspace: NotRequired[bool]
    blind_count_review: NotRequired[bool]
    pos_enabled: NotRequired[bool]
    stock_document_export: NotRequired[bool]
    putaway_warehouses: NotRequired[list[str]]
    interwarehouse_transfers: NotRequired[bool]
    assigned_pick_preview: NotRequired[bool]
    assigned_pick_reference_issuance: NotRequired[bool]
    supplier_price_review: NotRequired[bool]
    receivables_rehearsal: NotRequired[bool]
    payables_cutoff_rehearsal: NotRequired[bool]
    profitability_rehearsal_order_id: NotRequired[str]
    order_fulfillment_rehearsal: NotRequired[bool]


@dataclass(frozen=True, slots=True)
class CompanyAccess:
    actor: str
    company_id: str
    erpnext_company: str
    membership: str
    capabilities: tuple[str, ...]
    role: str = ""

    @property
    def can_view_profit(self) -> bool:
        return self.role in ("Owner", "Administrator")


def public_uuid(value: object, field: str) -> str:
    if isinstance(value, str):
        try:
            return str(UUID(value))
        except ValueError:
            pass
    raise AccessError(
        "validation_error", 400, "Invalid request.", {field: "Expected a UUID."}
    )


def _active_actor() -> ContextUser:
    request = getattr(frappe.local, "request", None)
    session = getattr(frappe.local, "session_obj", None)
    # Frappe can set the active user from API credentials without a browser session.
    if (
        request is None
        or session is None
        or session.user == "Guest"
        or session.user != frappe.session.user
        or session.sid != frappe.session.sid
        or session.sid != unquote(request.cookies.get("sid", ""))
    ):
        raise AccessError("authentication_required", 401, "Sign in to continue.")

    user = frappe.db.get_value(
        "User",
        {"name": session.user, "enabled": 1},
        ["name", "full_name"],
        as_dict=True,
    )
    if user is None:
        raise AccessError("authentication_required", 401, "Sign in to continue.")
    return {"login": user.name, "name": user.full_name or user.name}


def _require_company_access(actor: str, company_id: str, *, for_update: bool = False) -> CompanyAccess:
    company_id = public_uuid(company_id, "company_id")
    membership = frappe.db.get_value(
        MEMBERSHIP,
        {"user": actor, "company": company_id, "active": 1},
        ["name", "role", "can_receive", "configure_pc", "assemble_pc", *FULFILLMENT_GRANTS],
        as_dict=True,
        for_update=for_update,
    )
    if membership is None or membership.role not in ROLE_CAPABILITIES:
        raise AccessError("permission_denied", 403, "Company access denied.")

    company = frappe.db.get_value(
        COMPANY, company_id, ["company", "active"], as_dict=True, for_update=for_update
    )
    if company is None or company.active != 1:
        raise AccessError("company_inactive", 403, "The selected company is inactive.")

    capabilities = ROLE_CAPABILITIES[membership.role]
    # Grant flags add operational capabilities, except for read-only roles
    # (Viewer/Auditor), which must never pick them up. Re-reading the active
    # membership on every request makes revocation effective immediately.
    if membership.role not in ("Administrator", *READ_ONLY_ROLES):
        capabilities += tuple(k for k in ("configure_pc", "assemble_pc") if membership.get(k))
        capabilities += tuple(k for k in FULFILLMENT_GRANTS if membership.get(k) == 1)
    if membership.can_receive == 1 and membership.role not in READ_ONLY_ROLES:
        capabilities += (RECEIVE_STOCK,)
    capabilities = tuple(dict.fromkeys(capabilities))
    return CompanyAccess(
        actor=actor,
        company_id=company_id,
        erpnext_company=company.company,
        membership=membership.name,
        role=membership.role,
        capabilities=capabilities,
    )


def require_company_access(company_id: str) -> CompanyAccess:
    return _require_company_access(_active_actor()["login"], company_id)


def get_context(company_id: str | None) -> CompanyContext:
    user = _active_actor()
    selection = (
        _require_company_access(user["login"], company_id)
        if company_id is not None
        else None
    )
    membership = frappe.qb.DocType(MEMBERSHIP)
    company = frappe.qb.DocType(COMPANY)
    rows = (
        frappe.qb.from_(membership)
        .join(company)
        .on(membership.company == company.name)
        .select(
            company.name.as_("company_id"), company.company.as_("name"), membership.role
        )
        .where(
            (membership.user == user["login"])
            & (membership.active == 1)
            & (company.active == 1)
        )
        .orderby(company.company, company.name)
        .run(as_dict=True)
    )
    context: CompanyContext = {
        "user": user,
        "companies": [
            {"company_id": row.company_id, "name": row.name, "role": row.role}
            for row in rows
            if row.role in ROLE_CAPABILITIES
        ],
    }
    if selection is not None:
        context["site_timezone"] = frappe.utils.get_system_timezone()
        saved = frappe.db.get_value(MEMBERSHIP, selection.membership, "dashboard_view")
        if saved in dashboard_views(selection):
            context["dashboard_view"] = saved
        context["company_id"] = selection.company_id
        context["capabilities"] = selection.capabilities
        role = next((c["role"] for c in context["companies"] if c["company_id"] == selection.company_id), "")
        from smartstock.assigned_pick_preview import enabled as assigned_pick_preview_enabled
        from smartstock.assigned_pick_reference import issuance_enabled
        if assigned_pick_preview_enabled(selection.company_id, role):
            context["assigned_pick_preview"] = True
        if issuance_enabled(selection):
            context["assigned_pick_reference_issuance"] = True
        context["blind_count_workspace"] = workspace_enabled(selection.company_id, role)
        context["blind_count_review"] = context["blind_count_workspace"] and role in REVIEWER_ROLES
        if RECEIVE_STOCK in selection.capabilities and frappe.conf.get("smartstock_putaway_holds"):
            from smartstock.putaway_operator import enabled_warehouses

            warehouses = enabled_warehouses(selection.company_id)
            if warehouses:
                context["putaway_warehouses"] = warehouses
        if frappe.conf.get("smartstock_pos_registers"):
            from smartstock.pos_register import enabled_for

            if enabled_for(selection):
                context["pos_enabled"] = True
        if frappe.conf.get("smartstock_export_grant_users"):
            from smartstock.stock_report import document_export_enabled

            if document_export_enabled(selection):
                context["stock_document_export"] = True
        if frappe.conf.get("smartstock_interwarehouse"):
            from smartstock.transfer_operations import enabled

            if enabled(selection):
                context["interwarehouse_transfers"] = True
        if "review_supplier_price_proposals" in selection.capabilities:
            from smartstock.supplier_amendment_reviews import supplier_reviews_enabled

            if supplier_reviews_enabled(selection):
                context["supplier_price_review"] = True
        if "manage_orders" in selection.capabilities:
            from smartstock.picking import _fulfillment_rehearsal_enabled

            if _fulfillment_rehearsal_enabled(selection.company_id, getattr(frappe.local, "site", None)):
                context["order_fulfillment_rehearsal"] = True
        if "manage_invoices" in selection.capabilities:
            from smartstock.operations_report import (
                _payables_cutoff_rehearsal_enabled, _profitability_rehearsal_order_id, _receivables_rehearsal_enabled,
            )

            site = getattr(frappe.local, "site", None)
            if _receivables_rehearsal_enabled(selection.company_id, site):
                context["receivables_rehearsal"] = True
            if _payables_cutoff_rehearsal_enabled(selection.company_id, site):
                context["payables_cutoff_rehearsal"] = True
            profitability_order = _profitability_rehearsal_order_id(selection.company_id, site)
            if profitability_order:
                context["profitability_rehearsal_order_id"] = profitability_order
        from smartstock.commerce import settings
        context["sales_billing_required"] = not settings(selection)["tax_template"] and (
            selection.company_id in (frappe.conf.get("smartstock_sales_billing") or {})
            or selection.company_id in (frappe.conf.get("smartstock_datev") or {})
        )
    return context


def dashboard_views(access: CompanyAccess) -> set[str]:
    views = {"overview", "inventory"}
    if "manage_orders" in access.capabilities:
        views.add("sales")
    if "manage_invoices" in access.capabilities:
        views.add("finance")
    return views


def save_dashboard_view(company_id: str, view: str) -> dict[str, str]:
    access = require_company_access(company_id)
    if not isinstance(view, str) or view not in dashboard_views(access):
        raise AccessError("permission_denied", 403, "Dashboard view is unavailable.")
    frappe.db.set_value(MEMBERSHIP, access.membership, "dashboard_view", view, update_modified=False)
    return {"dashboard_view": view}
