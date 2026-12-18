"""SS-11 (#47): returns, exchanges and RMA."""

import unittest
from datetime import date

from smartstock.returns_policy import (
    ReturnCase,
    ReturnLedger,
    ReturnPolicy,
    ReturnsError,
    ShipmentLine,
    check_eligibility,
    classify_item,
    create_supplier_rma,
    decide_refund,
    edit_original_document,
    exchange,
    issue_credit_note,
)

EUR = 100
SOLD = date(2026, 12, 1)


def line(**overrides):
    fields = dict(
        shipment_id="SHIP-1", customer_id="cust-1", branch_id="branch-1",
        sku="GPU-4070", quantity=2, unit_price_cents=600 * EUR,
        serials=("SN-1", "SN-2"), invoice_id="INV-1", sold_on=SOLD)
    fields.update(overrides)
    return ShipmentLine(**fields)


def case(shipment=None, **overrides):
    fields = dict(quantity=1, serials=("SN-1",), branch_id="branch-1",
                  requested_by="emp-1", reason="defective")
    fields.update(overrides)
    return ReturnCase("RET-1", shipment or line(), **fields)


def inspected_case(shipment=None, condition="defective",
                   disposition="supplier_rma", **case_overrides):
    result = case(shipment, **case_overrides)
    result.receive(received_by="recv-1")
    spec = {"condition": condition, "disposition": disposition}
    if disposition == "supplier_rma":
        spec["supplier_id"] = "sup-1"
    if disposition == "scrap":
        spec["supervisor"] = "supervisor-1"
    result.inspect({"SN-1": spec}, inspector="insp-1")
    return result


class EligibilityTest(unittest.TestCase):
    def test_eligible_serial_and_remaining_quantity(self):
        result = check_eligibility(
            line(), shipment_id="SHIP-1", quantity=1, serials=("SN-2",),
            already_returned_quantity=1, already_returned_serials=("SN-1",))
        self.assertEqual(result.remaining_quantity, 1)
        self.assertEqual(result.route, "ordinary_return")

    def test_wrong_shipment_and_unrelated_serial_blocked(self):
        with self.assertRaisesRegex(ReturnsError, "shipment_mismatch"):
            check_eligibility(line(), shipment_id="SHIP-9", quantity=1,
                              serials=("SN-1",))
        with self.assertRaisesRegex(ReturnsError, "not_in_original"):
            check_eligibility(line(), shipment_id="SHIP-1", quantity=1,
                              serials=("SN-OTHER",))
        with self.assertRaisesRegex(ReturnsError, "serial_verification"):
            check_eligibility(line(), shipment_id="SHIP-1", quantity=1)

    def test_excess_and_duplicate_serial_blocked(self):
        with self.assertRaisesRegex(ReturnsError, "exceeds_eligible"):
            check_eligibility(line(), shipment_id="SHIP-1", quantity=2,
                              serials=("SN-1", "SN-2"),
                              already_returned_quantity=1,
                              already_returned_serials=("SN-1",))
        with self.assertRaisesRegex(ReturnsError, "duplicate_return_serial"):
            check_eligibility(line(), shipment_id="SHIP-1", quantity=1,
                              serials=("SN-1",),
                              already_returned_serials=("SN-1",))

    def test_lot_and_window_validation(self):
        lot_line = line(serials=(), quantity=5, lot="LOT-A")
        self.assertTrue(check_eligibility(
            lot_line, shipment_id="SHIP-1", quantity=2, lot="LOT-A"))
        with self.assertRaisesRegex(ReturnsError, "lot_mismatch"):
            check_eligibility(lot_line, shipment_id="SHIP-1", quantity=1,
                              lot="LOT-B")
        policy = ReturnPolicy(window_days=14)
        with self.assertRaisesRegex(ReturnsError, "window_expired"):
            check_eligibility(line(), shipment_id="SHIP-1", quantity=1,
                              serials=("SN-1",), policy=policy,
                              requested_on=date(2026, 12, 20))
        self.assertTrue(check_eligibility(
            line(), shipment_id="SHIP-1", quantity=1, serials=("SN-1",),
            policy=policy, requested_on=date(2026, 12, 15)))

    def test_partial_return_allowed(self):
        result = case(quantity=1, serials=("SN-2",))
        self.assertEqual(result.return_value_cents, 600 * EUR)
        self.assertEqual(result.stage, "requested")

    def test_whole_device_component_routes_to_repair_unless_billed(self):
        component = line(component_of_whole_device=True,
                         independently_billed=False)
        result = check_eligibility(component, shipment_id="SHIP-1",
                                   quantity=1, serials=("SN-1",))
        self.assertEqual(result.route, "repair_or_warranty")
        with self.assertRaisesRegex(ReturnsError, "repair_or_warranty"):
            case(component)
        billed = line(component_of_whole_device=True,
                      independently_billed=True)
        self.assertEqual(case(billed).stage, "requested")


