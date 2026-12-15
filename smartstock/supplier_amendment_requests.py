"""Record a proposed price for outstanding supplier units without applying it."""

import re

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.catalog import PRODUCT
from smartstock.members import _record_audit
from smartstock.orders import _invalid
from smartstock.supplier_order_pricing import effective_unit_rate
from smartstock.suppliers import SUPPLIER_ORDER, SUPPLIER_PRICE_PROPOSAL_PROFILE, _agreed_rate, _locked_order, _price_agreement_currency, _received

PROPOSAL = "SmartStock Supplier Price Proposal"
PROPOSAL_PROFILE = SUPPLIER_PRICE_PROPOSAL_PROFILE


def _maker(company):
    access = require_company_access(public_uuid(company, "company_id"))
    if not {"manage_catalog", "manage_invoices"}.issubset(access.capabilities):
        raise AccessError("permission_denied", 403, "Only authorized purchasing staff can propose a price amendment.")
    return access


def _proposal_currency(access):
    profile = frappe.conf.get(PROPOSAL_PROFILE)
    currency = _price_agreement_currency(access)
    if not isinstance(profile, dict) or profile.get(access.company_id) is not True or not currency:
        raise AccessError("permission_denied", 403, "Supplier amendment proposals are not enabled for this company.")
    return currency


def _open_price(access, order, product_id, currency, *, for_update, expected_revision=None):
    if order.status not in {"draft", "partial"} or order.agreed_currency != currency:
        raise AccessError("stale_price_proposal", 409, "There is no current priced, outstanding order line to propose against.")
    lines = frappe.db.get_values("SmartStock Supplier Order Line", {"parent": order.name, "parenttype": SUPPLIER_ORDER, "product": product_id},
                                 ["name", "quantity", "agreed_unit_rate", "price_revision", "effective_unit_rate", "approved_price_proposal"],
                                 as_dict=True, for_update=for_update)
    if len(lines) != 1 or not frappe.db.exists(PRODUCT, {"name": product_id, "company": access.company_id}):
        raise AccessError("stale_price_proposal", 409, "The original priced order line could not be verified.")
    line = lines[0]
    open_units = int(line.quantity) - _received(order.name, for_update=for_update).get(product_id, 0)
    revision = int(line.price_revision or 1)
    if open_units < 1 or not line.agreed_unit_rate or revision < 1:
        raise AccessError("stale_price_proposal", 409, "There is no current priced, outstanding order line to propose against.")
    if expected_revision is not None and revision != expected_revision:
        raise AccessError("stale_price_proposal", 409, "The pricing revision changed. Reload the order before reviewing it.")
    return line.name, open_units, effective_unit_rate(access, order.name, product_id, line, currency, for_update=for_update), revision


def supplier_price_snapshot(company_id, order_id, product_id):
    """Read the latest proposal input; a later write still rechecks it under lock."""
    access = _maker(company_id)
    order_id = public_uuid(order_id, "order_id")
    product_id = public_uuid(product_id, "product_id")
    currency = _proposal_currency(access)
    order = frappe.db.get_value(SUPPLIER_ORDER, {"name": order_id, "company": access.company_id},
                               ["name", "status", "agreed_currency"], as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "The supplier order was not found in this company.")
    line_id, open_units, unit_rate, revision = _open_price(access, order, product_id, currency, for_update=False)
    pending = _pending_for_line(access, order_id, line_id, revision, open_units, for_update=False)
    return {"order_id": order_id, "product_id": product_id, "currency": currency, "open_units": open_units,
            "unit_rate": unit_rate, "price_revision": revision, **({"pending_proposal_id": pending} if pending else {})}


def _pending_for_line(access, order_id, line_id, revision, open_units, *, for_update):
    reference = frappe.db.get_value(PROPOSAL, {"company": access.company_id, "supplier_order": order_id,
                                    "order_line_id": line_id, "price_revision": revision, "open_units": open_units, "review_status": "pending"},
                                    "name", for_update=for_update)
    return reference if isinstance(reference, str) and reference else None


