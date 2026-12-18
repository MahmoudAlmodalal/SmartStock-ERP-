"""SS-21 (#57): commercial expansion and operational automation policy."""

import unittest
from datetime import date

import conftest  # noqa: F401

from smartstock.commercial_expansion import (
    ExpansionError,
    Lot,
    PickStop,
    allocate_lots,
    baseline_comparison,
    channel_sync_plan,
    classify_connector_event,
    connector_health,
    connector_retry_delay_seconds,
    credential_authorizes,
    exception_alerts,
    loyalty_earn,
    loyalty_redeem,
    next_report_due,
    opportunity_summary,
    picking_route,
    pipeline_transition,
    reconcile_channel_stock,
    replenishment_recommendation,
    report_schedule,
    sign_event,
    subscription_admin_summary,
    transfer_suggestions,
    verify_event_signature,
    voucher_redeem,
)

TODAY = date(2026, 12, 18)


class PipelineTest(unittest.TestCase):
    def test_forward_and_lost_transitions_are_allowed(self):
        self.assertTrue(pipeline_transition("lead", "proposal").allowed)
        self.assertTrue(pipeline_transition("negotiation", "won").allowed)
        self.assertEqual(pipeline_transition("proposal", "lost").reason, "marked_lost")

    def test_won_is_terminal_and_backwards_is_rejected(self):
        self.assertEqual(pipeline_transition("won", "lead").reason, "won_is_terminal")
        self.assertFalse(pipeline_transition("proposal", "lead").allowed)
        self.assertFalse(pipeline_transition("lead", "lead").allowed)

    def test_lost_reopens_only_as_lead(self):
        self.assertTrue(pipeline_transition("lost", "lead").allowed)
        self.assertFalse(pipeline_transition("lost", "negotiation").allowed)

    def test_weighted_value_and_staleness(self):
        summary = opportunity_summary("proposal", 100_000, date(2026, 11, 1), TODAY)
        self.assertEqual((summary.probability_percent, summary.weighted_value_cents), (60, 60_000))
        self.assertTrue(summary.stale)
        won = opportunity_summary("won", 100_000, date(2026, 1, 1), TODAY)
        self.assertFalse(won.stale)
        self.assertFalse(won.is_open)

    def test_unknown_stage_fails_closed(self):
        with self.assertRaises(ExpansionError):
            pipeline_transition("lead", "closed")


class LoyaltyVoucherTest(unittest.TestCase):
    def test_earn_whole_points_only(self):
        self.assertEqual(loyalty_earn(10_050), 100)
        self.assertEqual(loyalty_earn(99), 0)
        self.assertEqual(loyalty_earn(10_000, points_per_euro=2), 200)

    def test_redeem_capped_by_basket_share(self):
        decision = loyalty_redeem(10_000, 10_000, 1_000)  # 50% of 1000 = 500
        self.assertEqual((decision.points_redeemed, decision.discount_cents,
                          decision.payable_cents), (500, 500, 500))
        self.assertEqual(decision.reason, "capped_by_basket_share")

    def test_redeem_capped_by_balance_and_as_requested(self):
        self.assertEqual(loyalty_redeem(10, 500, 10_000).reason, "capped_by_balance")
        ok = loyalty_redeem(500, 100, 10_000)
        self.assertEqual((ok.reason, ok.payable_cents), ("redeemed_as_requested", 9_900))

    def test_voucher_percent_with_cap_and_minimum(self):
        decision = voucher_redeem("SAVE20", 10_000, TODAY, percent_off=20,
                                  max_discount_cents=1_500, minimum_basket_cents=5_000)
        self.assertEqual((decision.allowed, decision.discount_cents), (True, 1_500))
        below = voucher_redeem("SAVE20", 4_999, TODAY, percent_off=20,
                               minimum_basket_cents=5_000)
        self.assertEqual(below.reason, "basket_below_minimum")

    def test_voucher_expiry_single_use_and_never_negative(self):
        expired = voucher_redeem("OLD", 1_000, TODAY, amount_off_cents=100,
                                 valid_until=date(2026, 12, 17))
        self.assertEqual(expired.reason, "voucher_expired")
        used = voucher_redeem("ONE", 1_000, TODAY, amount_off_cents=100,
                              already_redeemed=True)
        self.assertEqual(used.reason, "voucher_already_redeemed")
        big = voucher_redeem("BIG", 300, TODAY, amount_off_cents=999)
        self.assertEqual((big.discount_cents, big.payable_cents), (300, 0))

    def test_voucher_needs_exactly_one_discount_kind(self):
        with self.assertRaises(ExpansionError):
            voucher_redeem("X", 1_000, TODAY)
        with self.assertRaises(ExpansionError):
            voucher_redeem("X", 1_000, TODAY, percent_off=10, amount_off_cents=10)


