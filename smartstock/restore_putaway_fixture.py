"""Populate and verify one synthetic put-away transfer in the restore rehearsal."""

import re
from decimal import Decimal

import frappe

from smartstock.fixture_data import COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A, SINGLE_RECEIVER, WAREHOUSE_A1
from smartstock.putaway_movement import verified_putaway_movement
from smartstock.putaway_register import DOCTYPE, FIELDS, operation_key, recover_registered_putaway
from smartstock.putaway_route import PutAwayRoute
from smartstock.receiving import CompanyProduct, ReceivingAccess
from smartstock.restore_supplier_evidence import fingerprint_rows
from smartstock.supplier_purchase_receipt_evidence import ExpectedReceiptLine, verified_native_receipt_lines


REF = "d682c845-fbd0-405c-811f-20ac084fbec9"
SUPPLIER = "SmartStock synthetic put-away restore supplier"
SOURCE = r"fixture-[a-z0-9-]+-a\.smartstock\.localhost"
TARGET = r"restore-[a-z0-9-]+\.smartstock\.localhost"


def _fixture_scope():
    company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
    group = frappe.db.get_value("SmartStock Warehouse", {"name": WAREHOUSE_A1, "company": COMPANY_A}, "warehouse")
    leaf = frappe.db.get_value("SmartStock Location", {"name": LOCATION_A1_A01, "warehouse": WAREHOUSE_A1}, "erpnext_warehouse")
    product = frappe.db.get_value("SmartStock Company Product", {"name": PRODUCT_A, "company": COMPANY_A}, ["sku", "item"], as_dict=True)
    if company != "Fixture Company A" or not leaf or not group or not product:
        raise ValueError("The synthetic put-away warehouse and product were not found.")
    if frappe.db.get_value("Warehouse", {"name": leaf, "company": company, "is_group": 0}, "parent_warehouse") != group:
        raise ValueError("The synthetic shelf is outside its assigned warehouse.")
    item = frappe.db.get_value("Item", product.item, ["stock_uom", "has_serial_no", "has_batch_no"], as_dict=True)
    if not item or not item.stock_uom or item.has_serial_no or item.has_batch_no:
        raise ValueError("This restore fixture requires ordinary stock.")
    access = ReceivingAccess(SINGLE_RECEIVER, "", COMPANY_A, company, WAREHOUSE_A1, group,
                             CompanyProduct(PRODUCT_A, product.sku, product.item))
    return access, leaf, item.stock_uom


def seed_putaway():
    if not re.fullmatch(SOURCE, frappe.local.site):
        raise ValueError("Put-away seed is permitted only on a disposable source fixture site.")
    access, shelf, unit = _fixture_scope()
    key = operation_key(COMPANY_A, REF)
    if frappe.db.exists(DOCTYPE, {"company": COMPANY_A, "operation_key": key}):
        putaway_snapshot()
        return

    parent_label = frappe.db.get_value("Warehouse", access.erpnext_warehouse, "warehouse_name")
    hold = frappe.get_doc({"doctype": "Warehouse", "company": access.erpnext_company,
                           "warehouse_name": f"{parent_label} Incoming Hold",
                           "parent_warehouse": access.erpnext_warehouse, "is_group": 0}).insert(ignore_permissions=True)
    if frappe.db.exists("SmartStock Location", {"erpnext_warehouse": hold.name}):
        raise ValueError("Restore fixture hold is unexpectedly mapped to saleable inventory.")
    supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": SUPPLIER, "supplier_type": "Company",
                               "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
                               }).insert(ignore_permissions=True)
    item = access.product.erpnext_item
    receipt = frappe.get_doc({"doctype": "Purchase Receipt", "company": access.erpnext_company, "supplier": supplier.name,
                              "currency": "EUR", "conversion_rate": 1,
                              "items": [{"item_code": item, "qty": 4, "received_qty": 4, "rate": 10, "warehouse": hold.name,
                                         "uom": unit, "stock_uom": unit, "conversion_factor": 1}]})
    receipt.flags.ignore_permissions = True
    receipt.insert()
    receipt.submit()
    move = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": access.erpnext_company,
                           "items": [{"item_code": item, "qty": 2, "s_warehouse": hold.name, "t_warehouse": shelf}]})
    move.flags.ignore_permissions = True
    move.insert()
    move.submit()
    route = PutAwayRoute(access, hold.name, LOCATION_A1_A01, shelf)
    checked = verified_putaway_movement(route, move.name, 2)
    frappe.get_doc({"doctype": DOCTYPE, "company": COMPANY_A, "operation_ref": REF, "operation_key": key,
                    "product": PRODUCT_A, "warehouse": WAREHOUSE_A1, "location": LOCATION_A1_A01,
                    "incoming_hold": hold.name, "shelf": shelf, "source_receipt": receipt.name,
                    "source_detail": receipt.items[0].name, "quantity": 2, "stock_entry": checked.voucher,
                    "stock_entry_detail": checked.child, "actor": SINGLE_RECEIVER}).insert(ignore_permissions=True)
    putaway_snapshot()
    frappe.db.commit()


