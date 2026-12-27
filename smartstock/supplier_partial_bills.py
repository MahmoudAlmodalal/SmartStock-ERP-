"""Default-off, disposable-site rehearsal for the first bill on an open order."""

from decimal import Decimal, InvalidOperation
import re
from types import SimpleNamespace
from uuid import uuid4

import frappe

from smartstock import payables
from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.orders import _invalid
from smartstock.supplier_bill_matching import (BillMatchError, BillSelection, ReceiptLotLine,
                                               match_bill_lines, require_same_partial_bill_review,
                                               supplier_bill_reference_key, supplier_bill_request_fingerprint)
from smartstock.supplier_bill_reconciliation import (InvoiceLotLink, PostedLotEvidence, SubmittedInvoiceLine,
                                                       match_after_reconciliation, verified_billed_quantities)

DOCTYPE = "SmartStock Supplier Partial Bill"
PROFILE = "smartstock_partial_supplier_bill_rehearsal"


def _unverified():
    return AccessError("invoice_reconciliation_pending", 409, "The complete native invoice and receipt history could not be verified.")


BROWSER_REVIEW_PROFILE = "smartstock_partial_bill_browser_review"
BROWSER_NATIVE_PREVIEW_PROFILE = "smartstock_partial_bill_browser_native_preview"
BROWSER_NATIVE_PREVIEW_SITE = "fixture-partial-bill-preview-ci-a.smartstock.localhost"


def _disposable_site():
    return bool(re.fullmatch(r"fixture-[a-z0-9-]+-a\.smartstock\.localhost", frappe.local.site))


def browser_review_enabled(access):
    profile = frappe.conf.get(PROFILE)
    browser = frappe.conf.get(BROWSER_REVIEW_PROFILE)
    return ("manage_invoices" in access.capabilities and access.erpnext_company == "Fixture Company A"
            and isinstance(profile, dict) and profile.get(access.company_id) is True
            and isinstance(browser, dict) and browser.get(access.company_id) is True and _disposable_site())


def browser_native_preview_enabled(access):
    profile = frappe.conf.get(BROWSER_NATIVE_PREVIEW_PROFILE)
    return (frappe.local.site == BROWSER_NATIVE_PREVIEW_SITE and browser_review_enabled(access)
            and isinstance(profile, dict) and profile.get(access.company_id) is True)


def _fixture_access(company_id, *, browser_read=False):
    if not _disposable_site() or not (browser_read or frappe.in_test):
        raise AccessError("permission_denied", 403, "Partial supplier billing requires a disposable fixture.")
    access = require_company_access(public_uuid(company_id, "company_id"))
    if browser_read and not browser_review_enabled(access):
        raise AccessError("permission_denied", 403, "Partial bill review is not enabled for this fixture member.")
    enabled = frappe.conf.get(PROFILE)
    if (access.erpnext_company != "Fixture Company A" or "manage_invoices" not in access.capabilities
        or not isinstance(enabled, dict) or enabled.get(access.company_id) is not True):
        raise AccessError("permission_denied", 403, "Partial billing is not enabled for this fixture member.")
    return access


def _supplier_and_currency(access, order):
    profile = payables.profile(access.company_id) or {}
    supplier = (profile.get("suppliers") or {}).get(order.supplier)
    currency = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    if (not supplier or not currency
        or not frappe.db.exists("Supplier", {"name": supplier, "disabled": 0})):
        raise _unverified()
    return supplier, currency


