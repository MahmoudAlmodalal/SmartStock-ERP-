import frappe

from smartstock import accounting, assembly, notifications, settings, suppliers, stock_count, stock_report, catalog, invoice, company_profile, invitations, locations, members, orders, picking, receipts
from smartstock import assembly_inspections, assembly_parts, carrier_labels, customer_portal, inventory_trace, manufacturing, replenishment, repairs
from smartstock import stock_reads as reads
from smartstock import approval_wiring, datev, operations_report, quotes, commerce, direct_sales, exports
from smartstock.access import AccessError, CompanyContext, get_context, save_dashboard_view


@frappe.whitelist(allow_guest=True, methods=["GET"])
def context(company_id: str | None = None) -> CompanyContext | None:
    try:
        return get_context(company_id)
    except AccessError as error:
        frappe.response["http_status_code"] = error.status
        frappe.response["error"] = {"code": error.code, "message": str(error)}
        if error.fields is not None:
            frappe.response["error"]["fields"] = error.fields


@frappe.whitelist(methods=["POST"])
def set_dashboard_view(company_id: str, view: str):
    return _guard(lambda: save_dashboard_view(company_id, view))


def _guard(action):
    try:
        return action()
    except AccessError as error:
        frappe.db.rollback()
        frappe.response["http_status_code"] = error.status
        frappe.response["error"] = {"code": error.code, "message": str(error)}
        if error.fields is not None:
            frappe.response["error"]["fields"] = error.fields
        return None


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_products(company_id: str, search=None, active=None, page=None, page_size=None, exact=None):
    return _guard(
        lambda: reads.list_products(company_id, search, active, page, page_size, exact)
    )


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_locations(
    company_id: str, warehouse_id=None, search=None, page=None, page_size=None
):
    return _guard(
        lambda: reads.list_locations(company_id, warehouse_id, search, page, page_size)
    )


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_balances(
    company_id: str,
    product_id=None,
    warehouse_id=None,
    location_id=None,
    page=None,
    page_size=None,
    search=None,
):
    return _guard(
        lambda: reads.list_balances(
            company_id, product_id, warehouse_id, location_id, page, page_size, search
        )
    )


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_shelf_contents(
    company_id: str,
    warehouse_id=None,
    search=None,
    page=None,
    page_size=None,
    location_id=None,
):
    return _guard(
        lambda: reads.list_shelf_contents(
            company_id, warehouse_id, search, page, page_size, location_id
        )
    )


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_movements(
    company_id: str,
    product_id=None,
    warehouse_id=None,
    location_id=None,
    page=None,
    page_size=None,
):
    return _guard(
        lambda: reads.list_movements(
            company_id, product_id, warehouse_id, location_id, page, page_size
        )
    )