def putaway_snapshot():
    if not re.fullmatch(f"{SOURCE}|{TARGET}", frappe.local.site):
        raise ValueError("Put-away snapshots require a disposable source or restored site.")
    access, shelf, _ = _fixture_scope()
    rows = frappe.get_all(DOCTYPE, filters={"company": COMPANY_A, "operation_key": operation_key(COMPANY_A, REF)},
                          fields=[*FIELDS, "name", "actor"])
    if len(rows) != 1 or rows[0].actor != SINGLE_RECEIVER:
        raise ValueError("Expected one populated put-away record for the synthetic operator.")
    row = rows[0]
    company = access.erpnext_company
    hold = frappe.db.get_value("Warehouse", {"name": row.incoming_hold, "company": company,
                                              "is_group": 0, "disabled": 0}, "parent_warehouse")
    if hold != access.erpnext_warehouse or frappe.db.exists("SmartStock Location", {"erpnext_warehouse": row.incoming_hold}):
        raise ValueError("The incoming hold no longer belongs to the same isolated synthetic group.")
    supplier = frappe.db.get_value("Supplier", {"supplier_name": SUPPLIER}, "name")
    source = verified_native_receipt_lines(access, row.source_receipt, supplier, row.incoming_hold,
                                          [ExpectedReceiptLine(PRODUCT_A, 4, Decimal(10))])
    if len(source) != 1 or source[0].receipt_line_id != row.source_detail:
        raise ValueError("The original receipt line no longer matches the synthetic register.")
    route = PutAwayRoute(access, row.incoming_hold, LOCATION_A1_A01, shelf)
    move = recover_registered_putaway(route, REF, row.source_receipt, row.source_detail, 2)
    if not move or move.voucher != row.stock_entry:
        raise ValueError("The original put-away transfer was not recovered.")
    remaining = frappe.db.get_value("Bin", {"item_code": access.product.erpnext_item, "warehouse": row.incoming_hold}, "actual_qty")
    if remaining is None or Decimal(str(remaining)) != Decimal(2):
        raise ValueError("Expected two units to remain on the synthetic incoming bench.")
    return fingerprint_rows(rows)


RACE_SOURCE = "fixture-putaway-race-ci-a.smartstock.localhost"
RACE_RESTORED = r"restore-putaway-race-ci-[a-z0-9]+\.smartstock\.localhost"


def putaway_race_snapshot():
    """Verify the single additional race winner on the exact disposable source or restore."""
    site = frappe.local.site
    if site != RACE_SOURCE and not re.fullmatch(RACE_RESTORED, site):
        return None
    original = putaway_snapshot()
    access, shelf, _ = _fixture_scope()
    seed_ref = operation_key(COMPANY_A, REF)
    filters = {"company": COMPANY_A}
    rows = frappe.get_all(DOCTYPE, filters=filters, fields=[*FIELDS, "name", "actor"])
    seeded = [row for row in rows if row.operation_key == seed_ref]
    winners = [row for row in rows if row.operation_key != seed_ref]
    if len(seeded) != 1 or len(winners) != 1:
        raise ValueError("Expected the seeded transfer and exactly one race winner.")
    seed, winner = seeded[0], winners[0]
    if (winner.source_receipt != seed.source_receipt or winner.source_detail != seed.source_detail
        or winner.incoming_hold != seed.incoming_hold or winner.location != LOCATION_A1_A01
        or winner.stock_entry == seed.stock_entry or winner.quantity != 2):
        raise ValueError("The race winner does not match the original receipt's remaining two units.")
    route = PutAwayRoute(access, seed.incoming_hold, LOCATION_A1_A01, shelf)
    move = recover_registered_putaway(route, winner.operation_ref, seed.source_receipt, seed.source_detail, 2)
    if not move or move.voucher != winner.stock_entry or move.child != winner.stock_entry_detail:
        raise ValueError("The restored race winner does not match its native movement.")
    return {"seed": original, "winner": fingerprint_rows(winners)}


OPERATOR_PREVIEW_SITE = "fixture-putaway-preview-ci-a.smartstock.localhost"
OPERATOR_SOURCE_KEY = "49d5763c-4c48-428e-ac84-b0e319e55d80"
OPERATOR_TRACKED_PRODUCT = "a0000000-0000-4000-8002-000000000099"


