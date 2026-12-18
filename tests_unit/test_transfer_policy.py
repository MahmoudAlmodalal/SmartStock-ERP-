"""SS-05 (#41): reservations, transfers, transit and receipt policy."""

import unittest

from smartstock.transfer_policy import TransferError, TransferRegister


def make_register():
    register = TransferRegister(authorized_approvers=("manager-1",))
    register.add_warehouse("WH-LOCAL", "co-1")
    register.add_warehouse("WH-REMOTE", "co-1")
    register.add_warehouse("WH-DEST", "co-1")
    register.add_warehouse("WH-ALT", "co-1")
    register.add_warehouse("WH-TRANSIT", "co-1", is_transit=True)
    register.add_warehouse("WH-OTHER-CO", "co-2")
    return register


def approved(register, transfer_id="tr-1", qty=4, source="WH-REMOTE",
             dest="WH-DEST", local=None, serials=()):
    register.request_transfer(transfer_id, "co-1", "gpu-4070", qty,
                              source_warehouse=source,
                              destination_warehouse=dest,
                              requested_by="sales-1", local_warehouse=local,
                              serials=serials)
    register.approve(f"approve-{transfer_id}", transfer_id, approver="manager-1")
    return transfer_id


def to_in_transit(register, transfer_id="tr-1", serials=()):
    register.reserve(f"reserve-{transfer_id}", transfer_id, actor="wh-1")
    register.prepare(f"prepare-{transfer_id}", transfer_id, actor="wh-1",
                     scanned_serials=serials)
    return register.dispatch(f"dispatch-{transfer_id}", transfer_id, actor="wh-1")


class ReservationTest(unittest.TestCase):
    def test_local_first_reservation_beats_remote_source(self):
        register = make_register()
        register.add_stock("WH-LOCAL", "GPU-4070", "A-01", 5)
        register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 9)
        approved(register, qty=4, local="WH-LOCAL")
        outcome = register.reserve("op-1", "tr-1", actor="wh-1")
        self.assertEqual(outcome.chosen_source, "WH-LOCAL")
        self.assertEqual(register.available("WH-LOCAL", "GPU-4070"), 1)
        self.assertEqual(register.available("WH-REMOTE", "GPU-4070"), 9)

    def test_alternative_suggestions_when_source_insufficient(self):
        register = make_register()
        register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 2)
        register.add_stock("WH-ALT", "GPU-4070", "C-01", 7)
        suggestions = register.alternative_suggestions(
            "co-1", "GPU-4070", 4, exclude=("WH-DEST",))
        self.assertEqual(suggestions[0].warehouse_id, "WH-ALT")
        self.assertTrue(suggestions[0].covers_quantity)
        approved(register, qty=4)
        outcome = register.reserve("op-1", "tr-1", actor="wh-1")
        self.assertEqual(outcome.chosen_source, "WH-ALT")  # falls back

    def test_insufficient_everywhere_fails_with_suggestions(self):
        register = make_register()
        register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 2)
        register.add_stock("WH-ALT", "GPU-4070", "C-01", 3)
        approved(register, qty=4)
        with self.assertRaises(TransferError) as caught:
            register.reserve("op-1", "tr-1", actor="wh-1")
        self.assertEqual(caught.exception.reason, "insufficient_stock")
        self.assertEqual({s.warehouse_id for s in caught.exception.suggestions},
                         {"WH-REMOTE", "WH-ALT"})
        self.assertEqual(register.state("tr-1").status, "requested")

    def test_authorized_approval_required_and_self_approval_denied(self):
        register = make_register()
        register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 5)
        register.request_transfer("tr-1", "co-1", "GPU-4070", 2,
                                  source_warehouse="WH-REMOTE",
                                  destination_warehouse="WH-DEST",
                                  requested_by="manager-1")
        with self.assertRaises(TransferError):  # not yet approved
            register.reserve("op-1", "tr-1", actor="wh-1")
        with self.assertRaises(TransferError):  # requester cannot approve
            register.approve("op-2", "tr-1", approver="manager-1")
        with self.assertRaises(TransferError):  # unauthorized approver
            register.approve("op-3", "tr-1", approver="sales-9")

    def test_cross_company_transfer_prevented(self):
        register = make_register()
        with self.assertRaises(TransferError):
            register.request_transfer("tr-1", "co-1", "GPU-4070", 1,
                                      source_warehouse="WH-REMOTE",
                                      destination_warehouse="WH-OTHER-CO",
                                      requested_by="sales-1")
        with self.assertRaises(TransferError):
            register.request_transfer("tr-2", "co-1", "GPU-4070", 1,
                                      source_warehouse="WH-OTHER-CO",
                                      destination_warehouse="WH-DEST",
                                      requested_by="sales-1")


