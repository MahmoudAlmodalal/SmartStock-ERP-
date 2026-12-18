"""SS-08 (#44): picking, staging, dispatch and carrier."""

import unittest

from smartstock.dispatch_policy import (
    CarrierLabel,
    DispatchError,
    DispatchLine,
    DispatchState,
    LabelLedger,
    PickInstruction,
    PickTask,
    Shipment,
    cancel_label,
    cancel_remainder,
    carrier_reject_label,
    check_dispatch_eligibility,
    confirm_physical_return,
    dispatch,
    handoff_to_carrier,
    pick_instructions,
    reassign_pick,
    report_missing,
    reserve,
    split_into_parcels,
    stage,
    update_tracking,
    verify_pick,
)


def task(**kw):
    instruction = PickInstruction("gpu-4070", 3, "A-01-2", "4006381333931",
                                  expected_serials=("S1", "S2", "S3"))
    return PickTask("PICK-1", "SO-1", instruction, "picker-1", **kw)


class PickingTest(unittest.TestCase):
    def test_location_pick_instructions_sorted_by_location(self):
        instructions = pick_instructions([
            {"sku": "b-2", "quantity": 1, "location": "B-01", "expected_barcode": "222"},
            {"sku": "a-1", "quantity": 2, "location": "A-01", "expected_barcode": "111"},
        ])
        self.assertEqual([i.location for i in instructions], ["A-01", "B-01"])
        self.assertEqual(instructions[0].sku, "A-1")
        with self.assertRaises(DispatchError):
            pick_instructions([])

    def test_barcode_and_serial_verification_rejects_wrong_unit(self):
        with self.assertRaises(DispatchError):  # wrong barcode
            verify_pick(task(), scanned_barcode="999", quantity=1,
                        scanned_serials=("S1",))
        with self.assertRaises(DispatchError):  # right barcode, wrong serial
            verify_pick(task(), scanned_barcode="4006381333931", quantity=1,
                        scanned_serials=("S9",))
        with self.assertRaises(DispatchError):  # duplicate serial scan
            verify_pick(task(), scanned_barcode="4006381333931", quantity=2,
                        scanned_serials=("S1", "S1"))
        picked = verify_pick(task(), scanned_barcode="4006381333931", quantity=2,
                             scanned_serials=("S1", "S2"))
        self.assertEqual((picked.picked_quantity, picked.status), (2, "in_progress"))
        done = verify_pick(picked, scanned_barcode="4006381333931", quantity=1,
                           scanned_serials=("S3",))
        self.assertEqual(done.status, "completed")

    def test_missing_unit_report_backorders_shortfall(self):
        report = report_missing(task(), found_quantity=2)
        self.assertEqual(report.missing_quantity, 1)
        self.assertEqual(report.backorder_quantity, 1)
        self.assertEqual(report.stageable_quantity, 2)  # only found units stage
        self.assertEqual(report.task.status, "missing_reported")
        with self.assertRaises(DispatchError):
            report_missing(task(), found_quantity=3)  # nothing missing

    def test_reassign_unfinished_picking_only(self):
        partial = verify_pick(task(), scanned_barcode="4006381333931", quantity=1,
                              scanned_serials=("S1",))
        moved = reassign_pick(partial, new_assignee="picker-2")
        self.assertEqual((moved.assignee, moved.picked_quantity), ("picker-2", 1))
        done = verify_pick(task(), scanned_barcode="4006381333931", quantity=3,
                           scanned_serials=("S1", "S2", "S3"))
        with self.assertRaises(DispatchError):
            reassign_pick(done, new_assignee="picker-2")


class MandatoryScenarioTest(unittest.TestCase):
    def test_order5_reserve4_stage3_dispatch2(self):
        state = DispatchState(ordered=5)
        state = reserve(state, 4, available=4)
        state = stage(state, 3)
        state = dispatch(state, 2, approved_quantity=2)
        self.assertEqual(state.dispatched, 2)
        self.assertEqual(state.staged, 1)
        self.assertEqual(state.reserved, 1)   # still on shelf
        self.assertEqual(state.backordered, 1)

    def test_cancel_remainder_physical_return_controls(self):
        state = DispatchState(ordered=5, reserved=1, staged=1, dispatched=2)
        result = cancel_remainder(state)
        self.assertEqual(result.cancelled_quantity, 3)  # 1+1+1 backordered
        self.assertEqual(result.state.dispatched, 2)    # untouched
        self.assertEqual(result.state.cancelled, 3)
        self.assertEqual(result.released_reserved, 1)
        self.assertEqual(result.backordered_cancelled, 1)
        self.assertEqual(result.physical_return_quantity, 1)  # staged unit
        self.assertFalse(result.restock_allowed)  # not until scanned back
        with self.assertRaises(DispatchError):
            confirm_physical_return(result, scanned_quantity=0)
        confirmed = confirm_physical_return(result, scanned_quantity=1)
        self.assertTrue(confirmed.restock_allowed)


