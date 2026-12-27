"""Opt-in, disposable verification of two put-away attempts against one receipt line."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import frappe

from smartstock.access import AccessError
from smartstock.fixture_data import (
    BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, LOCATION_A2_A01, PRODUCT_A, SINGLE_RECEIVER, WAREHOUSE_A1,
)
from smartstock.putaway_register import DOCTYPE, operation_key
from smartstock.putaway_rehearsal import post_putaway_rehearsal
from smartstock.putaway_route import ROUTE_PROFILE
from smartstock.restore_putaway_fixture import REF as SEED_REFERENCE
from smartstock.restore_putaway_fixture import _fixture_scope, seed_putaway


SITE = "fixture-putaway-race-ci-a.smartstock.localhost"


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _scope():
    _require(frappe.local.site == SITE, "This concurrency check requires its dedicated disposable site.")
    _require(frappe.conf.get("allow_tests") is True, "The disposable site must explicitly allow tests.")
    access, shelf, unit = _fixture_scope()
    _require(access.erpnext_company == "Fixture Company A", "Expected the synthetic Company A.")
    return access, shelf, unit


def _native_counts(company):
    return (
        frappe.db.count("Purchase Receipt", {"company": company, "docstatus": 1}),
        frappe.db.count("Purchase Invoice", {"company": company, "docstatus": 1}),
        frappe.db.count("Stock Entry", {"company": company, "docstatus": 1, "stock_entry_type": "Material Transfer"}),
    )


def _on_hand(item, warehouse):
    value = frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty")
    return Decimal(str(value or 0))


def _signed_in_fixture_actor(actor):
    _require(frappe.local.site == SITE and frappe.conf.get("allow_tests") is True and
             actor in (SINGLE_RECEIVER, BOTH_RECEIVER), "Sign-in is restricted to the two assigned disposable test actors.")
    # Reuse the normal receiving integration session, including its matching sid cookie.
    from smartstock.test_receiving import signed_in_as

    return signed_in_as(actor)


def _attempt(site, sites_path, profile, source, actor, ref, gate, *, location_id=LOCATION_A1_A01):
    _require(site == SITE, "Refusing a worker outside the disposable put-away site.")
    try:
        frappe.init(site=site, sites_path=sites_path)
        frappe.connect()
        _scope()
        frappe.flags.in_test = True
        get_value = frappe.db.get_value

        def arrive_before_company_lock(*args, **kwargs):
            if args[:3] == ("SmartStock Company", COMPANY_A, "name") and kwargs.get("for_update"):
                gate.wait(timeout=30)
            return get_value(*args, **kwargs)

        with _signed_in_fixture_actor(actor), patch.dict(frappe.conf, profile), patch.object(
            frappe.local.db, "get_value", side_effect=arrive_before_company_lock
        ):
            move = post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, PRODUCT_A, location_id, ref, **source)
            # The real test-session cleanup rolls back; explicitly commit the worker response first.
            frappe.db.commit()
        return actor, ref, move, None
    except AccessError as error:
        frappe.db.rollback()
        return actor, ref, None, error.code
    finally:
        frappe.destroy()


def verify():
    scope = _scope()
    # Frappe v16 exposes the test environment separately from per-thread flags.
    # Set it only for this process after the exact fixture and config checks.
    with patch.object(frappe, "in_test", True):
        _verify(scope)


def _verify(scope):
    access, shelf, unit = scope
    seed_putaway()
    company = access.erpnext_company
    item = access.product.erpnext_item
    seed = frappe.db.get_value(DOCTYPE, {"company": COMPANY_A, "operation_key": operation_key(COMPANY_A, SEED_REFERENCE)},
                               ["incoming_hold", "source_receipt", "stock_entry"], as_dict=True)
    _require(bool(seed and seed.incoming_hold and seed.source_receipt), "Expected the partly moved receipt A.")
    hold = seed.incoming_hold
    _require(_on_hand(item, hold) == 2, "Receipt A should have two of its four original units left.")
    source_a = frappe.get_doc("Purchase Receipt", seed.source_receipt)
    source = {"receipt": source_a.name, "receipt_detail": source_a.items[0].name, "supplier": source_a.supplier,
              "accepted_quantity": 4, "unit_rate": Decimal(10), "quantity": 2}
    profile = {ROUTE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold}}}
    seed_counts = _native_counts(company)
    seed_user, seed_test = frappe.session.user, frappe.flags.in_test
    try:
        frappe.flags.in_test = True
        with _signed_in_fixture_actor(SINGLE_RECEIVER), patch.dict(frappe.conf, profile):
            readback = post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, PRODUCT_A, LOCATION_A1_A01, SEED_REFERENCE, **source)
        _require(readback.voucher == seed.stock_entry and _native_counts(company) == seed_counts and _on_hand(item, hold) == 2,
                 "Exact retry of the first two units must recover the same transfer without consuming another two.")
    finally:
        frappe.db.rollback()
        frappe.flags.in_test = seed_test
        frappe.set_user(seed_user)

    source_b = frappe.get_doc({
        "doctype": "Purchase Receipt", "company": company, "supplier": source_a.supplier,
        "currency": source_a.currency, "conversion_rate": 1,
        "items": [{"item_code": item, "qty": 2, "received_qty": 2, "rate": 10, "warehouse": hold,
                   "uom": unit, "stock_uom": unit, "conversion_factor": 1}],
    })
    source_b.flags.ignore_permissions = True
    source_b.insert()
    source_b.submit()
    before = _native_counts(company)
    held_before, shelf_before = _on_hand(item, hold), _on_hand(item, shelf)
    _require(held_before == 4, "Fixture must have enough pooled bench stock for both attempts but only two from receipt A.")
    frappe.db.commit()
    site, sites_path = frappe.local.site, frappe.local.sites_path
    gate = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(_attempt, site, sites_path, profile, source, actor, str(uuid4()), gate)
                 for actor in (SINGLE_RECEIVER, BOTH_RECEIVER)]
        results = [task.result(timeout=120) for task in tasks]

    winners = [result for result in results if result[2] is not None]
    _require(len(winners) == 1 and [result[3] for result in results if result[2] is None] == ["putaway_quantity_unavailable"],
             f"Expected one committed transfer and one receipt-line refusal: {results!r}")
    actor, reference, movement, _ = winners[0]
    # A fresh transaction sees the committed movement and register from the workers.
    frappe.db.rollback()
    filters = {"company": COMPANY_A, "source_receipt": source["receipt"], "source_detail": source["receipt_detail"]}
    rows = frappe.get_all(DOCTYPE, filters=filters, fields=["actor", "operation_ref", "stock_entry", "quantity"])
    won = [row for row in rows if row.operation_ref == reference]
    historical = [row for row in rows if row.operation_ref == SEED_REFERENCE]
    _require(len(rows) == 2 and len(historical) == 1 and historical[0].stock_entry == seed.stock_entry
             and len(won) == 1 and won[0].actor == actor and won[0].stock_entry == movement.voucher
             and Decimal(str(won[0].quantity)) == 2,
             "Exactly one new durable register must coexist with the verified original transfer.")
    _require(_native_counts(company) == (before[0], before[1], before[2] + 1),
             "The race must create exactly one transfer and no Purchase Receipt or Purchase Invoice.")
    _require(_on_hand(item, hold) == held_before - 2 and _on_hand(item, shelf) == shelf_before + 2,
             "Receipt B's two units must remain on the bench.")
    _require(frappe.db.count(DOCTYPE, {"company": COMPANY_A, "source_receipt": source_b.name}) == 0,
             "The competing attempts must never post against receipt B.")

    old_user, old_test = frappe.session.user, frappe.flags.in_test
    try:
        frappe.flags.in_test = True
        with _signed_in_fixture_actor(actor), patch.dict(frappe.conf, profile):
            replay = post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, PRODUCT_A, LOCATION_A1_A01, reference, **source)
        _require(replay == movement and _native_counts(company) == (before[0], before[1], before[2] + 1),
                 "Exact recovery must reuse the winning transfer with no additional native posting.")
    finally:
        frappe.db.rollback()
        frappe.flags.in_test = old_test
        frappe.set_user(old_user)
    print("PASS two native put-away attempts: one durable transfer, receipt B intact, exact replay, no receipt or bill", flush=True)

def verify_split():
    scope = _scope()
    with patch.object(frappe, "in_test", True):
        _verify_split(scope)


def _verify_split(scope):
    # Run only after the original race and its read-only restore have completed.
    from smartstock.restore_putaway_fixture import putaway_race_snapshot

    _require(putaway_race_snapshot() is not None, "Run the dedicated race before this split-shelf check.")
    access, shelf_a, _ = scope
    company, item = access.erpnext_company, access.product.erpnext_item
    seed = frappe.db.get_value(DOCTYPE, {"company": COMPANY_A, "operation_key": operation_key(COMPANY_A, SEED_REFERENCE)},
                               ["incoming_hold", "source_receipt"], as_dict=True)
    hold = seed.incoming_hold
    receipt_a = frappe.get_doc("Purchase Receipt", seed.source_receipt)
    others = frappe.get_all(
        "Purchase Receipt", filters={"name": ["!=", receipt_a.name], "company": company,
                                     "supplier": receipt_a.supplier, "docstatus": 1},
        pluck="name",
    )
    _require(len(others) == 1, "Expected the single untouched receipt B staged for this synthetic race.")
    receipt_b = frappe.get_doc("Purchase Receipt", others[0])
    _require(len(receipt_b.items) == 1, "Expected one line on receipt B.")
    source = {"receipt": receipt_b.name, "receipt_detail": receipt_b.items[0].name, "supplier": receipt_b.supplier,
              "accepted_quantity": 2, "unit_rate": Decimal(10), "quantity": 1}
    shelf_b = frappe.db.get_value("SmartStock Location", {"name": LOCATION_A1_B03, "warehouse": WAREHOUSE_A1,
                                                         "active": 1}, "erpnext_warehouse")
    _require(bool(shelf_b) and shelf_b != shelf_a, "The fixture needs two distinct authorized destination shelves.")
    _require(_on_hand(item, hold) == 2 and not frappe.db.exists(DOCTYPE, {"company": COMPANY_A, "source_receipt": receipt_b.name}),
             "Only the untouched two units of receipt B may be moved.")
    profile = {ROUTE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold}}}
    before = _native_counts(company)
    shelf_a_before, shelf_b_before = _on_hand(item, shelf_a), _on_hand(item, shelf_b)
    old_rows = frappe.db.count(DOCTYPE, {"company": COMPANY_A, "source_receipt": receipt_a.name})
    wrong_warehouse_ref = str(uuid4())
    with _signed_in_fixture_actor(BOTH_RECEIVER), patch.dict(frappe.conf, profile):
        try:
            post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, PRODUCT_A, LOCATION_A2_A01, wrong_warehouse_ref, **source)
        except AccessError as error:
            _require(error.code == "putaway_route_unavailable", "Expected denial for a destination outside the source warehouse.")
        else:
            raise RuntimeError("An assigned shelf in a different warehouse cannot be used by this receipt.")
    _require(_native_counts(company) == before and _on_hand(item, hold) == 2 and
             not frappe.db.exists(DOCTYPE, {"company": COMPANY_A, "operation_key": operation_key(COMPANY_A, wrong_warehouse_ref)}),
             "Refusing the foreign warehouse must leave no movement or register row.")
    frappe.db.rollback()
    site, sites_path = frappe.local.site, frappe.local.sites_path
    gate = Barrier(2)
    scopes = ((SINGLE_RECEIVER, LOCATION_A1_A01), (BOTH_RECEIVER, LOCATION_A1_B03))
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [
            pool.submit(_attempt, site, sites_path, profile, source, actor, str(uuid4()), gate, location_id=location_id)
            for actor, location_id in scopes
        ]
        results = [task.result(timeout=120) for task in tasks]
    _require(all(result[2] is not None and result[3] is None for result in results),
             f"Both one-unit transfers to separate shelves must commit: {results!r}")
    _require(results[0][2].voucher != results[1][2].voucher, "Expected a distinct native transfer for each shelf.")
    frappe.db.rollback()
    rows = frappe.get_all(DOCTYPE, filters={"company": COMPANY_A, "source_receipt": receipt_b.name,
                                          "source_detail": source["receipt_detail"]},
                          fields=["actor", "location", "operation_ref", "stock_entry", "quantity"])
    observed = {(row.actor, row.location, row.operation_ref, row.stock_entry, Decimal(str(row.quantity))) for row in rows}
    expected = {(actor, location, result[1], result[2].voucher, Decimal(1))
                for (actor, location), result in zip(scopes, results, strict=True)}
    _require(len(rows) == 2 and observed == expected, "Durable register must tie both transfers to receipt B and their own shelves.")
    _require(_native_counts(company) == (before[0], before[1], before[2] + 2),
             "Splitting one receipt should create two transfers and no purchase receipt or bill.")
    _require((_on_hand(item, hold), _on_hand(item, shelf_a), _on_hand(item, shelf_b)) ==
             (Decimal(0), shelf_a_before + 1, shelf_b_before + 1),
             "Exactly one native unit must reach each shelf.")
    _require(frappe.db.count(DOCTYPE, {"company": COMPANY_A, "source_receipt": receipt_a.name}) == old_rows,
             "Nothing in receipt A's transfer history may change.")
    actor_before, test_before = frappe.session.user, frappe.flags.in_test
    try:
        frappe.flags.in_test = True
        for (actor, location), result in zip(scopes, results, strict=True):
            with _signed_in_fixture_actor(actor), patch.dict(frappe.conf, profile):
                same = post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, PRODUCT_A, location, result[1], **source)
            _require(same == result[2], "Replaying a split line must return its exact native voucher.")
        _require(_native_counts(company) == (before[0], before[1], before[2] + 2), "Replay must not post another movement.")
    finally:
        frappe.db.rollback()
        frappe.flags.in_test = test_before
        frappe.set_user(actor_before)
    print("PASS one receipt to two shelves: cross-warehouse route refused, both transfers verified, exact replay, no receipt or bill", flush=True)