class PickingTest(unittest.TestCase):
    def test_picking_list_and_shelf_movement_reflected(self):
        register = make_register()
        register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 3,
                           serials=("S1", "S2", "S3"))
        register.add_stock("WH-REMOTE", "GPU-4070", "B-02", 2,
                           serials=("S4", "S5"))
        approved(register, qty=4)
        register.reserve("op-1", "tr-1", actor="wh-1")
        lines = register.picking_list("tr-1")
        self.assertEqual(sum(line.quantity for line in lines), 4)
        register.move_shelf("WH-REMOTE", "GPU-4070", "B-01", "B-09", 1,
                            serials=("S1",))
        lines = register.picking_list("tr-1")
        moved = [line for line in lines if line.shelf == "B-09"]
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0].serials, ("S1",))
        self.assertEqual(sum(line.quantity for line in lines), 4)

    def test_wrong_serial_rejected_at_prepare(self):
        register = make_register()
        register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 2,
                           serials=("S1", "S2"))
        approved(register, qty=2, serials=("S1", "S2"))
        register.reserve("op-1", "tr-1", actor="wh-1")
        with self.assertRaises(TransferError) as caught:
            register.prepare("op-2", "tr-1", actor="wh-1",
                             scanned_serials=("S1", "S9"))
        self.assertEqual(caught.exception.reason, "wrong_serial")
        self.assertEqual(register.state("tr-1").status, "reserved")
        register.prepare("op-2", "tr-1", actor="wh-1",
                         scanned_serials=("S2", "S1"))
        self.assertEqual(register.state("tr-1").status, "prepared")


