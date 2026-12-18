"""SS-07 (#43): customers, quotes, sales orders and amendments."""

import unittest
from datetime import date

from smartstock.sales_policy import (
    Customer,
    DeliveryAddress,
    FulfillmentState,
    Quote,
    SalesError,
    SalesLine,
    amend_order,
    approve_quote,
    cancel_quantity,
    check_credit,
    create_sales_order,
    order_from_quote,
    plan_allocation,
    propose_substitution,
    reserve,
    revise_quote,
    ship,
    stage,
    validate_seller_import,
)

ON = date(2026, 12, 18)
HOME = DeliveryAddress("addr-home", "Home", "1 Main St", "Berlin")
OFFICE = DeliveryAddress("addr-office", "Office", "2 Work Ave", "Berlin")


def individual(**kw):
    return Customer("cust-1", "individual", "Ada", addresses=(HOME, OFFICE), **kw)


def business(**kw):
    kw.setdefault("tax_id", "DE123456789")
    return Customer("cust-2", "business", "Acme GmbH", addresses=(OFFICE,), **kw)


def quote(**kw):
    return Quote("Q-1", "cust-1", (SalesLine("gpu-4070", 2, 50000),),
                 issued_on=ON, expires_on=date(2026, 12, 31), **kw)


class CustomerTest(unittest.TestCase):
    def test_individual_and_business_customers(self):
        self.assertEqual(individual().kind, "individual")
        self.assertEqual(business().tax_id, "DE123456789")
        with self.assertRaises(SalesError):  # business needs a tax id
            Customer("cust-3", "business", "NoTax", addresses=(HOME,))
        with self.assertRaises(SalesError):
            Customer("cust-3", "alien", "X")

    def test_multiple_delivery_addresses(self):
        customer = individual()
        self.assertEqual(customer.address("addr-office").city, "Berlin")
        with self.assertRaises(SalesError):  # not this customer's address
            customer.address("addr-elsewhere")
        with self.assertRaises(SalesError):  # duplicate ids
            Customer("c", "individual", "A", addresses=(HOME, HOME))

    def test_suspended_membership_blocks_orders_and_quotes(self):
        suspended = individual(membership_status="suspended")
        with self.assertRaises(SalesError):
            create_sales_order(order_id="SO-1", customer=suspended, channel="store",
                               delivery_address_id="addr-home",
                               lines=(SalesLine("A-1", 1, 100),))
        with self.assertRaises(SalesError):
            approve_quote(quote(), suspended, on=ON)

    def test_credit_limit_with_deposit_and_outstanding(self):
        customer = business(credit_limit_cents=100000)
        ok = check_credit(customer, outstanding_cents=60000,
                          order_total_cents=50000, deposit_cents=10000)
        self.assertTrue(ok.allowed)  # exposure exactly 100000
        over = check_credit(customer, outstanding_cents=60000, order_total_cents=50000)
        self.assertFalse(over.allowed)
        self.assertEqual(over.reason, "credit_limit_exceeded")
        # Prepaid-only customer (limit 0) passes only fully deposited.
        self.assertTrue(check_credit(individual(), outstanding_cents=0,
                                     order_total_cents=5000,
                                     deposit_cents=5000).allowed)
        with self.assertRaises(SalesError):
            create_sales_order(order_id="SO-2", customer=customer, channel="phone",
                               delivery_address_id="addr-office",
                               lines=(SalesLine("A-1", 1, 200000),))


class QuoteTest(unittest.TestCase):
    def test_expiring_quote_cannot_be_approved_or_converted_late(self):
        with self.assertRaises(SalesError):
            approve_quote(quote(), individual(), on=date(2027, 1, 1))
        approved = approve_quote(quote(), individual(), on=ON)
        with self.assertRaises(SalesError):
            order_from_quote(approved, order_id="SO-1", customer=individual(),
                             channel="store", delivery_address_id="addr-home",
                             on=date(2027, 1, 1))

    def test_versioned_quote_revision_supersedes_old(self):
        superseded, revised = revise_quote(
            quote(), lines=(SalesLine("gpu-4070", 3, 49000),),
            expires_on=date(2027, 1, 15), on=date(2026, 12, 20))
        self.assertEqual((superseded.status, superseded.version), ("superseded", 1))
        self.assertEqual((revised.status, revised.version), ("draft", 2))
        self.assertEqual(revised.total_cents, 147000)
        with self.assertRaises(SalesError):  # superseded cannot be revised again
            revise_quote(superseded, lines=(SalesLine("A-1", 1, 1),),
                         expires_on=date(2027, 2, 1), on=ON)

    def test_approved_quote_price_preserved_vs_catalog_change(self):
        approved = approve_quote(quote(), individual(), on=ON)
        order = order_from_quote(
            approved, order_id="SO-1", customer=individual(), channel="messaging",
            delivery_address_id="addr-home", on=ON,
            catalog_prices_cents={"GPU-4070": 70000}, deposit_cents=100000)
        self.assertEqual(order.lines[0].unit_price_cents, 50000)  # not 70000
        self.assertEqual(order.total_cents, 100000)

    def test_draft_quote_cannot_become_order(self):
        with self.assertRaises(SalesError):
            order_from_quote(quote(), order_id="SO-1", customer=individual(),
                             channel="store", delivery_address_id="addr-home", on=ON)