class StagesQuarantineInspectionTest(unittest.TestCase):
    def test_stages_distinct_and_ordered(self):
        result = case()
        with self.assertRaisesRegex(ReturnsError, "invalid_return_stage"):
            result.inspect({"SN-1": ("sealed", "restock")}, inspector="i")
        with self.assertRaisesRegex(ReturnsError, "invalid_return_stage"):
            result.credit(actor_role="finance")
        result.receive(received_by="recv-1")
        with self.assertRaisesRegex(ReturnsError, "invalid_return_stage"):
            result.receive(received_by="recv-1")
        result.inspect({"SN-1": ("sealed", "restock")}, inspector="insp-1")
        credit = result.credit(actor_role="finance")
        self.assertEqual(result.stage, "credited")
        self.assertEqual(credit.original_invoice_id, "INV-1")
        refund = result.refund(amount_cents=600 * EUR,
                               policy=ReturnPolicy(window_days=14),
                               paid_cents=1200 * EUR)
        self.assertEqual(refund.net_refund_cents, 600 * EUR)
        self.assertEqual(result.stage, "refunded")

    def test_received_items_quarantined_unavailable(self):
        result = case()
        items = result.receive(received_by="recv-1")
        self.assertEqual(result.stage, "received_quarantined")
        self.assertEqual(items[0].status, "quarantined")
        self.assertFalse(items[0].available_for_sale)

    def test_inspection_dispositions(self):
        for condition, disposition, status in (
                ("sealed", "restock", "restocked"),
                ("opened_ok", "restock", "restocked"),
                ("defective", "repair", "in_repair"),
                ("damaged", "scrap", "scrapped"),
                ("defective", "supplier_rma", "awaiting_supplier_rma")):
            result = inspected_case(condition=condition,
                                    disposition=disposition)
            self.assertEqual(result.items[0].status, status)
            self.assertEqual(result.disposition_summary()[disposition], 1)
            self.assertEqual(result.items[0].available_for_sale,
                             disposition == "restock")

    def test_defective_never_restocks_scrap_needs_supervisor(self):
        result = case()
        item = result.receive(received_by="recv-1")[0]
        with self.assertRaisesRegex(ReturnsError, "must_not_restock"):
            classify_item(item, condition="defective", disposition="restock")
        with self.assertRaisesRegex(ReturnsError, "supervisor"):
            classify_item(item, condition="damaged", disposition="scrap")
        with self.assertRaisesRegex(ReturnsError, "supplier_required"):
            classify_item(item, condition="defective",
                          disposition="supplier_rma")

    def test_every_item_must_be_inspected(self):
        result = case(quantity=2, serials=("SN-1", "SN-2"))
        result.receive(received_by="recv-1")
        with self.assertRaisesRegex(ReturnsError, "inspection_required:SN-2"):
            result.inspect({"SN-1": ("sealed", "restock")}, inspector="i")

    def test_supplier_rma_only_from_classified_items(self):
        result = inspected_case()
        rma = create_supplier_rma(result, rma_id="RMA-1", supplier_id="sup-1",
                                  reason="dead on arrival")
        self.assertEqual((rma.serials, rma.quantity, rma.return_id),
                         (("SN-1",), 1, "RET-1"))
        restocked = inspected_case(condition="sealed", disposition="restock")
        with self.assertRaisesRegex(ReturnsError, "no_items_classified"):
            create_supplier_rma(restocked, rma_id="RMA-2",
                                supplier_id="sup-1", reason="x")


