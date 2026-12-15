"""Resolve an order line's effective receipt price from immutable approval evidence."""

import frappe

from smartstock.access import AccessError

SUPPLIER_PRICE_PROPOSAL = "SmartStock Supplier Price Proposal"
APPROVED_PRICE_PROFILE = "smartstock_supplier_price_approval"


def effective_unit_rate(access, order_id, product_id, line, currency, *, for_update):
    from smartstock.suppliers import _agreed_rate

    def unverified():
        return AccessError("receipt_agreement_mismatch", 409, "The approved price revision could not be verified.")

    revision = int(line.price_revision or 1)
    accepted = getattr(line, "approved_price_proposal", None)
    amended_rate = getattr(line, "effective_unit_rate", None)
    if revision == 1 and not accepted and not amended_rate:
        return _agreed_rate(line.agreed_unit_rate)
    if revision < 2 or not accepted or not amended_rate or not line.agreed_unit_rate:
        raise unverified()
    approval = frappe.db.get_value(SUPPLIER_PRICE_PROPOSAL, {"name": accepted, "company": access.company_id,
                                   "supplier_order": order_id, "product": product_id, "order_line_id": line.name},
                                  ["review_status", "currency", "new_unit_rate", "price_revision", "approved_revision",
                                   "proposed_by", "reviewed_by", "reviewed_at", "review_reason"],
                                  as_dict=True, for_update=for_update)
    if (not approval or approval.review_status != "approved" or approval.currency != currency
        or int(approval.approved_revision or 0) != revision or int(approval.price_revision or 0) != revision - 1
        or approval.new_unit_rate != amended_rate or not approval.proposed_by or not approval.reviewed_by
        or approval.proposed_by.casefold() == approval.reviewed_by.casefold() or not approval.reviewed_at or not approval.review_reason):
        raise unverified()
    return _agreed_rate(amended_rate)
