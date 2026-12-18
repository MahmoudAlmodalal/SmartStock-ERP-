from dataclasses import dataclass

import frappe
from frappe.model.document import Document

from smartstock.access import (
    RECEIVE_STOCK,
    AccessError,
    public_uuid,
    require_company_access,
)
from smartstock.posting import POSTING_ENTRY_TYPE, POSTING_USER


@dataclass(frozen=True, slots=True)
class CompanyProduct:
    product_id: str
    sku: str
    erpnext_item: str


@dataclass(frozen=True, slots=True)
class ReceivingAccess:
    actor: str
    posting_user: str
    company_id: str
    erpnext_company: str
    warehouse_id: str
    erpnext_warehouse: str
    product: CompanyProduct


def resolve_company_product(
    company_id: str, *, product_id: str | None = None, sku: str | None = None
) -> CompanyProduct:
    company = require_company_access(company_id)
    if (product_id is None) == (sku is None):
        raise AccessError("validation_error", 400, "Specify one product ID or SKU.")

    if sku is not None:
        canonical_sku = sku.strip().upper() if isinstance(sku, str) else ""
        if not 1 <= len(canonical_sku) <= 64:
            raise AccessError(
                "validation_error", 400, "Invalid SKU.", {"sku": "invalid"}
            )
        return _resolve_product(company.company_id, {"sku": canonical_sku})

    return _resolve_product(
        company.company_id, {"name": public_uuid(product_id, "product_id")}
    )


def receiving_warehouse_scope(company_id: str, warehouse_id: str):
    """Require current receiving capability and assignment for either a read or a write."""
    company = require_company_access(company_id)
    if RECEIVE_STOCK not in company.capabilities:
        raise AccessError(
            "permission_denied", 403, "Receiving is forbidden for this company."
        )

    warehouse_id = public_uuid(warehouse_id, "warehouse_id")
    warehouse = frappe.db.get_value(
        "SmartStock Warehouse",
        {"name": warehouse_id, "company": company.company_id},
        ["warehouse", "active"],
        as_dict=True,
    )
    if warehouse is None or not frappe.db.exists(
        "SmartStock Warehouse Assignment",
        {"membership": company.membership, "warehouse": warehouse_id},
    ):
        raise AccessError(
            "permission_denied", 403, "Receiving is forbidden for this warehouse."
        )
    return company, warehouse_id, warehouse


def authorize_receiving(
    company_id: str, warehouse_id: str, product_id: str
) -> ReceivingAccess:
    """Check the session actor and resolve ERPNext targets before any elevation."""
    company, warehouse_id, warehouse = receiving_warehouse_scope(company_id, warehouse_id)
    warehouse_disabled = frappe.db.get_value(
        "Warehouse",
        {"name": warehouse.warehouse, "company": company.erpnext_company},
        "disabled",
    )
    if not warehouse.active or warehouse_disabled != 0:
        raise AccessError(
            "validation_error",
            400,
            "The warehouse is unavailable.",
            {"warehouse_id": "unavailable"},
        )

    product = _resolve_product(
        company.company_id, {"name": public_uuid(product_id, "product_id")}
    )
    posting_user = frappe.db.get_value(
        "User", POSTING_USER, ["enabled", "api_key", "api_secret"], as_dict=True
    )
    if (
        posting_user is None
        or posting_user.enabled
        or posting_user.api_key
        or posting_user.api_secret
    ):
        raise RuntimeError("The SmartStock posting identity is unavailable.")

    return ReceivingAccess(
        actor=company.actor,
        posting_user=POSTING_USER,
        company_id=company.company_id,
        erpnext_company=company.erpnext_company,
        warehouse_id=warehouse_id,
        erpnext_warehouse=warehouse.warehouse,
        product=product,
    )


def _resolve_product(company_id: str, reference: dict[str, str]) -> CompanyProduct:
    product = frappe.db.get_value(
        "SmartStock Company Product",
        {"company": company_id, **reference},
        ["name", "sku", "item", "active"],
        as_dict=True,
    )
    sku = reference.get("sku")
    # MariaDB may match a different canonical SKU under an accent-insensitive collation.
    if product is None or (sku is not None and product.sku != sku):
        raise AccessError(
            "product_not_found",
            404,
            "The product was not found in the selected company.",
        )
    if not product.active or frappe.db.get_value("Item", product.item, "disabled") != 0:
        raise AccessError(
            "validation_error",
            400,
            "The product is unavailable.",
            {"sku" if sku is not None else "product_id": "unavailable"},
        )
    return CompanyProduct(
        product_id=product.name, sku=product.sku, erpnext_item=product.item
    )


def restrict_posting_identity(doc: Document, _method: str) -> None:
    if frappe.session.user == POSTING_USER and (
        doc.get("stock_entry_type") != POSTING_ENTRY_TYPE
        or doc.get("purpose") not in (None, "", POSTING_ENTRY_TYPE)
    ):
        frappe.throw(
            "The SmartStock posting identity can only create Material Receipts.",
            frappe.PermissionError,
        )