def _read_history(access, order, supplier, currency, source_rows, *, for_update=True):
    claims = frappe.db.get_values(DOCTYPE, {"company": access.company_id, "supplier_order": order.name},
                                  ["name", "native_supplier", "reference", "reference_key", "request_fingerprint",
                                   "purchase_invoice", "currency", "amount"], as_dict=True, for_update=for_update)
    native_ids = frappe.db.get_values("Purchase Invoice", {
        "company": access.erpnext_company, "remarks": f"SmartStock supplier order {order.name}",
    }, "name", as_dict=True, for_update=for_update)
    invoice_ids = [row.purchase_invoice for row in claims]
    if len(invoice_ids) != len(set(invoice_ids)) or {row.name for row in native_ids} != set(invoice_ids):
        raise _unverified()

    lots = {row["receipt_line_id"]: row for row in source_rows}
    if len(lots) != len(source_rows):
        raise _unverified()
    claimed_invoices = {}
    invoice_lines = []
    for claim in claims:
        if not claim.purchase_invoice or claim.native_supplier != supplier or claim.currency != currency:
            raise _unverified()
        head = frappe.db.get_value("Purchase Invoice", claim.purchase_invoice,
                                   ["company", "supplier", "currency", "docstatus", "is_return", "update_stock",
                                    "bill_no", "grand_total"], as_dict=True, for_update=for_update)
        if (not head or head.company != access.erpnext_company or head.supplier != supplier or head.currency != currency
            or head.docstatus != 1 or head.is_return or head.update_stock or head.bill_no != claim.reference
            or frappe.db.exists("Purchase Invoice", {"company": access.erpnext_company, "return_against": claim.purchase_invoice,
                                                     "is_return": 1, "docstatus": 1})):
            raise _unverified()
        try:
            if (Decimal(str(head.grand_total)).quantize(payables.CENT) != Decimal(claim.amount)
                or claim.reference_key != supplier_bill_reference_key(access.company_id, supplier, claim.reference)):
                raise _unverified()
        except (InvalidOperation, ValueError):
            raise _unverified() from None
        claimed_invoices[claim.purchase_invoice] = claim
        items = frappe.db.get_values("Purchase Invoice Item",
                                    {"parent": claim.purchase_invoice, "parenttype": "Purchase Invoice", "parentfield": "items"},
                                    ["name", "item_code", "qty", "rate"], as_dict=True, for_update=for_update)
        if not items:
            raise _unverified()
        for item in items:
            try:
                qty, rate = Decimal(str(item.qty)), Decimal(str(item.rate))
                if not qty.is_finite() or qty != qty.to_integral_value():
                    raise _unverified()
            except (InvalidOperation, ValueError):
                raise _unverified() from None
            invoice_lines.append(SubmittedInvoiceLine(claim.purchase_invoice, item.name, item.item_code, int(qty), rate))

    native_by_key = {(row.invoice_id, row.invoice_line_id): row for row in invoice_lines}
    linked = frappe.db.get_values(payables.SUPPLIER_BILL_LOT, {"company": access.company_id, "supplier_order": order.name},
                                  ["purchase_invoice", "invoice_line_id", "stock_entry", "receipt_line_id",
                                   "billed_quantity", "unit_rate", "currency"], as_dict=True, for_update=for_update)
    links = []
    for link in linked:
        source = lots.get(link.receipt_line_id)
        line = native_by_key.get((link.purchase_invoice, link.invoice_line_id))
        if (link.purchase_invoice not in claimed_invoices or not source or not line
            or link.stock_entry != source["stock_entry"] or link.currency != currency or link.billed_quantity != line.qty):
            raise _unverified()
        try:
            if Decimal(link.unit_rate) != line.rate:
                raise _unverified()
        except (InvalidOperation, ValueError):
            raise _unverified() from None
        links.append(InvoiceLotLink(link.purchase_invoice, link.invoice_line_id, link.receipt_line_id))

    return lots, claimed_invoices, invoice_lines, links