class ExchangeCreditRefundTest(unittest.TestCase):
    def test_exchange_price_difference_customer_pays(self):
        result = inspected_case(condition="opened_ok", disposition="restock")
        swap = exchange(result, new_sale_id="SALE-2",
                        replacement_sku="GPU-4080",
                        replacement_price_cents=900 * EUR)
        self.assertEqual(swap.price_difference_cents, 300 * EUR)
        self.assertEqual((swap.settlement, swap.amount_cents),
                         ("customer_pays", 300 * EUR))
        self.assertEqual((swap.return_id, swap.new_sale_id), ("RET-1", "SALE-2"))
        self.assertEqual(result.stage, "exchanged")

    def test_exchange_refund_due_and_even(self):
        cheaper = exchange(
            inspected_case(condition="sealed", disposition="restock"),
            new_sale_id="SALE-3", replacement_sku="GPU-4060",
            replacement_price_cents=350 * EUR)
        self.assertEqual((cheaper.price_difference_cents, cheaper.settlement,
                          cheaper.amount_cents),
                         (-250 * EUR, "refund_due", 250 * EUR))
        even = exchange(
            inspected_case(condition="sealed", disposition="restock"),
            new_sale_id="SALE-4", replacement_sku="GPU-4070",
            replacement_price_cents=600 * EUR)
        self.assertEqual((even.settlement, even.amount_cents), ("even", 0))
        with self.assertRaisesRegex(ReturnsError, "inspected"):
            exchange(case(), new_sale_id="S", replacement_sku="X",
                     replacement_price_cents=1)

    def test_credit_note_linked_to_original_invoice_finance_only(self):
        result = inspected_case(condition="sealed", disposition="restock")
        with self.assertRaisesRegex(ReturnsError, "finance_role"):
            issue_credit_note(result, actor_role="salesperson")
        credit = issue_credit_note(result, actor_role="finance")
        self.assertEqual((credit.original_invoice_id, credit.amount_cents),
                         ("INV-1", 600 * EUR))

    def test_uninvoiced_return_needs_finance_reconciliation(self):
        result = inspected_case(line(invoice_id=None), condition="sealed",
                                disposition="restock")
        with self.assertRaisesRegex(ReturnsError, "finance_reconciliation"):
            result.credit(actor_role="finance")
        credit = result.credit(actor_role="finance", finance_reconciled=True)
        self.assertIsNone(credit.original_invoice_id)

    def test_exported_closed_period_closed_shift_linked_correction(self):
        for overrides in ({"exported": True}, {"period_closed": True},
                          {"shift_closed": True, "shift_id": "SHIFT-1"}):
            result = inspected_case(line(**overrides), condition="sealed",
                                    disposition="restock")
            with self.assertRaisesRegex(ReturnsError, "correction_period"):
                result.credit(actor_role="finance")
            credit = result.credit(actor_role="finance",
                                   correction_period="2027-01/open-shift")
            self.assertEqual(credit.correction_of, "INV-1")
            self.assertTrue(credit.original_document_preserved)
            with self.assertRaisesRegex(ReturnsError, "preserved"):
                edit_original_document(line(**overrides), amount=1)

    def test_refund_needs_configured_policy_and_caps(self):
        result = inspected_case(condition="sealed", disposition="restock")
        credit = result.credit(actor_role="finance")
        with self.assertRaisesRegex(ReturnsError, "policy_not_configured"):
            decide_refund(credit, amount_cents=1, policy=None,
                          paid_cents=1200 * EUR)
        policy = ReturnPolicy(window_days=14, restocking_fee_cents=20 * EUR)
        with self.assertRaisesRegex(ReturnsError, "exceeds_credit"):
            decide_refund(credit, amount_cents=601 * EUR, policy=policy,
                          paid_cents=1200 * EUR)
        with self.assertRaisesRegex(ReturnsError, "exceeds_amount_paid"):
            decide_refund(credit, amount_cents=600 * EUR, policy=policy,
                          paid_cents=500 * EUR)
        decision = decide_refund(credit, amount_cents=600 * EUR,
                                 policy=policy, paid_cents=1200 * EUR)
        self.assertEqual(decision.net_refund_cents, 580 * EUR)


class CrossBranchDuplicateTest(unittest.TestCase):
    def test_cross_branch_requires_authorized_verification(self):
        with self.assertRaisesRegex(ReturnsError, "cross_branch_verification"):
            case(branch_id="branch-2")
        with self.assertRaisesRegex(ReturnsError, "self_verification"):
            case(branch_id="branch-2", cross_branch_verifier="emp-1")
        verified = case(branch_id="branch-2", cross_branch_verifier="sup-1")
        self.assertEqual(verified.stage, "requested")

    def test_ledger_prevents_duplicate_returns(self):
        ledger = ReturnLedger()
        ledger.register(case())
        self.assertEqual(ledger.returned_quantity("SHIP-1", "GPU-4070"), 1)
        self.assertEqual(ledger.returned_serials("SHIP-1"), ("SN-1",))
        duplicate = ReturnCase(
            "RET-2", line(), quantity=1, serials=("SN-1",),
            branch_id="branch-1", requested_by="emp-1", reason="again")
        with self.assertRaisesRegex(ReturnsError, "duplicate_return_serial"):
            ledger.register(duplicate)
        # The other serial can still be returned exactly once (partial).
        ledger.register(ReturnCase(
            "RET-3", line(), quantity=1, serials=("SN-2",),
            branch_id="branch-1", requested_by="emp-1", reason="defective"))
        self.assertEqual(ledger.returned_quantity("SHIP-1", "GPU-4070"), 2)
        with self.assertRaisesRegex(ReturnsError, "duplicate_return_id"):
            ledger.register(case())


if __name__ == "__main__":
    unittest.main()