def _operator_preview_scope():
    if frappe.local.site != OPERATOR_PREVIEW_SITE or frappe.conf.get("allow_tests") is not True:
        raise ValueError("This read-only HTTP rehearsal requires its dedicated disposable site.")
    return _fixture_scope()


def prepare_operator_preview():
    """Seed one synthetic receipt/move and return only server-side site settings for CI."""
    from smartstock.putaway_preview import SOURCE_PROFILE
    from smartstock.putaway_route import ROUTE_PROFILE

    access, _, _ = _operator_preview_scope()
    seed_putaway()
    row = frappe.db.get_value(DOCTYPE, {"company": COMPANY_A, "operation_key": operation_key(COMPANY_A, REF)},
                             ["incoming_hold", "source_receipt", "source_detail"], as_dict=True)
    supplier = frappe.db.get_value("Supplier", {"supplier_name": SUPPLIER}, "name")
    if not row or not supplier:
        raise ValueError("The test receipt source cannot be verified.")
    # Catalog setup only: the isolated tracked item has no receipt, serial numbers,
    # balances or movement. It must never be treated as the ordinary fixture item.
    from smartstock.fixtures import _record

    frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
    item = _record("Item", "SS-SYNTHETIC-PUTAWAY-SERIAL", item_code="SS-SYNTHETIC-PUTAWAY-SERIAL",
                   item_name="Synthetic tracked put-away boundary",
                   item_group=frappe.db.get_value("Item Group", {"is_group": 0}), stock_uom="Nos",
                   is_stock_item=1, has_serial_no=1, has_batch_no=0, disabled=0)
    _record("SmartStock Company Product", OPERATOR_TRACKED_PRODUCT, company=COMPANY_A, sku="PUTAWAY-TRACKED-CI",
            item=item, unit_code="pcs", active=1)
    frappe.db.commit()
    return {ROUTE_PROFILE: {access.company_id: {access.warehouse_id: row.incoming_hold}},
            SOURCE_PROFILE: {access.company_id: {access.warehouse_id: {OPERATOR_SOURCE_KEY: {
                "product": PRODUCT_A, "receipt": row.source_receipt, "detail": row.source_detail,
                "supplier": supplier, "accepted_quantity": 4, "unit_rate": "10",
            }}}}}


def operator_preview_snapshot():
    """Compare fixture native counts and exact transfer evidence before and after HTTP reads."""
    access, shelf, _ = _operator_preview_scope()
    scope = {"company": access.erpnext_company}
    alternate = frappe.db.get_value("SmartStock Location", {"name": LOCATION_A1_B03, "warehouse": WAREHOUSE_A1,
                                                            "location_code": "B-03", "active": 1}, "erpnext_warehouse")
    if not alternate or alternate == shelf:
        raise ValueError("Expected the fixture's separate B-03 shelf.")
    return {"registered_transfer": putaway_snapshot(),
            "stock_entries": frappe.db.count("Stock Entry", scope),
            "purchase_receipts": frappe.db.count("Purchase Receipt", scope),
            "purchase_invoices": frappe.db.count("Purchase Invoice", scope),
            "ledger_entries": frappe.db.count("Stock Ledger Entry", scope),
            "shelf_balance": str(frappe.db.get_value("Bin", {"item_code": access.product.erpnext_item,
                                                           "warehouse": shelf}, "actual_qty") or 0),
            "alternate_shelf_balance": str(frappe.db.get_value("Bin", {"item_code": access.product.erpnext_item,
                                                                     "warehouse": alternate}, "actual_qty") or 0)}



def verify_operator_preview_ready():
    """Separate a bad fixture profile from stale HTTPS worker configuration."""
    from smartstock.putaway_preview import list_putaway_operator_fixture_sources, putaway_operator_fixture_preview
    from smartstock.test_invitations import acting_as

    _operator_preview_scope()
    with acting_as(SINGLE_RECEIVER):
        scope = (COMPANY_A, WAREHOUSE_A1, PRODUCT_A, LOCATION_A1_A01)
        sources = list_putaway_operator_fixture_sources(*scope)
        quantities = putaway_operator_fixture_preview(
            *scope, source_key=OPERATOR_SOURCE_KEY, review_key="11ebb023-5e10-4da3-bd67-f82ff682e040",
        )
    if ([row["receiptLineKey"] for row in sources["choices"]] != [OPERATOR_SOURCE_KEY]
        or tuple(quantities[key] for key in ("heldQuantity", "receiptRemaining", "shelfAvailable")) != (2, 2, 2)):
        raise ValueError("The initialized preview does not match the expected fixture evidence.")
    print("PASS put-away config and exact source read validated in a fresh fixture process", flush=True)