class ReplenishmentTest(unittest.TestCase):
    def test_reorder_point_suggestion_and_approval_boundary(self):
        # 2/day, lead 5 + safety 2 -> reorder point 14; target 30d = 60.
        rec = replenishment_recommendation(
            "SKU-1", on_hand=10, reserved=2, incoming=4,
            average_daily_demand_milli=2_000, lead_days=5, safety_days=2)
        self.assertEqual((rec.projected_units, rec.reorder_point), (12, 14))
        self.assertEqual(rec.suggested_units, 48)
        self.assertEqual(rec.urgency, "reorder")
        self.assertTrue(rec.requires_approval)
        self.assertFalse(rec.autonomous_purchase)

    def test_pack_rounding_and_stockout_risk(self):
        rec = replenishment_recommendation(
            "SKU-1", on_hand=0, average_daily_demand_milli=1_000,
            lead_days=3, target_cover_days=10, pack_size=6)
        self.assertEqual(rec.suggested_units, 12)  # 10 rounded up to packs of 6
        self.assertEqual(rec.urgency, "stockout_risk")

    def test_healthy_and_no_demand_signal(self):
        healthy = replenishment_recommendation(
            "SKU-1", on_hand=500, average_daily_demand_milli=1_000, lead_days=5)
        self.assertEqual((healthy.suggested_units, healthy.urgency), (0, "none"))
        no_demand = replenishment_recommendation("SKU-1", on_hand=0)
        self.assertEqual((no_demand.suggested_units, no_demand.days_of_cover), (0, None))


class AllocationTest(unittest.TestCase):
    LOTS = (
        Lot("L2", 5, date(2026, 12, 10), date(2027, 1, 5)),
        Lot("L1", 5, date(2026, 12, 1), date(2027, 2, 1)),
        Lot("L3", 5, date(2026, 12, 5), date(2026, 12, 20)),
    )

    def test_fifo_takes_oldest_receipt_first(self):
        alloc = allocate_lots(self.LOTS, 7, "fifo", TODAY)
        self.assertEqual([(line.lot_id, line.quantity) for line in alloc.lines],
                         [("L1", 5), ("L3", 2)])
        self.assertEqual(alloc.shortfall, 0)

    def test_fefo_takes_earliest_expiry_first(self):
        alloc = allocate_lots(self.LOTS, 7, "fefo", TODAY)
        self.assertEqual([(line.lot_id, line.quantity) for line in alloc.lines],
                         [("L3", 5), ("L2", 2)])

    def test_expired_lots_excluded_and_shortfall_reported(self):
        lots = self.LOTS + (Lot("LX", 9, date(2026, 1, 1), date(2026, 12, 1)),)
        alloc = allocate_lots(lots, 20, "fefo", TODAY)
        self.assertEqual((alloc.allocated, alloc.shortfall, alloc.expired_excluded),
                         (15, 5, 9))

    def test_fefo_needs_today_and_duplicates_rejected(self):
        with self.assertRaises(ExpansionError):
            allocate_lots(self.LOTS, 1, "fefo")
        with self.assertRaises(ExpansionError):
            allocate_lots(self.LOTS + self.LOTS[:1], 1, "fifo", TODAY)