class IntakeTest(unittest.TestCase):
    def test_multichannel_intake_one_workflow(self):
        for channel in ("store", "phone", "messaging"):
            order = create_sales_order(
                order_id=f"SO-{channel}", customer=individual(), channel=channel,
                delivery_address_id="addr-office",
                lines=(SalesLine("A-1", 1, 100),), deposit_cents=100)
            self.assertEqual(order.channel, channel)
            self.assertEqual(order.status, "confirmed")
        with self.assertRaises(SalesError):  # unknown channel, same gate
            create_sales_order(order_id="SO-x", customer=individual(),
                               channel="carrier-pigeon",
                               delivery_address_id="addr-home",
                               lines=(SalesLine("A-1", 1, 100),), deposit_cents=100)

    def test_invalid_quantities_rejected_everywhere(self):
        for bad in (0, -1, 1.5, True, "2", None):
            with self.assertRaises(SalesError):
                SalesLine("A-1", bad, 100)
        with self.assertRaises(SalesError):
            plan_allocation(0, 5)
        with self.assertRaises(SalesError):
            reserve(FulfillmentState(ordered=5), 0, available=5)


class FulfillmentTest(unittest.TestCase):
    def test_partial_availability_backorders_remainder(self):
        state = plan_allocation(ordered=5, available=3)
        self.assertEqual((state.reserved, state.backordered), (3, 2))
        state = reserve(state, 1, available=1)  # replenishment arrives
        self.assertEqual((state.reserved, state.backordered), (4, 1))
        with self.assertRaises(SalesError):  # cannot reserve what does not exist
            reserve(state, 1, available=0)

    def test_reserved_staged_shipped_are_distinct(self):
        state = FulfillmentState(ordered=5, reserved=4)
        with self.assertRaises(SalesError):  # ship before staging
            ship(state, 1)
        state = stage(state, 3)
        self.assertEqual((state.reserved, state.staged, state.shipped,
                          state.backordered), (1, 3, 0, 1))
        state = ship(state, 2)
        self.assertEqual((state.reserved, state.staged, state.shipped,
                          state.backordered), (1, 1, 2, 1))
        with self.assertRaises(SalesError):  # buckets cannot exceed ordered
            FulfillmentState(ordered=2, reserved=2, staged=1)

    def test_partial_cancellation_after_partial_delivery(self):
        state = FulfillmentState(ordered=5, reserved=1, staged=1, shipped=2)
        result = cancel_quantity(state, 2)  # backordered 1 + reserved 1
        self.assertEqual(result.state.shipped, 2)  # delivery untouched
        self.assertEqual(result.state.cancelled, 2)
        self.assertEqual(result.state.staged, 1)  # still fulfilable
        self.assertEqual(result.released_reserved, 1)
        self.assertEqual(result.return_to_shelf, 0)
        # Cancelling into staged quantity demands physical return control.
        result2 = cancel_quantity(result.state, 1)
        self.assertEqual(result2.return_to_shelf, 1)
        with self.assertRaises(SalesError):  # shipped can never be cancelled
            cancel_quantity(result2.state, 1)