@frappe.whitelist(allow_guest=True, methods=["GET"])
def receipt_result(company_id: str, warehouse_id: str, operation_ref: str):
    return _guard(lambda: receipts.receipt_result(company_id, warehouse_id, operation_ref))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def post_receipt():
    def run():
        status, body = receipts.post_receipt(
            {k: v for k, v in frappe.form_dict.items() if k != "cmd"}
        )
        frappe.response["http_status_code"] = status
        return body

    return _guard(run)


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_members(company_id: str):
    return _guard(lambda: members.list_members(company_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def update_member():
    return _guard(
        lambda: members.update_member(
            {k: v for k, v in frappe.form_dict.items() if k != "cmd"}
        )
    )


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_invitations(company_id: str):
    return _guard(lambda: invitations.list_invitations(company_id))


@frappe.whitelist(methods=["GET"])
def search_sales_customers(company_id, search=""):
    return _guard(lambda: direct_sales.customers(company_id, search))


@frappe.whitelist(methods=["GET"])
def search_order_products(company_id, currency, search=""):
    return _guard(lambda: direct_sales.products(company_id, currency, search))


@frappe.whitelist(methods=["GET"])
def get_currency_rate(company_id, currency=None, buying=None):
    return _guard(lambda: commerce.currency_info(company_id, currency, buying))


@frappe.whitelist(methods=["POST"])
def create_direct_order():
    return _guard(lambda: direct_sales.create(_body()))


@frappe.whitelist(methods=["GET"])
def get_accounting_settings(company_id):
    return _guard(lambda: commerce.get_settings(company_id))


@frappe.whitelist(methods=["POST"])
def save_accounting_settings():
    return _guard(lambda: commerce.save_settings(_body()))


@frappe.whitelist(methods=["POST"])
def preview_accounting_batch():
    return _guard(lambda: exports.prepare(_body()))


@frappe.whitelist(methods=["POST"])
def create_accounting_batch():
    return _guard(lambda: exports.prepare(_body(), save=True))


@frappe.whitelist(methods=["GET"])
def list_accounting_batches(company_id, batch_id=None):
    return _guard(lambda: exports.list_batches(company_id, batch_id))


@frappe.whitelist(methods=["GET"])
def download_accounting_batch(company_id, batch_id):
    return _guard(lambda: exports.download(company_id, batch_id))


@frappe.whitelist(methods=["POST"])
def decide_accounting_batch():
    return _guard(lambda: exports.decide(_body()))


def _body():
    return {k: v for k, v in frappe.form_dict.items() if k != "cmd"}


@frappe.whitelist(methods=["POST"])
def check_approval():
    return _guard(lambda: approval_wiring.check_approval(_body()))


@frappe.whitelist(methods=["GET"])
def list_eligible_approvers(company_id, operation, amount, currency, requester=None, branch_id=None):
    return _guard(
        lambda: approval_wiring.list_eligible_approvers(
            company_id, operation, amount, currency, requester, branch_id
        )
    )


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_invitation():
    return _guard(lambda: invitations.create_invitation(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def revoke_invitation():
    return _guard(lambda: invitations.revoke_invitation(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def accept_invitation():
    return _guard(lambda: invitations.accept_invitation(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_company_profile(company_id: str):
    return _guard(lambda: company_profile.get_company_profile(company_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def update_company_profile():
    return _guard(lambda: company_profile.update_company_profile(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def transfer_ownership():
    return _guard(lambda: members.transfer_ownership(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_product():
    return _guard(lambda: catalog.create_product(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def update_product():
    return _guard(lambda: catalog.update_product(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_product(company_id: str, product_id: str):
    return _guard(lambda: catalog.get_product(company_id, product_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def trace_inventory(company_id: str, product_id: str, kind: str, identifier: str, page=None, page_size=None, after_movement=None):
    return _guard(lambda: inventory_trace.trace(company_id, product_id, kind, identifier, page, page_size, after_movement))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def find_product_by_barcode(company_id: str, barcode: str, packages=None):
    return _guard(lambda: catalog.find_by_barcode(company_id, barcode, packages=packages))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_accounts():
    return _guard(customer_portal.accounts)


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_orders(account_id: str, page=None, page_size=None, search=None):
    return _guard(lambda: customer_portal.list_orders(account_id, page, page_size, search))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_document(account_id: str, order_id: str, kind: str, shipment_id=None, format="html", locale: str = "de"):
    return _guard(lambda: customer_portal.document(account_id, order_id, kind, shipment_id, format, locale))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_warranties(account_id: str, order_id: str, shipment_id=None):
    return _guard(lambda: customer_portal.warranties(account_id, order_id, shipment_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_repairs(account_id: str, page=None, search=None):
    return _guard(lambda: customer_portal.list_repairs(account_id, page, search))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_repair_invoice(account_id: str, repair_id: str, locale: str = "de"):
    return _guard(lambda: customer_portal.repair_invoice(account_id, repair_id, locale=locale))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def request_portal_return():
    return _guard(lambda: customer_portal.request_return(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_staff_access(company_id: str, customer_id: str):
    return _guard(lambda: customer_portal.staff_access(company_id, customer_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def set_portal_access():
    return _guard(lambda: customer_portal.set_access(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def portal_staff_returns(company_id: str, order_id: str):
    return _guard(lambda: customer_portal.staff_returns(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def decide_portal_return():
    return _guard(lambda: customer_portal.decide_return(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_repairs(company_id: str, page=None, serial_number=None, search=None):
    return _guard(lambda: repairs.list_repairs(company_id, page, serial_number, search))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def repair_detail(company_id: str, repair_id: str):
    return _guard(lambda: repairs.repair_detail(company_id, repair_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def repair_intake_result(company_id: str, operation_reference: str):
    return _guard(lambda: repairs.repair_intake_result(company_id, operation_reference))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def receive_repair():
    return _guard(lambda: repairs.intake(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def update_repair():
    return _guard(lambda: repairs.status_update(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_repair_approval():
    return _guard(lambda: repairs.record_approval(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_repair_labor():
    return _guard(lambda: repairs.record_labor(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_repair_component_check():
    from smartstock.repair_component_checks import record

    return _guard(lambda: record(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_repair_installation():
    return _guard(lambda: repairs.record_installation(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def repair_replacement_candidates(company_id: str, repair_id: str, installation_id: str):
    from smartstock.repair_replacements import candidates

    return _guard(lambda: candidates(company_id, repair_id, installation_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_repair_replacement():
    from smartstock.repair_replacements import record

    return _guard(lambda: record(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def issue_repair_part():
    return _guard(lambda: repairs.issue_part(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def issue_repair_invoice():
    return _guard(lambda: _enqueue_invoice_transfer(repairs.issue_invoice(_body())))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def print_repair_invoice(company_id: str, repair_id: str, format="html", locale: str = "de"):
    return _guard(lambda: repairs.print_invoice(company_id, repair_id, format, locale))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_warehouses(company_id: str):
    return _guard(lambda: locations.list_warehouses(company_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_company_locations(company_id: str, warehouse_id: str):
    return _guard(lambda: locations.list_company_locations(company_id, warehouse_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_warehouse():
    return _guard(lambda: locations.create_warehouse(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_location():
    return _guard(lambda: locations.create_location(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def update_location():
    return _guard(lambda: locations.update_location(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def validate_catalog_import():
    return _guard(lambda: catalog.validate_import(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def import_orders():
    return _guard(lambda: orders.import_orders(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_orders(company_id: str, page=None, page_size=None, order_reference=None, status=None, search=None, stage=None, order_id=None):
    return _guard(lambda: orders.list_orders(company_id, page, page_size, order_reference, status, search, stage, order_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_import_reviews(company_id: str, status: str = "open", page=None, page_size=None):
    return _guard(lambda: orders.list_import_reviews(company_id, status, page, page_size))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def resolve_import_review():
    return _guard(lambda: orders.resolve_import_review(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def confirm_order():
    return _guard(lambda: orders.confirm_order(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def cancel_order():
    return _guard(lambda: orders.cancel_order(_body()))


@frappe.whitelist(methods=["GET"])
def assigned_pick_list(company_id: str, reference: str):
    return _guard(lambda: picking.assigned_pick_list(company_id, reference))
@frappe.whitelist(methods=["POST"])
def issue_assigned_pick_reference():
    from smartstock.assigned_pick_reference import issue

    return _guard(lambda: issue(_body()))


@frappe.whitelist(methods=["GET"])
def assigned_pick_by_reference(company_id: str, reference: str):
    from smartstock.assigned_pick_reference import read

    return _guard(lambda: read(company_id, reference))


@frappe.whitelist(methods=["GET"])
def assigned_pick_preview(company_id: str, order_id: str):
    from smartstock.assigned_pick_preview import preview

    return _guard(lambda: preview(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_pick_list(company_id: str, order_id: str):
    return _guard(lambda: picking.get_pick_list(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def confirm_pick():
    return _guard(lambda: picking.confirm_pick(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def dispatch_order():
    return _guard(lambda: picking.dispatch_order(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def dispatch_result(company_id: str, order_id: str, operation_reference: str):
    return _guard(lambda: picking.dispatch_result(company_id, order_id, operation_reference))


@frappe.whitelist(methods=["GET"])
def order_fulfillment_rehearsal(company_id: str, order_id: str):
    return _guard(lambda: picking.order_fulfillment_rehearsal(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def shipment_options(company_id: str, order_id: str):
    return _guard(lambda: picking.shipment_options(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def carrier_label(company_id: str, order_id: str, shipment_id=None):
    return _guard(lambda: carrier_labels.info(company_id, order_id, shipment_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def quote_carrier_label():
    return _guard(lambda: carrier_labels.quote(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def purchase_carrier_label():
    return _guard(lambda: carrier_labels.purchase(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def reconcile_carrier_label():
    return _guard(lambda: carrier_labels.reconcile(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def confirm_return():
    return _guard(lambda: picking.confirm_return(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def print_pick_list(company_id: str, order_id: str, format: str = "html", locale: str = "de"):
    return _guard(lambda: picking.print_pick_list(company_id, order_id, format, locale))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def print_delivery_note(company_id: str, order_id: str, format: str = "html", shipment_id=None, locale: str = "de"):
    return _guard(lambda: picking.print_delivery_note(company_id, order_id, format, shipment_id, locale))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def release_build():
    return _guard(lambda: assembly.release_build(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def manufacturing_overview(company_id: str, period_start: str, period_end: str):
    return _guard(lambda: manufacturing.overview(company_id, period_start, period_end))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def manufacturing_boms(company_id: str, search=None):
    return _guard(lambda: manufacturing.list_boms(company_id, search))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def schedule_build():
    return _guard(lambda: manufacturing.schedule_build(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def pick_build():
    return _guard(lambda: assembly.pick_build(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def build_completion_options(company_id: str, work_order: str):
    return _guard(lambda: assembly.completion_options(company_id, work_order))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def fail_build_component():
    return _guard(lambda: assembly_parts.change_component(_body(), assembly_parts.FAILED))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def replace_build_component():
    return _guard(lambda: assembly_parts.change_component(_body(), assembly_parts.REPLACED))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def complete_build():
    return _guard(lambda: assembly.complete_build(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def latest_assembly_inspection(company_id: str, order_id: str):
    return _guard(lambda: assembly_inspections.latest(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_assembly_inspection():
    return _guard(lambda: assembly_inspections.record(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def cancel_build():
    return _guard(lambda: assembly.cancel_build(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def confirm_build_return():
    return _guard(lambda: assembly.confirm_build_return(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def assemble_order():
    return _guard(lambda: assembly.assemble_order(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def print_build_pick_list(company_id: str, work_order: str, format: str = "html", locale: str = "de"):
    return _guard(lambda: assembly.print_build_pick_list(company_id, work_order, format, locale))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def issue_invoice():
    return _guard(lambda: _enqueue_invoice_transfer(invoice.issue_invoice(_body())))


def _enqueue_invoice_transfer(result):
    if result["synchronization"]["destination"] == invoice.DESTINATION:
        key = frappe.db.get_value(invoice.TRANSFER, {"invoice": result["invoice"]}, "name")
        if key:
            accounting.enqueue_after_commit(key)
    return result


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_invoice(company_id: str, order_id: str, shipment_id=None):
    return _guard(lambda: invoice.get_invoice(company_id, order_id, shipment_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def return_shipment():
    return _guard(lambda: invoice.return_shipment(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def returnable_items(company_id: str, order_id: str, shipment_id=None):
    return _guard(lambda: invoice.returnable_items(company_id, order_id, shipment_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def return_history(company_id: str, order_id: str, shipment_id=None):
    return _guard(lambda: invoice.return_history(company_id, order_id, shipment_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def inspect_return():
    return _guard(lambda: invoice.inspect_return(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def return_locations(company_id: str):
    return _guard(lambda: invoice.return_locations(company_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_datev_batches(company_id: str, batch_id=None):
    return _guard(lambda: datev.list_batches(company_id, batch_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_datev_batch():
    return _guard(lambda: datev.create_batch(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def download_datev_batch(company_id: str, batch_id: str):
    return _guard(lambda: datev.download_batch(company_id, batch_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def decide_datev_batch():
    return _guard(lambda: datev.decide_batch(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def operations_summary(company_id: str, period_start: str | None = None, period_end: str | None = None):
    return _guard(lambda: operations_report.summary(company_id, period_start, period_end))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def customer_receivables_rehearsal_options(company_id: str, search: str = ""):
    return _guard(lambda: operations_report._receivables_rehearsal_customer_options(company_id, search))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def customer_receivables_rehearsal(company_id: str, customer_id: str, as_of: str):
    return _guard(lambda: operations_report._customer_receivables_preview(
        company_id, customer_id, as_of, rehearsal_only=True,
    ))


@frappe.whitelist(methods=["GET"])
def supplier_payables_rehearsal_options(company_id: str, search: str = ""):
    return _guard(lambda: operations_report._supplier_payables_rehearsal_options(company_id, search))


@frappe.whitelist(methods=["GET"])
def supplier_payables_rehearsal(company_id: str, supplier_id: str, as_of: str, credit_view: str = "0"):
    return _guard(lambda: operations_report.supplier_payables_rehearsal_snapshot(company_id, supplier_id, as_of, credit_view))


@frappe.whitelist(methods=["GET"])
def order_profitability_rehearsal(company_id: str, order_id: str):
    # Native claims are resolved by the approved fixture profile, never passed by the client.
    return _guard(lambda: operations_report._order_profitability_rehearsal_snapshot(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_sales(company_id: str, search=None):
    return _guard(lambda: quotes.list_sales(company_id, search))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_sales_price_list(company_id: str, price_list_id: str):
    return _guard(lambda: quotes.get_price_list(company_id, price_list_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def get_sales_quote(company_id: str, quote_id: str):
    return _guard(lambda: quotes.get_quote(company_id, quote_id, include_company=True))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_sales_customer():
    return _guard(lambda: quotes.create_customer(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def save_sales_price_list():
    return _guard(lambda: quotes.save_price_list(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_sales_quote():
    return _guard(lambda: quotes.create_quote(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def convert_sales_quote():
    return _guard(lambda: quotes.convert_quote(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def print_sales_quote(company_id: str, quote_id: str, format: str = "html", locale: str = "de"):
    return _guard(lambda: quotes.print_quote(company_id, quote_id, format, locale))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def operations_audit(company_id: str, page=None, page_size=None):
    return _guard(lambda: operations_report.audit(company_id, page, page_size))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def stock_ageing_csv(company_id: str, as_of: str):
    return _guard(lambda: operations_report.stock_ageing(company_id, as_of))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def print_invoice(company_id: str, order_id: str, format: str = "html", shipment_id=None, locale: str = "de"):
    return _guard(lambda: invoice.print_invoice(company_id, order_id, format, shipment_id, locale))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def retry_transfer():
    return _guard(lambda: accounting.retry_transfer(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def preview_blind_count_scope(company_id: str, location_id: str, product_id: str):
    from smartstock.blind_count_workspace import preview_scope

    return _guard(lambda: preview_scope(company_id, location_id, product_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def start_blind_count():
    from smartstock.blind_count_workspace import start_count

    return _guard(lambda: start_count(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def blind_count_status(company_id: str, baseline_id: str):
    from smartstock.blind_count_workspace import count_status

    return _guard(lambda: count_status(company_id, baseline_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def find_blind_recount(company_id: str, location_id: str, product_id: str):
    from smartstock.blind_count_workspace import find_recount

    return _guard(lambda: find_recount(company_id, location_id, product_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def blind_recount_status(company_id: str, baseline_id: str):
    from smartstock.blind_count_workspace import recount_status

    return _guard(lambda: recount_status(company_id, baseline_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def resume_blind_count():
    from smartstock.blind_count_workspace import resume_count

    return _guard(lambda: resume_count(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def save_first_blind_count():
    from smartstock.blind_count_workspace import save_first_count

    return _guard(lambda: save_first_count(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def find_blind_count_review(company_id: str, location_id: str, product_id: str):
    from smartstock.blind_count_workspace import find_review

    return _guard(lambda: find_review(company_id, location_id, product_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def preview_blind_count_review(company_id: str, baseline_id: str):
    from smartstock.blind_count_workspace import review_count

    return _guard(lambda: review_count(company_id, baseline_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def save_blind_recount():
    from smartstock.blind_count_workspace import save_recount

    return _guard(lambda: save_recount(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def count_stock():
    return _guard(lambda: stock_count.count_stock(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_counts(company_id: str, location_id: str | None = None):
    return _guard(lambda: stock_count.list_counts(company_id, location_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def stock_report_csv(company_id: str):
    return _guard(lambda: stock_report.stock_report(company_id))


@frappe.whitelist(methods=["GET"])
def stock_report_document(company_id: str, format: str, locale: str = "de"):
    return _guard(lambda: stock_report.stock_report_document(company_id, format, locale))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def set_notifications():
    return _guard(lambda: notifications.set_notifications(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def set_order_limit():
    return _guard(lambda: settings.set_order_limit(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_suppliers(company_id: str):
    return _guard(lambda: suppliers.list_suppliers(company_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def reorder_rules(company_id: str):
    return _guard(lambda: replenishment.list_rules(company_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def set_reorder_rule():
    return _guard(lambda: replenishment.set_rule(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_reorder_draft():
    return _guard(lambda: replenishment.create_draft(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def add_supplier():
    return _guard(lambda: suppliers.add_supplier(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_supplier_orders(company_id: str, order_id: str | None = None):
    return _guard(lambda: suppliers.list_supplier_orders(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def list_supplier_receipts(company_id: str, order_id: str):
    return _guard(lambda: suppliers.list_supplier_receipts(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def create_supplier_order():
    return _guard(lambda: suppliers.create_supplier_order(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def receive_supplier_order():
    return _guard(lambda: suppliers.receive_supplier_order(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def reverse_supplier_order():
    return _guard(lambda: suppliers.reverse_supplier_order(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def preview_supplier_bill():
    return _guard(lambda: suppliers.preview_supplier_bill(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_supplier_invoice():
    return _guard(lambda: suppliers.record_supplier_invoice(_body()))


@frappe.whitelist(methods=["GET"])
def daily_receipts(company_id: str, day: str):
    from smartstock.receivables import daily_receipts as read

    return _guard(lambda: read(company_id, day))


@frappe.whitelist(methods=["POST"])
def record_customer_payment():
    from smartstock.receivables import record_customer_payment

    return _guard(lambda: record_customer_payment(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def supplier_invoice_lot_evidence(company_id: str, order_id: str):
    from smartstock.supplier_bill_readback import invoice_lot_evidence
    return _guard(lambda: invoice_lot_evidence(company_id, order_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def propose_supplier_price():
    from smartstock.supplier_amendment_requests import propose_outstanding_price
    return _guard(lambda: propose_outstanding_price(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def supplier_outstanding_price(company_id: str, order_id: str, product_id: str):
    from smartstock.supplier_amendment_requests import supplier_price_snapshot
    return _guard(lambda: supplier_price_snapshot(company_id, order_id, product_id))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def approve_supplier_price_proposal():
    from smartstock.supplier_amendment_reviews import approve_supplier_proposal
    return _guard(lambda: approve_supplier_proposal(_body()))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def review_supplier_price_proposal(company_id: str, proposal_id: str):
    from smartstock.supplier_amendment_reviews import supplier_price_review
    return _guard(lambda: supplier_price_review(company_id, proposal_id))


@frappe.whitelist(allow_guest=True, methods=["GET"])
def review_partial_supplier_bills(company_id: str, order_id: str):
    from smartstock.supplier_partial_bills import review_partial_bill_fixture

    return _guard(lambda: review_partial_bill_fixture(company_id, order_id, browser_read=True))


@frappe.whitelist(methods=["POST"])
def preview_partial_supplier_bill():
    from smartstock.supplier_partial_bills import preview_partial_bill_for_browser_fixture

    return _guard(lambda: preview_partial_bill_for_browser_fixture(_body()))


@frappe.whitelist(allow_guest=True, methods=["POST"])
def record_supplier_payment():
    return _guard(lambda: suppliers.record_supplier_payment(_body()))


@frappe.whitelist(methods=["GET"])
def putaway_fixture_source_choices(company_id: str, warehouse_id: str, product_id: str, location_id: str):
    from smartstock.putaway_preview import list_putaway_operator_fixture_sources

    return _guard(lambda: list_putaway_operator_fixture_sources(company_id, warehouse_id, product_id, location_id))


@frappe.whitelist(methods=["GET"])
def putaway_fixture_quantity_preview(company_id: str, warehouse_id: str, product_id: str, location_id: str,
                                    source_key: str, review_key: str):
    from smartstock.putaway_preview import putaway_operator_fixture_preview

    return _guard(lambda: putaway_operator_fixture_preview(
        company_id, warehouse_id, product_id, location_id, source_key=source_key, review_key=review_key,
    ))


@frappe.whitelist(methods=["GET"])
def tracked_receiving_counts_fixture(company_id: str, warehouse_id: str, review_key: str):
    from smartstock.putaway_preview import tracked_receiving_operator_fixture_counts

    return _guard(lambda: tracked_receiving_operator_fixture_counts(company_id, warehouse_id, review_key=review_key))


@frappe.whitelist(methods=["GET"])
def delivery_lines(company_id: str, warehouse: str, delivery: str):
    from smartstock.delivery import read
    return _guard(lambda: read(company_id, warehouse, delivery))


@frappe.whitelist(methods=["POST"])
def change_delivery_line():
    from smartstock.delivery import submit
    return _guard(lambda: submit(_body()))


@frappe.whitelist(methods=["POST"])
def receiving_supervisors(company_id: str, user: str, warehouse=None, enabled=None):
    from smartstock.delivery import supervisors
    return _guard(lambda: supervisors(company_id, user, warehouse, enabled))


@frappe.whitelist(methods=["GET"])
def workspace_preference(company_id: str, category: str):
    from smartstock.workspace import preference
    return _guard(lambda: preference(company_id, category))


@frappe.whitelist(methods=["POST"])
def save_workspace():
    from smartstock.workspace import preference
    body = _body()
    return _guard(lambda: preference(body.get("company_id"), body.get("category"), body))


@frappe.whitelist(methods=["GET"])
def backlog_history(company_id: str):
    from smartstock.workspace import backlog
    return _guard(lambda: backlog(company_id))


@frappe.whitelist(methods=["GET"])
def inbox(company_id: str):
    from smartstock.notifications import inbox as get_inbox
    return _guard(lambda: get_inbox(company_id))


@frappe.whitelist(methods=["POST"])
def receiving_draft_key(company_id: str, warehouse: str):
    from smartstock.delivery import draft_key
    return _guard(lambda: draft_key(company_id, warehouse))


@frappe.whitelist(methods=["POST"])
def export_products():
    return _guard(lambda: catalog.export_products(_body()))


@frappe.whitelist(methods=["GET"])
def lookup_serial(company_id: str, serial: str):
    from smartstock.warranty import lookup
    return _guard(lambda: lookup(company_id, serial))


@frappe.whitelist(methods=["GET"])
def receipt_terms(company_id: str, warehouse_id: str, product_id: str, currency=None):
    from smartstock.receipt_cost import terms
    return _guard(lambda: terms(company_id, warehouse_id, product_id, currency))


@frappe.whitelist(methods=["GET"])
def pc_workspace(company_id: str):
    from smartstock.pc_builds import workspace
    return _guard(lambda: workspace(company_id))


@frappe.whitelist(methods=["POST"])
def create_pc_order():
    from smartstock.pc_builds import create_order
    return _guard(lambda: create_order(_body()))


@frappe.whitelist(methods=["POST"])
def advance_supplier_rma(company_id: str, unit_key: str, status: str, receipt: str | None = None):
    from smartstock.supplier_rma import advance

    return _guard(lambda: advance(company_id, unit_key, status, receipt))


@frappe.whitelist(methods=["GET"])
def putaway_sources(company_id, warehouse_id, receipt):
    from smartstock import putaway_operator
    return _guard(lambda: putaway_operator.putaway_sources(company_id, warehouse_id, receipt))


@frappe.whitelist(methods=["GET"])
def preview_putaway(company_id, warehouse_id, receipt, receipt_detail, product_id, location_id):
    from smartstock import putaway_operator
    return _guard(lambda: putaway_operator.preview_putaway(
        company_id, warehouse_id, receipt, receipt_detail, product_id, location_id))


@frappe.whitelist(methods=["POST"])
def confirm_putaway():
    from smartstock import putaway_operator
    return _guard(lambda: putaway_operator.confirm_putaway(_body()))


@frappe.whitelist(methods=["GET"])
def putaway_result(company_id, warehouse_id, operation_ref):
    from smartstock import putaway_operator
    return _guard(lambda: putaway_operator.putaway_result(company_id, warehouse_id, operation_ref))


@frappe.whitelist(methods=["GET"])
def list_transfer_options(company_id):
    from smartstock import transfer_operations
    return _guard(lambda: transfer_operations.list_transfer_options(company_id))


@frappe.whitelist(methods=["GET"])
def list_transfers(company_id):
    from smartstock import transfer_operations
    return _guard(lambda: transfer_operations.list_transfers(company_id))


@frappe.whitelist(methods=["POST"])
def request_transfer():
    from smartstock import transfer_operations
    return _guard(lambda: transfer_operations.request_transfer(_body()))


@frappe.whitelist(methods=["POST"])
def advance_transfer():
    from smartstock import transfer_operations
    return _guard(lambda: transfer_operations.advance_transfer(_body()))


@frappe.whitelist(methods=["GET"])
def transfer_result(company_id, operation_ref):
    from smartstock import transfer_operations
    return _guard(lambda: transfer_operations.transfer_result(company_id, operation_ref))


@frappe.whitelist(methods=["GET"])
def pos_variances(company_id: str, register_id: str):
    from smartstock import pos_register
    return _guard(lambda: pos_register.pending_variances(company_id, register_id))


@frappe.whitelist(methods=["POST"])
def resolve_pos_variance():
    from smartstock import pos_register
    return _guard(lambda: pos_register.resolve_variance(_body()))


@frappe.whitelist(methods=["GET"])
def pos_registers(company_id: str):
    from smartstock import pos_register
    return _guard(lambda: pos_register.registers(company_id))


@frappe.whitelist(methods=["GET"])
def pos_shift(company_id: str, register_id: str):
    from smartstock import pos_register
    return _guard(lambda: pos_register.current_shift(company_id, register_id))


@frappe.whitelist(methods=["GET"])
def pos_result(company_id: str, register_id: str, operation_ref: str):
    from smartstock import pos_register
    return _guard(lambda: pos_register.result(company_id, register_id, operation_ref))


@frappe.whitelist(methods=["GET"])
def pos_basket(company_id: str, register_id: str, order_id=None, order_reference=None):
    from smartstock import pos_register
    return _guard(lambda: pos_register.basket(company_id, register_id, order_id, order_reference))


@frappe.whitelist(methods=["POST"])
def open_pos_shift():
    from smartstock import pos_register
    return _guard(lambda: pos_register.open_shift(_body()))


@frappe.whitelist(methods=["POST"])
def record_pos_movement():
    from smartstock import pos_register
    return _guard(lambda: pos_register.record_movement(_body()))


@frappe.whitelist(methods=["POST"])
def complete_checkout():
    from smartstock import pos_register
    return _guard(lambda: pos_register.complete_checkout(_body()))


@frappe.whitelist(methods=["POST"])
def close_pos_shift():
    from smartstock import pos_register
    return _guard(lambda: pos_register.close_shift(_body()))