def _selected_lines(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100 or any(
        not isinstance(row, dict) or set(row) != {"receipt_line_id", "quantity"} for row in raw
    ):
        raise _invalid("lines", "Select exact posted receipt lines and whole quantities.")
    return [BillSelection(row["receipt_line_id"], row["quantity"]) for row in raw]


def _preview_selection(payload, *, native_total=False, browser_read=False):
    expected = {"company_id", "order_id", "lines"} | ({"reference"} if native_total else set())
    if not isinstance(payload, dict) or set(payload) != expected:
        raise _invalid("lines", "Select exact posted receipt lines for the order.")
    access = _fixture_access(payload["company_id"], browser_read=browser_read)
    if browser_read and not browser_native_preview_enabled(access):
        raise AccessError("permission_denied", 403, "Native bill preview is not enabled on this disposable fixture.")
    selected = _selected_lines(payload["lines"])
    order, review, lots = _review_partial_bill(access, payload["order_id"])
    posted = [ReceiptLotLine(key, int(row["qty"]), row["rate"]) for key, row in lots.items()]
    billed = {row["receipt_line_id"]: row["billed_quantity"] for row in review["receipt_lines"]}
    try:
        matched = match_bill_lines(posted, billed, selected)
    except BillMatchError as error:
        raise AccessError(error.code, 409, str(error)) from error
    result = {
        "order_id": review["order_id"], "currency": review["currency"], "posted": False,
        "receipt_subtotal": format(sum((line.amount for line in matched), Decimal(0)).quantize(payables.CENT), ".2f"),
        "lines": [{"receipt_line_id": line.receipt_line_id, "stock_entry": lots[line.receipt_line_id]["stock_entry"],
                   "quantity": line.quantity, "unit_rate": format(line.unit_rate, "f"),
                   "subtotal": format(line.amount.quantize(payables.CENT), ".2f")} for line in matched],
    }
    if not native_total:
        return result
    supplier, currency = _supplier_and_currency(access, order)
    try:
        supplier_bill_reference_key(access.company_id, supplier, payload["reference"])
    except BillMatchError as error:
        raise AccessError(error.code, 409, str(error)) from error
    reference = payload["reference"].strip()
    rows = [{**lots[line.receipt_line_id], "qty": Decimal(line.quantity)} for line in matched]
    result["native_grand_total"] = _preview_native_total(access, order, rows, reference, currency)
    result["confirmation"] = _bill_confirmation(access, order, supplier, currency, reference, rows,
                                                  result["native_grand_total"])
    return result


def _bill_confirmation(access, order, supplier, currency, reference, rows, total):
    return {
        "company_id": access.company_id, "order_id": order.name, "supplier_id": supplier,
        "reference": reference, "currency": currency, "native_grand_total": total,
        "receipt_subtotal": format(sum((row["qty"] * row["rate"] for row in rows), Decimal(0)).quantize(payables.CENT), ".2f"),
        "lines": [{"receipt_line_id": row["receipt_line_id"], "stock_entry": row["stock_entry"],
                   "quantity": int(row["qty"]), "unit_rate": format(row["rate"], "f")} for row in rows],
    }


def preview_partial_bill_for_browser_fixture(payload):
    """Read-only HTTP backing calculation; never expose the private posting confirmation."""
    stage = "partial_bill_preview_" + uuid4().hex
    frappe.db.savepoint(stage)
    try:
        result = _preview_selection(payload, native_total=True, browser_read=True)
        result.pop("confirmation", None)
        return result
    finally:
        # POST carries a bounded selection in its body, but does not persist any draft or ledger.
        frappe.db.rollback(save_point=stage)


def _preview_native_total(access, order, rows, reference, currency):
    from smartstock.orders import _as_erpnext

    # Deliberately not Document.validate(), insert() or submit(). This only models
    # fixture same-currency invoices with no withholding and simple added taxes.
    with _as_erpnext():
        draft, supplier = payables._bill_draft_from_verified_rows(access, order, rows, reference)
        supplier_settings = frappe.db.get_value("Supplier", supplier,
                                                ["default_currency", "tax_withholding_category", "tax_withholding_group"],
                                                as_dict=True)
        if (not supplier_settings or supplier_settings.default_currency not in {None, "", currency}
            or supplier_settings.tax_withholding_category or supplier_settings.tax_withholding_group
            or frappe.db.get_value("Account", draft.credit_to, "account_currency") != currency):
            raise _unverified()
        draft.posting_date = draft.posting_date or draft.bill_date
        draft.currency = currency
        draft.conversion_rate = 1
        draft.flags.ignore_permissions = True
        draft.set_missing_values(for_validate=True)
        draft.set_taxes_and_charges()
        if (draft.currency != currency or draft.conversion_rate != 1 or draft.apply_tds or draft.update_stock
            or any(item.get("item_tax_template") for item in draft.items)
            or any(tax.charge_type != "On Net Total" or tax.add_deduct_tax != "Add"
                   or tax.category != "Total" or tax.included_in_print_rate for tax in draft.get("taxes") or [])
            or len(draft.items) != len(rows)):
            raise _unverified()
        draft.calculate_taxes_and_totals()
        try:
            for item, row in zip(draft.items, rows, strict=True):
                if (item.item_code != row["item_code"] or Decimal(str(item.qty)) != row["qty"]
                    or Decimal(str(item.rate)) != row["rate"]):
                    raise _unverified()
            total = Decimal(str(draft.grand_total))
            if not total.is_finite() or total <= 0:
                raise _unverified()
            return format(total.quantize(payables.CENT), ".2f")
        except (InvalidOperation, ValueError):
            raise _unverified() from None


def preview_partial_bill_selection_fixture(payload):
    """Review available units before tax; never create a native draft or bill."""
    return _preview_selection(payload)


def preview_partial_bill_native_total_fixture(payload):
    """Calculate a fixture-only estimate without persisting a Purchase Invoice."""
    return _preview_selection(payload, native_total=True)


def record_partial_bill_fixture(payload):
    """Fixture seeding entry point; not whitelisted."""
    return _record_partial_bill_fixture(payload, require_review=False)


def confirm_reviewed_partial_bill_fixture(payload):
    """Require operator review before posting on the disposable fixture; not whitelisted."""
    return _record_partial_bill_fixture(payload, require_review=True)


def _selected_quantities_of_verified_bill(invoice, invoice_lines, links):
    native = {row.invoice_line_id: row.qty for row in invoice_lines if row.invoice_id == invoice}
    selected = {link.receipt_line_id: native[link.invoice_line_id] for link in links if link.invoice_id == invoice}
    if len(selected) != len(native):
        raise _unverified()
    return selected


def _record_partial_bill_fixture(payload, *, require_review):
    from smartstock.suppliers import _locked_order, _payment_amount, _receipts, _record_audit

    expected = {"company_id", "order_id", "reference", "amount", "lines"}
    if require_review:
        expected.add("confirmation")
    if not isinstance(payload, dict) or set(payload) != expected:
        raise _invalid("lines", "Select the exact supplier receipt lines to bill.")
    access = _fixture_access(payload["company_id"])
    selected = _selected_lines(payload["lines"])
    amount = _payment_amount(payload["amount"])
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload["order_id"], "order_id"))
    if order.status not in {"partial", "received"} or order.invoice_reference or order.invoice_amount or order.purchase_invoice:
        raise _unverified()
    supplier, currency = _supplier_and_currency(access, order)
    try:
        key = supplier_bill_reference_key(access.company_id, supplier, payload["reference"])
        digest = supplier_bill_request_fingerprint(order.name, currency, int(amount * 100), selected)
    except BillMatchError as error:
        raise AccessError(error.code, 409, str(error)) from error
    reference = payload["reference"].strip()
    confirmation = payload.get("confirmation")
    claim = frappe.db.get_value(DOCTYPE, {"reference_key": key},
                               ["supplier_order", "purchase_invoice", "request_fingerprint"], as_dict=True, for_update=True)
    if claim and (claim.supplier_order != order.name or claim.request_fingerprint != digest):
        raise AccessError("idempotency_conflict", 409, "This supplier reference already belongs to another bill.")
    receipts = payables.posted_receipt_bill_lines(access, _receipts(order.name, for_update=True))
    lot_rows, registered, invoice_lines, links = _read_history(access, order, supplier, currency, receipts)
    posted = [PostedLotEvidence(ReceiptLotLine(row["receipt_line_id"], int(row["qty"]), row["rate"]), row["item_code"])
              for row in receipts]
    try:
        if claim:
            if claim.purchase_invoice not in registered:
                raise _unverified()
            verified_billed_quantities(posted, invoice_lines, links, verified_invoice_coverage=True)
            claimed_lines = _selected_quantities_of_verified_bill(claim.purchase_invoice, invoice_lines, links)
            if claimed_lines != {row.receipt_line_id: row.quantity for row in selected}:
                raise _unverified()
            if require_review:
                recorded = registered[claim.purchase_invoice]
                replay_rows = [{**lot_rows[key], "qty": Decimal(qty)} for key, qty in claimed_lines.items()]
                require_same_partial_bill_review(confirmation, _bill_confirmation(
                    access, order, supplier, currency, recorded.reference, replay_rows, recorded.amount,
                ))
            return {"order_id": order.name, "purchase_invoice": claim.purchase_invoice, "replayed": True}
        matched = match_after_reconciliation(posted, invoice_lines, links, selected, verified_invoice_coverage=True)
    except BillMatchError as error:
        raise AccessError(error.code, 409, str(error)) from error
    billed_rows = [{**lot_rows[line.receipt_line_id], "qty": Decimal(line.quantity)} for line in matched]
    if require_review:
        native = _preview_native_total(access, order, billed_rows, reference, currency)
        if amount != Decimal(native):
            raise AccessError("bill_review_changed", 409, "The native invoice total changed. Review the bill again.")
        try:
            require_same_partial_bill_review(confirmation, _bill_confirmation(
                access, order, supplier, currency, reference, billed_rows, native,
            ))
        except BillMatchError as error:
            raise AccessError(error.code, 409, str(error)) from error
    savepoint = "partial_bill_" + uuid4().hex
    frappe.db.savepoint(savepoint)
    try:
        bill = payables._post_bill_from_verified_rows(access, order, billed_rows, amount, reference, record_lots=True)
        frappe.get_doc({"doctype": DOCTYPE, "company": access.company_id, "supplier_order": order.name,
                        "native_supplier": supplier, "reference": reference, "reference_key": key, "request_fingerprint": digest,
                        "purchase_invoice": bill, "currency": currency, "amount": str(amount)}).insert(ignore_permissions=True)
        if require_review:
            _, after, actual_lines, actual_links = _read_history(access, order, supplier, currency, receipts)
            if set(after) != set(registered) | {bill} or bill in registered:
                raise _unverified()
            try:
                verified_billed_quantities(posted, actual_lines, actual_links, verified_invoice_coverage=True)
            except BillMatchError as error:
                raise _unverified() from error
            actual_quantities = _selected_quantities_of_verified_bill(bill, actual_lines, actual_links)
            if actual_quantities != {row.receipt_line_id: row.quantity for row in selected}:
                raise _unverified()
        _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor,
                      "supplier_partial_bill_recorded", {},
                      {"purchase_invoice": bill, "amount": str(amount), "receipt_lines": len(billed_rows)})
        return {"order_id": order.name, "purchase_invoice": bill, "replayed": False}
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise

def record_partial_bill_payment_fixture(payload):
    """Post a synthetic payment against an exact verified lot bill, never its order header."""
    from smartstock.suppliers import _locked_order, _payment_amount, _receipts, _record_audit

    expected = {"company_id", "order_id", "purchase_invoice", "reference", "amount"}
    if not isinstance(payload, dict) or set(payload) != expected:
        raise _invalid("purchase_invoice", "Select the exact supplier invoice to pay.")
    access = _fixture_access(payload["company_id"])
    invoice, reference = payload["purchase_invoice"], payload["reference"]
    if not isinstance(invoice, str) or not 1 <= len(invoice) <= 140 or invoice.strip() != invoice:
        raise _invalid("purchase_invoice", "Select the exact supplier invoice to pay.")
    if not isinstance(reference, str) or not 1 <= len(reference.strip()) <= 64:
        raise _invalid("reference", "Use 1 to 64 characters for the synthetic payment reference.")
    reference = reference.strip()
    amount = _payment_amount(payload["amount"])
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload["order_id"], "order_id"))
    if order.status not in {"partial", "received"} or order.invoice_reference or order.invoice_amount or order.purchase_invoice:
        raise _unverified()
    supplier, currency = _supplier_and_currency(access, order)
    receipts = payables.posted_receipt_bill_lines(access, _receipts(order.name, for_update=True))
    _, registered, invoice_lines, links = _read_history(access, order, supplier, currency, receipts)
    if invoice not in registered:
        raise _unverified()
    posted = [PostedLotEvidence(ReceiptLotLine(row["receipt_line_id"], int(row["qty"]), row["rate"]), row["item_code"])
              for row in receipts]
    try:
        verified_billed_quantities(posted, invoice_lines, links, verified_invoice_coverage=True)
    except BillMatchError as error:
        raise _unverified() from error

    # The fixture reference represents one payment, not a payment across multiple invoices.
    previous = [(other, row) for other in registered for row in payables.invoice_payments(other, access.erpnext_company)
                if (row.reference or "").casefold() == reference.casefold()]
    if previous:
        if len(previous) != 1 or previous[0][0] != invoice or Decimal(str(previous[0][1].amount)).quantize(payables.CENT) != amount:
            raise AccessError("idempotency_conflict", 409, "This synthetic reference already belongs to a different payment allocation.")
        return {"purchase_invoice": invoice, "payment_entry": previous[0][1].payment_entry, "replayed": True}
    savepoint = "partial_bill_payment_" + uuid4().hex
    frappe.db.savepoint(savepoint)
    try:
        payment = payables.post_payment(access, SimpleNamespace(
            purchase_invoice=invoice, transaction_currency=order.transaction_currency,
        ), reference, amount)
        _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor,
                      "supplier_partial_payment", {},
                      {"purchase_invoice": invoice, "payment_entry": payment, "amount": str(amount)})
        return {"purchase_invoice": invoice, "payment_entry": payment, "replayed": False}
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise

def review_partial_bill_fixture(company_id, order_id, *, browser_read=False):
    """Read exact invoice balances and quantities for a single disposable order."""
    access = _fixture_access(company_id, browser_read=browser_read)
    result = _review_partial_bill(access, order_id)[1]
    if (browser_read and browser_native_preview_enabled(access)
        and any(row["unbilled_quantity"] > 0 for row in result["receipt_lines"])):
        result["native_preview_available"] = True
    return result


def _review_partial_bill(access, order_id):
    from smartstock.suppliers import SUPPLIER_ORDER, _receipts

    order_id = public_uuid(order_id, "order_id")
    order = frappe.db.get_value(SUPPLIER_ORDER, {"name": order_id, "company": access.company_id},
                                ["name", "supplier", "status", "purchase_invoice", "invoice_amount", "invoice_reference"],
                                as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "The supplier order was not found in this company.")
    if order.status not in {"partial", "received"} or order.invoice_reference or order.invoice_amount or order.purchase_invoice:
        raise _unverified()
    supplier, currency = _supplier_and_currency(access, order)
    receipts = payables.posted_receipt_bill_lines(access, _receipts(order.name), for_update=False)
    lots, registered, lines, links = _read_history(access, order, supplier, currency, receipts, for_update=False)
    posted = [PostedLotEvidence(ReceiptLotLine(row["receipt_line_id"], int(row["qty"]), row["rate"]), row["item_code"])
              for row in receipts]
    try:
        billed = verified_billed_quantities(posted, lines, links, verified_invoice_coverage=True)
    except BillMatchError as error:
        raise _unverified() from error

    summaries = []
    if registered:
        rows = frappe.get_all("Payment Ledger Entry", filters={"company": access.erpnext_company, "party_type": "Supplier",
                              "party": supplier, "account_type": "Payable", "against_voucher_type": "Purchase Invoice",
                              "against_voucher_no": ["in", sorted(registered)], "delinked": 0},
                              fields=["against_voucher_no", "account_currency", "amount_in_account_currency"])
        payable = {}
        for row in rows:
            if row.against_voucher_no not in registered or row.account_currency != currency:
                raise _unverified()
            try:
                amount = Decimal(str(row.amount_in_account_currency))
                if not amount.is_finite():
                    raise _unverified()
            except (InvalidOperation, ValueError):
                raise _unverified() from None
            payable[row.against_voucher_no] = payable.get(row.against_voucher_no, Decimal(0)) + amount

        for invoice, claim in sorted(registered.items(), key=lambda pair: (pair[1].reference.casefold(), pair[0])):
            outstanding = frappe.db.get_value("Purchase Invoice", {"name": invoice, "company": access.erpnext_company,
                                              "supplier": supplier, "docstatus": 1}, "outstanding_amount")
            try:
                due = Decimal(str(outstanding))
                amount = Decimal(claim.amount)
                if (not due.is_finite() or not amount.is_finite() or not Decimal(0) <= due <= amount
                    or invoice not in payable or payable[invoice].quantize(payables.CENT) != due.quantize(payables.CENT)):
                    raise _unverified()
            except (InvalidOperation, ValueError):
                raise _unverified() from None
            summaries.append({"purchase_invoice": invoice, "reference": claim.reference,
                              "amount": format(amount, ".2f"), "outstanding_amount": format(due, ".2f")})
    return order, {
        "order_id": order.name, "currency": currency, "invoices": summaries,
        "receipt_lines": [{"receipt_line_id": key, "stock_entry": row["stock_entry"], "product_id": row["product_id"],
                           "received_quantity": int(row["qty"]), "billed_quantity": billed.get(key, 0),
                           "unbilled_quantity": int(row["qty"]) - billed.get(key, 0),
                           "unit_rate": format(row["rate"], "f")} for key, row in sorted(lots.items())],
    }, lots