class DispatchTest(unittest.TestCase):
    def test_partial_dispatch_of_approved_staged_quantity_only(self):
        state = DispatchState(ordered=5, staged=3, reserved=1)
        with self.assertRaises(DispatchError):  # beyond staged
            dispatch(state, 4, approved_quantity=5)
        with self.assertRaises(DispatchError):  # beyond approved
            dispatch(state, 3, approved_quantity=2)
        with self.assertRaises(DispatchError):  # reserved is not dispatchable
            dispatch(DispatchState(ordered=5, reserved=5), 1, approved_quantity=5)
        partial = dispatch(state, 2, approved_quantity=2)
        self.assertEqual((partial.dispatched, partial.staged), (2, 1))

    def test_multiple_parcels_must_sum_to_dispatched(self):
        parcels = split_into_parcels(shipment_id="SH-1", dispatch_quantity=5,
                                     parcel_quantities=(2, 3))
        self.assertEqual([p.parcel_id for p in parcels], ["SH-1-P1", "SH-1-P2"])
        with self.assertRaises(DispatchError):
            split_into_parcels(shipment_id="SH-1", dispatch_quantity=5,
                               parcel_quantities=(2, 2))
        with self.assertRaises(DispatchError):
            split_into_parcels(shipment_id="SH-1", dispatch_quantity=5,
                               parcel_quantities=(5, 0))

    def test_shipment_tracking_per_parcel_forward_only(self):
        p1, p2 = split_into_parcels(shipment_id="SH-1", dispatch_quantity=2,
                                    parcel_quantities=(1, 1))
        p1 = update_tracking(p1, status="in_transit")
        p1 = update_tracking(p1, status="delivered")
        self.assertEqual(p2.status, "label_created")  # independent
        with self.assertRaises(DispatchError):  # cannot go backwards
            update_tracking(p1, status="in_transit")

    def test_incomplete_bundles_and_builds_ineligible(self):
        lines = [DispatchLine("A-1", 1),
                 DispatchLine("BUNDLE-1", 1, kind="bundle",
                              components_required=3, components_picked=2),
                 DispatchLine("BUILD-1", 1, kind="build",
                              components_required=4, components_picked=4)]
        decision = check_dispatch_eligibility(lines)
        self.assertFalse(decision.eligible)
        self.assertEqual(decision.ineligible_skus, ("BUNDLE-1",))
        complete = [DispatchLine("BUNDLE-1", 1, kind="bundle",
                                 components_required=3, components_picked=3)]
        self.assertTrue(check_dispatch_eligibility(complete).eligible)


