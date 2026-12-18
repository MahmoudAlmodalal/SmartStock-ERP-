"""SS-04 (#40): receiving, inspection, quarantine and put-away policy."""

import unittest

from smartstock.receiving_policy import (
    ReceivingError,
    ReceivingRegister,
    zone_can_sell,
)


class ReceivingTest(unittest.TestCase):
    def test_shortage_stays_open_damaged_quarantined(self):
        register = ReceivingRegister()
        outcome = register.record_receipt("rcpt-1", "line-1", "gpu-4070",
                                          expected_qty=10, actual_qty=8, damaged_qty=2)
        state = outcome.state
        self.assertEqual(state.shortage_qty, 2)
        self.assertEqual(state.held_qty, 6)
        self.assertEqual(state.quarantine_qty, 2)  # damaged cannot be sold
        self.assertEqual(state.available_qty, 0)
        self.assertFalse(zone_can_sell("quarantine"))
        self.assertFalse(zone_can_sell("incoming_hold"))
        self.assertTrue(zone_can_sell("saleable"))

    def test_unexpected_product_flagged_for_investigation(self):
        register = ReceivingRegister()
        outcome = register.record_receipt("rcpt-1", "line-1", "gpu-4070",
                                          expected_qty=5, actual_qty=5, unexpected_qty=1)
        self.assertTrue(outcome.investigation_required)
        self.assertEqual(len(register.supervisor_review_queue()), 1)

    def test_serial_scan_individual_and_duplicate_rejected(self):
        register = ReceivingRegister()
        register.record_receipt("rcpt-1", "line-1", "gpu-4070", expected_qty=2,
                                actual_qty=2, serials=("S1", "S2"), serial_tracked=True)
        with self.assertRaises(ReceivingError):
            register.record_receipt("rcpt-2", "line-1", "gpu-4070", expected_qty=1,
                                    actual_qty=1, serials=("S1",), serial_tracked=True)
        with self.assertRaises(ReceivingError):  # missing serial, never invented
            register.record_receipt("rcpt-3", "line-1", "gpu-4070", expected_qty=2,
                                    actual_qty=2, serials=("S9",), serial_tracked=True)

    def test_unreadable_serial_supervisor_review_then_release(self):
        register = ReceivingRegister()
        outcome = register.record_receipt(
            "rcpt-1", "line-1", "gpu-4070", expected_qty=3, actual_qty=3,
            serials=("S1", "S2"), unreadable_serials=1, serial_tracked=True)
        self.assertTrue(outcome.investigation_required)
        self.assertEqual((outcome.state.held_qty, outcome.state.quarantine_qty), (2, 1))
        state = register.resolve_unreadable("rcpt-1", "line-1", serial="S3",
                                            supervisor="supervisor-1")
        self.assertEqual((state.held_qty, state.quarantine_qty), (3, 0))

    def test_direct_final_shelf_receipt(self):
        register = ReceivingRegister()
        outcome = register.record_receipt("rcpt-1", "line-1", "gpu-4070",
                                          expected_qty=4, actual_qty=4, damaged_qty=1,
                                          direct_to_shelf="A-01")
        self.assertEqual(outcome.state.available_qty, 3)
        self.assertEqual(outcome.state.placements, {"A-01": 3})
        self.assertEqual(outcome.state.quarantine_qty, 1)


class PutawayTest(unittest.TestCase):
    def setUp(self):
        self.register = ReceivingRegister()
        self.register.record_receipt("rcpt-1", "line-1", "gpu-4070",
                                     expected_qty=4, actual_qty=4)

    def test_preview_never_mutates(self):
        preview = self.register.preview_putaway("rcpt-1", "line-1", [("A-01", 2)])
        self.assertEqual((preview.held_before, preview.held_after), (4, 2))
        self.assertEqual(self.register.state("rcpt-1", "line-1").held_qty, 4)

    def test_move_two_replay_lost_response_two_held_two_available(self):
        first = self.register.confirm_putaway("op-1", "rcpt-1", "line-1",
                                              [("A-01", 2)], actor="warehouse-1")
        self.assertEqual((first.held_qty, first.available_qty), (2, 2))
        replay = self.register.confirm_putaway("op-1", "rcpt-1", "line-1",
                                               [("A-01", 2)], actor="warehouse-1")
        self.assertTrue(replay.replayed)
        state = self.register.state("rcpt-1", "line-1")
        self.assertEqual((state.held_qty, state.available_qty), (2, 2))
        self.assertFalse(replay.creates_purchase_receipt)
        self.assertFalse(replay.creates_supplier_invoice)

    def test_operation_id_conflict_and_racing_request_rejected(self):
        self.register.confirm_putaway("op-1", "rcpt-1", "line-1",
                                      [("A-01", 3)], actor="warehouse-1")
        with self.assertRaises(ReceivingError):  # same id, different payload
            self.register.confirm_putaway("op-1", "rcpt-1", "line-1",
                                          [("A-02", 3)], actor="warehouse-1")
        with self.assertRaises(ReceivingError):  # race: only 1 remains held
            self.register.confirm_putaway("op-2", "rcpt-1", "line-1",
                                          [("A-02", 2)], actor="warehouse-2")

    def test_multi_shelf_distribution_and_resume(self):
        self.register.confirm_putaway("op-1", "rcpt-1", "line-1",
                                      [("A-01", 1), ("A-02", 2)], actor="warehouse-1")
        resumed = self.register.resume_state("rcpt-1", "line-1")
        self.assertEqual(resumed["placements"], {"A-01": 1, "A-02": 2})
        self.assertEqual(resumed["remaining_putaway_qty"], 1)
        self.register.confirm_putaway("op-2", "rcpt-1", "line-1",
                                      [("A-02", 1)], actor="warehouse-1")
        self.assertEqual(self.register.state("rcpt-1", "line-1").held_qty, 0)

    def test_receipt_isolation_and_active_hold(self):
        self.register.record_receipt("rcpt-2", "line-1", "gpu-4070",
                                     expected_qty=1, actual_qty=1)
        with self.assertRaises(ReceivingError):  # rcpt-2 cannot consume rcpt-1 stock
            self.register.confirm_putaway("op-9", "rcpt-2", "line-1",
                                          [("A-01", 2)], actor="warehouse-1")
        self.register.set_hold("rcpt-1", "line-1", True)
        with self.assertRaises(ReceivingError):
            self.register.confirm_putaway("op-10", "rcpt-1", "line-1",
                                          [("A-01", 1)], actor="warehouse-1")
        self.register.set_hold("rcpt-1", "line-1", False)
        outcome = self.register.confirm_putaway("op-10", "rcpt-1", "line-1",
                                                [("Q-01", 1)], actor="warehouse-1",
                                                destination_zone="quarantine")
        self.assertEqual((outcome.held_qty, outcome.quarantine_qty), (3, 1))


if __name__ == "__main__":
    unittest.main()