def _row(doc):
    return {"proposal_id": doc.name, "order_id": doc.supplier_order, "product_id": doc.product,
            "currency": doc.currency, "open_units": doc.open_units, "current_unit_rate": doc.old_unit_rate,
            "proposed_unit_rate": doc.new_unit_rate, "price_revision": doc.price_revision,
            "status": getattr(doc, "review_status", None) or "pending"}


def propose_outstanding_price(payload):
    """Persist a pending proposal using a verified locked company/order/line snapshot."""
    fields = {"company_id", "order_id", "product_id", "operation_reference", "expected_currency", "expected_price_revision",
              "expected_open_units", "expected_unit_rate", "proposed_unit_rate", "reason"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("proposal", "Provide the order, item, current price and quantity, proposed price and reason.")
    access = _maker(payload.get("company_id"))
    order_id = public_uuid(payload.get("order_id"), "order_id")
    product_id = public_uuid(payload.get("product_id"), "product_id")
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    open_expected, currency_expected = payload["expected_open_units"], payload["expected_currency"]
    revision_expected = payload["expected_price_revision"]
    if type(open_expected) is not int or not 1 <= open_expected <= 1_000_000:
        raise _invalid("expected_open_units", "Enter the current whole number of outstanding units.")
    if not isinstance(currency_expected, str) or re.fullmatch(r"[A-Z]{3}", currency_expected) is None:
        raise _invalid("expected_currency", "Enter the saved company currency.")
    if type(revision_expected) is not int or revision_expected < 1:
        raise _invalid("expected_price_revision", "Choose the current pricing revision.")
    prior_price, proposed_price = _agreed_rate(payload["expected_unit_rate"]), _agreed_rate(payload["proposed_unit_rate"])
    if prior_price == proposed_price:
        raise _invalid("proposed_unit_rate", "Use a different unit price for an amendment proposal.")
    reason = payload["reason"]
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 280:
        raise _invalid("reason", "Give a reason of 1 to 280 characters.")
    reason = reason.strip()

    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, order_id)
    existing = frappe.db.get_value(PROPOSAL, {"company": access.company_id, "operation_reference": reference},
                                   ["name", "supplier_order", "product", "open_units", "currency", "old_unit_rate",
                                    "new_unit_rate", "reason", "proposed_by", "price_revision", "review_status"], as_dict=True, for_update=True)
    if existing:
        if ((existing.supplier_order, existing.product, existing.open_units, existing.currency, existing.old_unit_rate,
             existing.new_unit_rate, existing.reason, existing.proposed_by, existing.price_revision)
            != (order_id, product_id, open_expected, currency_expected, prior_price, proposed_price, reason, access.actor, revision_expected)):
            raise AccessError("idempotency_conflict", 409, "This amendment reference was already used for another proposal.")
        return _row(existing)

    currency = _proposal_currency(access)
    line_id, open_units, price, revision = _open_price(access, order, product_id, currency, for_update=True, expected_revision=revision_expected)
    if (open_units, revision, price, currency) != (open_expected, revision_expected, prior_price, currency_expected):
        raise AccessError("stale_price_proposal", 409, "The outstanding quantity or original price changed. Reload the order before proposing a change.")
    if _pending_for_line(access, order_id, line_id, revision, open_units, for_update=True):
        raise AccessError("supplier_price_proposal_exists", 409, "A pending proposal already exists for this exact outstanding quantity and revision.")

    doc = frappe.get_doc({"doctype": PROPOSAL, "company": access.company_id, "supplier_order": order_id,
                          "order_line_id": line_id, "product": product_id, "currency": currency, "operation_reference": reference,
                          "open_units": open_units, "old_unit_rate": prior_price, "new_unit_rate": proposed_price,
                          "reason": reason, "proposed_by": access.actor, "price_revision": revision, "review_status": "pending"}).insert(ignore_permissions=True)
    _record_audit(access.company_id, access.membership, f"supplier order {order_id}", access.actor,
                  "supplier_price_proposed", {"unit_rate": prior_price}, {"proposal_id": doc.name, "proposed_unit_rate": proposed_price,
                    "currency": currency, "open_units": open_units, "reason": reason, "price_revision": doc.price_revision})
    return _row(doc)