class LabelAndHandoffTest(unittest.TestCase):
    def shipment_with_labels(self):
        parcels = split_into_parcels(shipment_id="SH-1", dispatch_quantity=3,
                                     parcel_quantities=(2, 1))
        ledger = LabelLedger()
        labels = tuple(
            ledger.purchase(idempotency_key=f"key-{p.parcel_id}",
                            parcel_id=p.parcel_id, carrier="DHL",
                            charge_cents=499, tracking_number=f"TRK-{p.parcel_id}")
            for p in parcels)
        return Shipment("SH-1", parcels, labels), ledger

    def test_label_purchase_separate_from_handoff_one_delivery_note(self):
        parcels = split_into_parcels(shipment_id="SH-1", dispatch_quantity=2,
                                     parcel_quantities=(2,))
        # Labels bought but not handed off: no Delivery Note yet.
        ledger = LabelLedger()
        label = ledger.purchase(idempotency_key="k1", parcel_id="SH-1-P1",
                                carrier="DHL", charge_cents=499)
        shipment = Shipment("SH-1", parcels, (label,))
        self.assertFalse(shipment.handed_off)
        self.assertIsNone(shipment.delivery_note)
        handed, note = handoff_to_carrier(shipment)
        self.assertTrue(handed.handed_off)
        self.assertEqual(note.total_quantity, 2)
        # Repeating handoff returns the SAME note, never a second one.
        again, same_note = handoff_to_carrier(handed)
        self.assertEqual(same_note.delivery_note_id, note.delivery_note_id)

    def test_handoff_requires_purchased_label_for_every_parcel(self):
        parcels = split_into_parcels(shipment_id="SH-1", dispatch_quantity=2,
                                     parcel_quantities=(1, 1))
        with self.assertRaises(DispatchError):
            handoff_to_carrier(Shipment("SH-1", parcels, ()))
        shipment, _ = self.shipment_with_labels()
        cancelled = cancel_label(shipment.labels[0])
        broken = Shipment("SH-1", shipment.parcels,
                          (cancelled, shipment.labels[1]))
        with self.assertRaises(DispatchError):
            handoff_to_carrier(broken)

    def test_uncertain_label_purchase_recovers_without_duplicate_charge(self):
        ledger = LabelLedger()
        uncertain = ledger.purchase(idempotency_key="k-uncertain",
                                    parcel_id="SH-1-P1", carrier="DHL",
                                    charge_cents=499, outcome="uncertain")
        self.assertEqual(uncertain.status, "uncertain")
        # Blind retry with same key returns the same label, no second charge.
        retry = ledger.purchase(idempotency_key="k-uncertain",
                                parcel_id="SH-1-P1", carrier="DHL",
                                charge_cents=499)
        self.assertEqual(retry.label_id, uncertain.label_id)
        self.assertEqual(ledger.total_charged_cents, 499)
        # Carrier lookup finds the original: adopt it, still one charge.
        found = CarrierLabel("LBL-CARRIER-9", "SH-1-P1", "DHL", "k-uncertain",
                             499, tracking_number="TRK-9")
        recovered = ledger.recover_uncertain(idempotency_key="k-uncertain",
                                             carrier_found_label=found)
        self.assertEqual((recovered.status, recovered.tracking_number),
                         ("purchased", "TRK-9"))
        self.assertEqual(ledger.total_charged_cents, 499)
        self.assertEqual(len(ledger.charges), 1)

    def test_uncertain_purchase_never_charged_frees_key_for_safe_retry(self):
        ledger = LabelLedger()
        ledger.purchase(idempotency_key="k2", parcel_id="SH-1-P1", carrier="DHL",
                        charge_cents=499, outcome="uncertain")
        self.assertIsNone(ledger.recover_uncertain(idempotency_key="k2",
                                                   carrier_found_label=None))
        self.assertEqual(ledger.total_charged_cents, 0)
        label = ledger.purchase(idempotency_key="k2", parcel_id="SH-1-P1",
                                carrier="DHL", charge_cents=499)
        self.assertEqual(label.status, "purchased")
        self.assertEqual(ledger.total_charged_cents, 499)  # charged exactly once

    def test_idempotency_key_conflict_rejected(self):
        ledger = LabelLedger()
        ledger.purchase(idempotency_key="k3", parcel_id="SH-1-P1", carrier="DHL",
                        charge_cents=499)
        with self.assertRaises(DispatchError):
            ledger.purchase(idempotency_key="k3", parcel_id="SH-OTHER",
                            carrier="DHL", charge_cents=499)

    def test_carrier_rejection_and_label_cancel_are_independent(self):
        shipment, _ = self.shipment_with_labels()
        rejected = carrier_reject_label(shipment.labels[0])
        cancelled = cancel_label(shipment.labels[1])
        self.assertEqual(rejected.status, "rejected")
        self.assertEqual(cancelled.status, "cancelled")
        # Neither operation touched the parcels or the other label's parcel.
        self.assertEqual([p.status for p in shipment.parcels],
                         ["label_created", "label_created"])
        self.assertFalse(shipment.handed_off)
        # Idempotent repeats; cross-operation on a dead label fails closed.
        self.assertEqual(cancel_label(cancelled).status, "cancelled")
        with self.assertRaises(DispatchError):
            carrier_reject_label(cancelled)

    def test_invalid_quantities_rejected(self):
        for bad in (0, -1, 1.5, True, "2"):
            with self.assertRaises(DispatchError):
                DispatchState(ordered=bad)
            with self.assertRaises(DispatchError):
                dispatch(DispatchState(ordered=5, staged=5), bad,
                         approved_quantity=5)


if __name__ == "__main__":
    unittest.main()
