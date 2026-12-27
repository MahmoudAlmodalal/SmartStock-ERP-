from dataclasses import replace
import unittest

from smartstock.tracked_putaway_match import (
    Identity, IdentityReviewRequired, ReceiptIdentityEvidence, ReceiptLine, reviewed_held_serial_quantity, reviewed_quantity,
)


class TestTrackedPutawayMatch(unittest.TestCase):
    def setUp(self):
        self.scope = ReceiptLine("company-a", "warehouse-a", "bench-a", "receipt-a", "line-a", "sku-a")
        self.first = Identity("serial-1", "lot-a", 1)
        self.second = Identity("serial-2", "lot-b", 1)
        self.evidence = ReceiptIdentityEvidence(self.scope, "serial_batch", (self.first, self.second))

    def test_partial_review_matches_the_exact_serial_lot_pair_and_never_infers_an_unscanned_unit(self):
        self.assertEqual(reviewed_quantity(self.scope, self.evidence, (self.second,)), 1)
        self.assertEqual(reviewed_quantity(self.scope, self.evidence, (self.second, self.first)), 2)

    def test_refuses_crossed_pair_even_when_both_individual_identifiers_are_present(self):
        swapped = (Identity("serial-1", "lot-b", 1), Identity("serial-2", "lot-a", 1))
        with self.assertRaises(IdentityReviewRequired):
            reviewed_quantity(self.scope, self.evidence, swapped)

    def test_refuses_identical_looking_evidence_from_other_receipt_line_or_warehouse(self):
        for field in ("company", "warehouse", "source_location", "receipt", "line", "product"):
            unrelated = replace(self.evidence, scope=replace(self.scope, **{field: "other"}))
            with self.subTest(field=field), self.assertRaises(IdentityReviewRequired):
                reviewed_quantity(self.scope, unrelated, (self.first,))

    def test_refuses_duplicates_ambiguous_or_unreadable_identity_and_quantity_override(self):
        for scans in ((), (self.first, self.first), (replace(self.first, lot=None),),
                      (replace(self.first, serial=None),), (replace(self.first, serial=" serial-1"),),
                      (replace(self.first, units=2),), (replace(self.first, units=True),),
                      (replace(self.first, serial="SERIAL-1"),)):
            with self.subTest(scans=scans), self.assertRaises(IdentityReviewRequired) as err:
                reviewed_quantity(self.scope, self.evidence, scans)
            self.assertNotIn("serial-1", str(err.exception))
        conflicting_native = replace(self.evidence, rows=(self.first, Identity("serial-1", "lot-b", 1)))
        with self.assertRaises(IdentityReviewRequired):
            reviewed_quantity(self.scope, conflicting_native, (self.first,))

    def test_lot_only_has_explicit_quantity_and_cannot_take_units_from_a_different_lot(self):
        manifest = ReceiptIdentityEvidence(self.scope, "batch", (Identity(None, "lot-a", 2), Identity(None, "lot-b", 4)))
        self.assertEqual(reviewed_quantity(self.scope, manifest, (Identity(None, "lot-a", 1),)), 1)
        for scans in ((Identity(None, "lot-a", 3),), (Identity(None, "lot-a", 1), Identity(None, "lot-a", 1)),
                      (Identity(None, "mismatched-lot", 1),), (self.first,)):
            with self.subTest(scans=scans), self.assertRaises(IdentityReviewRequired):
                reviewed_quantity(self.scope, manifest, scans)

    def test_serial_only_requires_a_serial_but_never_assumes_a_lot(self):
        serial = Identity("serial-3", None, 1)
        manifest = ReceiptIdentityEvidence(self.scope, "serial", (serial,))
        self.assertEqual(reviewed_quantity(self.scope, manifest, (serial,)), 1)
        with self.assertRaises(IdentityReviewRequired):
            reviewed_quantity(self.scope, manifest, (replace(serial, lot="lot-a"),))

    def test_original_receipt_scan_requires_the_same_serial_to_still_be_on_hold(self):
        held = replace(self.evidence, rows=(self.second,))
        self.assertEqual(reviewed_quantity(self.scope, self.evidence, (self.first,)), 1)
        self.assertEqual(reviewed_held_serial_quantity(self.scope, self.evidence, held, (self.second,)), 1)
        for scans in ((self.first,), (self.first, self.second)):
            with self.subTest(scans=scans), self.assertRaises(IdentityReviewRequired):
                reviewed_held_serial_quantity(self.scope, self.evidence, held, scans)

    def test_held_manifest_cannot_substitute_another_receipt_scope_or_an_unrelated_serial(self):
        for manifest in (replace(self.evidence, scope=replace(self.scope, line="line-b")),
                         replace(self.evidence, rows=(self.second, Identity("serial-3", "lot-b", 1))),
                         replace(self.evidence, rows=()), replace(self.evidence, mode="serial")):
            with self.subTest(manifest=manifest), self.assertRaises(IdentityReviewRequired):
                reviewed_held_serial_quantity(self.scope, self.evidence, manifest, (self.second,))

    def test_pooled_lot_balance_does_not_establish_a_receipts_remaining_units(self):
        lot = ReceiptIdentityEvidence(self.scope, "batch", (Identity(None, "lot-a", 3),))
        with self.assertRaises(IdentityReviewRequired):
            reviewed_held_serial_quantity(self.scope, lot, lot, (Identity(None, "lot-a", 1),))