class SubstitutionAndAmendmentTest(unittest.TestCase):
    def test_substitution_requires_consent_even_at_zero_price_diff(self):
        with self.assertRaises(SalesError):
            propose_substitution(original_sku="A-1", substitute_sku="A-2",
                                 quantity=1, original_unit_price_cents=1000,
                                 substitute_unit_price_cents=1000)  # zero diff
        sub = propose_substitution(
            original_sku="A-1", substitute_sku="A-2", quantity=2,
            original_unit_price_cents=1000, substitute_unit_price_cents=1000,
            customer_consent=True, consent_reference="msg-42")
        self.assertEqual(sub.price_difference_cents, 0)
        with self.assertRaises(SalesError):  # consent flag without reference
            propose_substitution(original_sku="A-1", substitute_sku="A-2",
                                 quantity=1, original_unit_price_cents=1000,
                                 substitute_unit_price_cents=900,
                                 customer_consent=True)

    def test_amendment_versioning_after_deposit_goes_to_finance(self):
        order = create_sales_order(
            order_id="SO-1", customer=business(credit_limit_cents=500000),
            channel="store", delivery_address_id="addr-office",
            lines=(SalesLine("A-1", 2, 10000),), deposit_cents=10000)
        result = amend_order(order, lines=(SalesLine("A-1", 3, 10000),))
        self.assertEqual(result.order.version, 2)
        self.assertEqual(result.previous_version, 1)
        self.assertEqual(result.total_difference_cents, 10000)
        self.assertEqual(result.advance_payment_difference_cents, 10000)
        self.assertTrue(result.finance_action_required)
        self.assertEqual(result.order.status, "amended_pending_finance")
        # Downward amendment: Finance owes a refund/credit.
        down = amend_order(result.order, lines=(SalesLine("A-1", 1, 10000),))
        self.assertEqual(down.advance_payment_difference_cents, -20000)
        self.assertTrue(down.finance_action_required)

    def test_amendment_without_deposit_and_below_delivered(self):
        order = create_sales_order(
            order_id="SO-1", customer=individual(), channel="phone",
            delivery_address_id="addr-home", lines=(SalesLine("A-1", 1, 100),),
            deposit_cents=100)
        no_deposit = amend_order(
            create_sales_order(order_id="SO-2",
                               customer=business(credit_limit_cents=999999),
                               channel="store", delivery_address_id="addr-office",
                               lines=(SalesLine("A-1", 1, 100),)),
            lines=(SalesLine("A-1", 2, 100),))
        self.assertFalse(no_deposit.finance_action_required)
        self.assertEqual(no_deposit.advance_payment_difference_cents, 0)
        with self.assertRaises(SalesError):  # cannot amend below delivered qty
            amend_order(order, lines=(SalesLine("A-1", 1, 100),),
                        delivered_quantity=2)


class SellerImportTest(unittest.TestCase):
    def payload(self, orders, import_id="IMP-1"):
        return {"import_id": import_id, "orders": orders}

    def good(self, ref="EXT-1"):
        return {"external_ref": ref, "customer_id": "cust-1", "channel": "messaging",
                "lines": [{"sku": "a-1", "quantity": 2, "unit_price_cents": 100}]}

    def test_malformed_structure_rejected_before_writes(self):
        for bad in (None, [], {"orders": []}, {"import_id": "X"},
                    {"import_id": "X", "orders": "nope"}, {"import_id": "", "orders": []}):
            result = validate_seller_import(bad)
            self.assertFalse(result.structure_valid)
            self.assertFalse(result.writes_allowed)
            self.assertEqual(result.accepted, ())

    def test_invalid_orders_isolated_valid_ones_accepted(self):
        bad_qty = self.good("EXT-2")
        bad_qty["lines"] = [{"sku": "A-1", "quantity": 0, "unit_price_cents": 100}]
        bad_channel = self.good("EXT-3")
        bad_channel["channel"] = "fax"
        result = validate_seller_import(
            self.payload([self.good(), bad_qty, bad_channel, "garbage"]))
        self.assertTrue(result.writes_allowed)
        self.assertEqual([o["external_ref"] for o in result.accepted], ["EXT-1"])
        self.assertEqual(len(result.exceptions), 3)
        self.assertIn("invalid_quantity", result.exceptions[0].errors)
        self.assertIn("invalid_channel", result.exceptions[1].errors)

    def test_duplicate_import_rejected_wholesale(self):
        result = validate_seller_import(self.payload([self.good()]),
                                        seen_import_ids=("IMP-1",))
        self.assertTrue(result.duplicate)
        self.assertFalse(result.writes_allowed)
        self.assertEqual(result.accepted, ())

    def test_duplicate_external_ref_isolated(self):
        result = validate_seller_import(
            self.payload([self.good("EXT-1"), self.good("EXT-1"), self.good("EXT-9")]),
            seen_external_refs=("EXT-9",))
        self.assertEqual([o["external_ref"] for o in result.accepted], ["EXT-1"])
        self.assertEqual(len(result.exceptions), 2)
        self.assertTrue(all("duplicate_external_ref" in e.errors
                            for e in result.exceptions))


if __name__ == "__main__":
    unittest.main()