class ReportScheduleTest(unittest.TestCase):
    def test_cadences_and_month_end_clamp(self):
        self.assertEqual(next_report_due("daily", TODAY), date(2026, 12, 19))
        self.assertEqual(next_report_due("weekly", TODAY), date(2026, 12, 25))
        self.assertEqual(next_report_due("monthly", date(2026, 1, 31)), date(2026, 2, 28))
        self.assertEqual(next_report_due("monthly", date(2026, 12, 15)), date(2027, 1, 15))

    def test_due_and_overdue(self):
        schedule = report_schedule("stock", "weekly", date(2026, 12, 1), TODAY)
        self.assertTrue(schedule.is_due)
        self.assertEqual(schedule.overdue_days, 10)

    def test_exception_alerts(self):
        alerts = exception_alerts({"stockouts": 12, "margin": 5},
                                  {"stockouts": ("above", 10), "margin": ("below", 8)})
        self.assertEqual([(a.metric, a.breached) for a in alerts],
                         [("margin", True), ("stockouts", True)])


class ConnectorTest(unittest.TestCase):
    def test_retry_backoff_capped(self):
        self.assertEqual(connector_retry_delay_seconds(1), 30)
        self.assertEqual(connector_retry_delay_seconds(3), 120)
        self.assertEqual(connector_retry_delay_seconds(20), 3600)

    def test_health_states(self):
        self.assertEqual(connector_health("shopify", enabled=False).state, "disabled")
        self.assertEqual(connector_health("ebay", consecutive_failures=6).state, "down")
        self.assertEqual(connector_health("otto", consecutive_failures=1).state, "degraded")
        self.assertEqual(connector_health("kaufland").reason, "never_succeeded")
        self.assertEqual(connector_health("shopify", last_success_age_minutes=5).state,
                         "healthy")
        self.assertEqual(connector_health("shopify", last_success_age_minutes=500).reason,
                         "sync_stale")

    def test_duplicate_protection(self):
        seen = {"evt-1": "fp-a"}
        self.assertEqual(classify_connector_event(seen, "evt-2", "fp-b").outcome, "new")
        self.assertEqual(classify_connector_event(seen, "evt-1", "fp-a").outcome, "replay")
        self.assertEqual(classify_connector_event(seen, "evt-1", "fp-z").outcome, "conflict")
        self.assertEqual(seen, {"evt-1": "fp-a"})  # never mutated

    def test_channel_sync_never_oversells(self):
        plan = channel_sync_plan("SKU-1", "shopify", on_hand=10, reserved=4,
                                 safety_buffer=2, price_cents=1_999,
                                 channel_quantity=10, channel_price_cents=1_899)
        self.assertEqual(plan.publish_quantity, 4)
        self.assertTrue(plan.stock_changed and plan.price_changed)
        self.assertTrue(plan.oversell_protected)
        negative = channel_sync_plan("SKU-1", "ebay", on_hand=1, reserved=5,
                                     price_cents=100)
        self.assertEqual(negative.publish_quantity, 0)

    def test_reconciliation_flags_overstatement(self):
        self.assertEqual(reconcile_channel_stock("SKU-1", 4, 4).state, "matched")
        over = reconcile_channel_stock("SKU-1", 4, 9)
        self.assertEqual((over.state, over.difference), ("channel_overstates", 5))
        self.assertEqual(reconcile_channel_stock("SKU-1", 4, 1).state,
                         "channel_understates")


