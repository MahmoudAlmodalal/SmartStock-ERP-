"""Independently approve an already recorded price proposal on outstanding units only."""

import re
from decimal import Decimal

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.orders import _invalid
from smartstock.supplier_amendment_requests import PROPOSAL, PROPOSAL_PROFILE, _open_price
from smartstock.supplier_order_pricing import APPROVED_PRICE_PROFILE
from smartstock.supplier_price_amendment import AmendmentError, OpenPrice, PriceProposal, approve_outstanding_price
from smartstock.suppliers import SUPPLIER_ORDER, _agreed_rate, _locked_order


def supplier_reviews_enabled(access):
    if "review_supplier_price_proposals" not in access.capabilities:
        return False
    return all(isinstance(profile, dict) and profile.get(access.company_id) is True
               for profile in (frappe.conf.get(PROPOSAL_PROFILE), frappe.conf.get(APPROVED_PRICE_PROFILE)))


def _reviewer(company_id):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "review_supplier_price_proposals" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Only an authorized reviewer can review supplier price proposals.")
    return access


def _read_proposal(access, proposal_id, *, for_update):
    proposal = frappe.db.get_value(PROPOSAL, {"name": proposal_id, "company": access.company_id},
                                    ["supplier_order", "order_line_id", "product", "currency", "open_units", "old_unit_rate",
                                     "new_unit_rate", "price_revision", "reason", "proposed_by", "review_status", "reviewed_by",
                                     "review_reason", "approved_revision"], as_dict=True, for_update=for_update)
    if not proposal:
        raise AccessError("price_proposal_not_found", 404, "The price proposal was not found in this company.")
    return proposal


def _validate_review(access, order, proposal, *, for_update):
    currency = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    if not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None or proposal.currency != currency:
        raise AccessError("stale_price_proposal", 409, "The original currency could not be verified.")
    if not order or proposal.review_status not in (None, "", "pending"):
        raise AccessError("stale_price_proposal", 409, "This price proposal is no longer pending.")
    previous_revision = int(proposal.price_revision)
    line_id, open_units, rate, revision = _open_price(access, order, proposal.product, currency, for_update=for_update, expected_revision=previous_revision)
    current = OpenPrice(line_id, revision, currency, open_units, Decimal(rate))
    expected = OpenPrice(proposal.order_line_id, previous_revision, proposal.currency, int(proposal.open_units), Decimal(_agreed_rate(proposal.old_unit_rate)))
    reviewed = PriceProposal(expected, Decimal(_agreed_rate(proposal.new_unit_rate)), proposal.proposed_by, proposal.reason)
    try:
        approval = approve_outstanding_price(current, reviewed, reviewer=access.actor)
    except AmendmentError as error:
        raise AccessError(error.code, 403 if error.code == "independent_approval_required" else 409, str(error)) from error
    return approval


def supplier_price_review(company_id, proposal_id):
    """Read one scoped immutable proposal and whether it is still eligible."""
    access = _reviewer(company_id)
    proposal_id = public_uuid(proposal_id, "proposal_id")
    if not supplier_reviews_enabled(access):
        raise AccessError("permission_denied", 403, "Price-amendment review is not enabled for this company.")
    proposal = _read_proposal(access, proposal_id, for_update=False)
    state = "approved" if proposal.review_status == "approved" else "pending"
    if state == "pending":
        try:
            order = frappe.db.get_value(SUPPLIER_ORDER, {"name": proposal.supplier_order, "company": access.company_id},
                                       ["name", "status", "agreed_currency"], as_dict=True)
            _validate_review(access, order, proposal, for_update=False)
        except AccessError:
            state = "unavailable"
    return {"proposal_id": proposal_id, "order_id": proposal.supplier_order, "product_id": proposal.product,
            "sku": frappe.db.get_value("SmartStock Company Product", {"name": proposal.product, "company": access.company_id}, "sku"),
            "currency": proposal.currency, "open_units": proposal.open_units, "current_unit_rate": proposal.old_unit_rate,
            "proposed_unit_rate": proposal.new_unit_rate, "reason": proposal.reason, "proposed_by": proposal.proposed_by,
            "price_revision": proposal.price_revision, "state": state}


def approve_supplier_proposal(payload):
    """Change the effective future-receipt rate, not the original agreement or stock ledger."""
    if not isinstance(payload, dict) or set(payload) != {"company_id", "proposal_id", "review_reason"}:
        raise _invalid("proposal", "Choose an existing proposal and enter a review reason.")
    access = _reviewer(payload.get("company_id"))
    proposal_id = public_uuid(payload.get("proposal_id"), "proposal_id")
    reason = payload["review_reason"]
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 280:
        raise _invalid("review_reason", "Give a review reason of 1 to 280 characters.")
    reason = reason.strip()

    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    proposal = _read_proposal(access, proposal_id, for_update=True)
    if not proposal.proposed_by or proposal.proposed_by.casefold() == access.actor.casefold():
        raise AccessError("independent_approval_required", 403, "A different authorized person must approve the price proposal.")
    if proposal.review_status == "approved":
        if (proposal.reviewed_by, proposal.review_reason) != (access.actor, reason):
            raise AccessError("idempotency_conflict", 409, "A review already exists for this price proposal.")
        return {"proposal_id": proposal_id, "status": "approved", "price_revision": proposal.approved_revision}

    if not supplier_reviews_enabled(access):
        raise AccessError("permission_denied", 403, "Price-amendment approval is not enabled for this company.")
    order = _locked_order(access.company_id, proposal.supplier_order)
    approval = _validate_review(access, order, proposal, for_update=True)
    new_rate = format(approval.amended.unit_rate.normalize(), "f")
    new_revision = approval.amended.revision
    frappe.db.set_value(PROPOSAL, proposal_id, {"review_status": "approved", "reviewed_by": access.actor,
                        "review_reason": reason, "reviewed_at": frappe.utils.now_datetime(), "approved_revision": new_revision})
    frappe.db.set_value("SmartStock Supplier Order Line", approval.amended.order_line_id, {"effective_unit_rate": new_rate,
                        "approved_price_proposal": proposal_id, "price_revision": new_revision})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor,
                  "supplier_price_approved", {"unit_rate": format(approval.original.unit_rate.normalize(), "f"),
                                              "price_revision": approval.original.revision},
                  {"proposal_id": proposal_id, "new_unit_rate": new_rate, "price_revision": new_revision, "reason": reason,
                   "currency": approval.original.currency, "open_units": approval.original.open_units})
    return {"proposal_id": proposal_id, "status": "approved", "price_revision": new_revision}