class TransitTest(unittest.TestCase):
    def setUp(self):
        self.register = make_register()
        self.register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 4)
        approved(self.register, qty=4)

    def test_full_lifecycle_to_closed(self):
        outcome = to_in_transit(self.register)
        self.assertEqual(outcome.status, "in_transit")
        outcome = self.register.receive("op-r", "tr-1", actor="dest-1",
                                        received_qty=4)
        self.assertEqual(outcome.status, "received")
        self.assertEqual(self.register.available("WH-DEST", "GPU-4070"), 0)
        outcome = self.register.close("op-c", "tr-1", actor="dest-1")
        self.assertEqual(outcome.status, "closed")
        self.assertEqual(self.register.available("WH-DEST", "GPU-4070"), 4)

    def test_reservation_preserved_in_transit_competing_sale_fails(self):
        before = self.register.on_hand("co-1", "GPU-4070")
        to_in_transit(self.register)
        self.assertEqual(self.register.on_hand("co-1", "GPU-4070"), before)
        self.assertEqual(self.register.allocation_count("tr-1"), 1)
        self.assertEqual(self.register.state("tr-1").reserved_qty, 4)
        # Transit stock is excluded from allocation everywhere.
        self.assertEqual(self.register.available("WH-TRANSIT", "GPU-4070"), 0)
        self.assertEqual(self.register.warehouse_on_hand("WH-TRANSIT",
                                                         "GPU-4070"), 4)
        with self.assertRaises(TransferError):
            self.register.attempt_sale("WH-TRANSIT", "GPU-4070", 1,
                                       actor="sales-2")
        with self.assertRaises(TransferError):
            self.register.attempt_sale("WH-REMOTE", "GPU-4070", 1,
                                       actor="sales-2")

    def test_partial_receipt_then_remainder(self):
        to_in_transit(self.register)
        outcome = self.register.receive("op-r1", "tr-1", actor="dest-1",
                                        received_qty=1)
        self.assertEqual(outcome.status, "in_transit")
        self.assertEqual((outcome.received_qty, outcome.in_transit_qty), (1, 3))
        outcome = self.register.receive("op-r2", "tr-1", actor="dest-1",
                                        received_qty=3)
        self.assertEqual(outcome.status, "received")

    def test_damaged_and_missing_open_investigation_block_close(self):
        to_in_transit(self.register)
        outcome = self.register.receive("op-r", "tr-1", actor="dest-1",
                                        received_qty=2, damaged_qty=1,
                                        missing_qty=1)
        self.assertEqual(outcome.status, "received")
        self.assertTrue(outcome.investigation_required)
        self.assertEqual(self.register.available("WH-DEST", "GPU-4070"), 0)
        with self.assertRaises(TransferError):
            self.register.close("op-c", "tr-1", actor="dest-1")
        self.register.resolve_investigation(
            "tr-1", investigator="manager-1",
            resolution="carrier claim filed; damaged unit quarantined")
        self.register.close("op-c", "tr-1", actor="dest-1")
        # Only the 2 good units become available; damaged stays quarantined.
        self.assertEqual(self.register.available("WH-DEST", "GPU-4070"), 2)

    def test_wrong_serial_rejected_at_receipt(self):
        register = make_register()
        register.add_stock("WH-REMOTE", "GPU-4070", "B-01", 2,
                           serials=("S1", "S2"))
        approved(register, qty=2, serials=("S1", "S2"))
        to_in_transit(register, serials=("S1", "S2"))
        with self.assertRaises(TransferError) as caught:
            register.receive("op-r", "tr-1", actor="dest-1", received_qty=1,
                             serials_received=("S9",))
        self.assertEqual(caught.exception.reason, "wrong_serial")
        outcome = register.receive("op-r", "tr-1", actor="dest-1",
                                   received_qty=1, damaged_qty=1,
                                   serials_received=("S1",),
                                   serials_damaged=("S2",))
        self.assertTrue(outcome.investigation_required)

    def test_cancel_before_departure_releases_reservation(self):
        self.register.reserve("op-1", "tr-1", actor="wh-1")
        self.assertEqual(self.register.available("WH-REMOTE", "GPU-4070"), 0)
        outcome = self.register.cancel("op-x", "tr-1", actor="sales-1",
                                       reason="order changed")
        self.assertEqual(outcome.status, "cancelled")
        self.assertEqual(self.register.available("WH-REMOTE", "GPU-4070"), 4)

    def test_no_cancel_after_departure_redirect_and_return(self):
        to_in_transit(self.register)
        with self.assertRaises(TransferError) as caught:
            self.register.cancel("op-x", "tr-1", actor="sales-1",
                                 reason="too late")
        self.assertEqual(caught.exception.reason,
                         "cannot_cancel_after_departure")
        outcome = self.register.redirect(
            "op-d", "tr-1", actor="manager-1",
            new_destination_warehouse="WH-ALT")
        self.assertEqual(outcome.destination_warehouse, "WH-ALT")
        with self.assertRaises(TransferError):  # cross-company redirect
            self.register.redirect("op-d2", "tr-1", actor="manager-1",
                                   new_destination_warehouse="WH-OTHER-CO")
        outcome = self.register.return_to_source("op-ret", "tr-1",
                                                 actor="manager-1")
        self.assertEqual(outcome.destination_warehouse, "WH-REMOTE")
        self.assertTrue(self.register.state("tr-1").returning)
        self.register.receive("op-r", "tr-1", actor="wh-1", received_qty=4)
        self.register.close("op-c", "tr-1", actor="wh-1")
        self.assertEqual(self.register.available("WH-REMOTE", "GPU-4070"), 4)

    def test_idempotent_operations_and_payload_conflict(self):
        first = self.register.reserve("op-1", "tr-1", actor="wh-1")
        replay = self.register.reserve("op-1", "tr-1", actor="wh-1")
        self.assertTrue(replay.replayed)
        self.assertEqual(first.reserved_qty, replay.reserved_qty)
        with self.assertRaises(TransferError):
            self.register.reserve("op-1", "tr-1", actor="wh-2")
        self.register.prepare("op-2", "tr-1", actor="wh-1")
        dispatched = self.register.dispatch("op-3", "tr-1", actor="wh-1")
        replay = self.register.dispatch("op-3", "tr-1", actor="wh-1")
        self.assertTrue(replay.replayed)
        self.assertEqual(self.register.warehouse_on_hand("WH-TRANSIT",
                                                         "GPU-4070"), 4)
        received = self.register.receive("op-4", "tr-1", actor="dest-1",
                                         received_qty=4)
        replay = self.register.receive("op-4", "tr-1", actor="dest-1",
                                       received_qty=4)
        self.assertTrue(replay.replayed)
        self.assertEqual(self.register.state("tr-1").received_qty, 4)
        self.assertEqual(dispatched.status, "in_transit")
        self.assertEqual(received.status, "received")

    def test_invalid_transitions_fail_closed(self):
        with self.assertRaises(TransferError):  # dispatch before reserve
            self.register.dispatch("op-1", "tr-1", actor="wh-1")
        with self.assertRaises(TransferError):  # receive before dispatch
            self.register.receive("op-2", "tr-1", actor="dest-1",
                                  received_qty=1)
        with self.assertRaises(TransferError):  # close before receipt
            self.register.close("op-3", "tr-1", actor="dest-1")
        self.assertEqual(self.register.state("tr-1").status, "requested")


if __name__ == "__main__":
    unittest.main()