class IntegrationApiTest(unittest.TestCase):
    def test_company_and_scope_boundaries(self):
        base = dict(credential_company="co-1", requested_company="co-1",
                    scopes=("stock.read",), required_scope="stock.read")
        self.assertTrue(credential_authorizes(**base).allowed)
        other = credential_authorizes(**{**base, "requested_company": "co-2"})
        self.assertEqual(other.reason, "company_scope_mismatch")
        missing = credential_authorizes(**{**base, "required_scope": "orders.write"})
        self.assertEqual(missing.reason, "scope_not_granted")
        self.assertEqual(credential_authorizes(**base, revoked=True).reason,
                         "credential_revoked")
        expired = credential_authorizes(**base, expires_on=date(2026, 1, 1), today=TODAY)
        self.assertEqual(expired.reason, "credential_expired")

    def test_signed_event_roundtrip_tamper_and_stale(self):
        body = b'{"event":"order.created"}'
        signature = sign_event("s3cret", 1_000, body)
        self.assertTrue(verify_event_signature("s3cret", 1_000, body, signature, now=1_100))
        self.assertFalse(verify_event_signature("s3cret", 1_000, b"{}", signature, now=1_100))
        self.assertFalse(verify_event_signature("wrong", 1_000, body, signature, now=1_100))
        self.assertFalse(verify_event_signature("s3cret", 1_000, body, signature, now=9_999))


class SubscriptionAdminTest(unittest.TestCase):
    def test_fleet_summary(self):
        summary = subscription_admin_summary([
            {"id": "dep-b", "status": "active", "plan": "retail",
             "can_expand": True, "outstanding_cents": 0},
            {"id": "dep-a", "status": "expired", "plan": "retail",
             "can_expand": False, "outstanding_cents": 2_500},
            {"id": "dep-c", "status": "active", "plan": None,
             "can_expand": False, "outstanding_cents": 100},
        ])
        self.assertEqual(summary.deployments, 3)
        self.assertEqual(summary.by_status, (("active", 2), ("expired", 1)))
        self.assertEqual(summary.expansion_blocked, ("dep-a", "dep-c"))
        self.assertEqual(summary.outstanding_cents, 2_600)


class PickingTransferTest(unittest.TestCase):
    def test_route_is_nearest_neighbour_with_return_leg(self):
        route = picking_route([PickStop("far", 10, 0), PickStop("near", 1, 0),
                               PickStop("mid", 5, 0)])
        self.assertEqual(route.stops, ("near", "mid", "far"))
        self.assertEqual(route.travel_units, 20)

    def test_route_ties_break_by_stop_id(self):
        route = picking_route([PickStop("b", 1, 1), PickStop("a", 1, 1)])
        self.assertEqual(route.stops, ("a", "b"))

    def test_transfers_respect_donor_and_receiver_minimums(self):
        suggestions = transfer_suggestions(
            "SKU-1", {"wh-a": 20, "wh-b": 2, "wh-c": 0},
            {"wh-a": 10, "wh-b": 8, "wh-c": 5})
        self.assertEqual([(s.from_warehouse, s.to_warehouse, s.quantity)
                          for s in suggestions],
                         [("wh-a", "wh-b", 6), ("wh-a", "wh-c", 4)])
        self.assertTrue(all(s.requires_approval for s in suggestions))

    def test_no_surplus_no_suggestions(self):
        self.assertEqual(transfer_suggestions("SKU-1", {"wh-a": 5}, {"wh-a": 5}), ())


class BaselineTest(unittest.TestCase):
    def test_improvement_against_baseline(self):
        result = baseline_comparison("stockouts", 20, 15)
        self.assertEqual((result.change_percent, result.improved), (-25, True))
        worse = baseline_comparison("duplicate_events", 4, 6)
        self.assertEqual((worse.change_percent, worse.improved), (50, False))

    def test_zero_baseline_is_unmeasurable_not_infinite(self):
        result = baseline_comparison("overselling_incidents", 0, 0)
        self.assertIsNone(result.change_percent)
        self.assertIsNone(result.improved)


if __name__ == "__main__":
    unittest.main()
