"""SS-21 (#57) commercial wiring: fail-closed config, strict rows."""

import unittest
from datetime import date

from smartstock.commercial_wiring import (
    CommercialWiringError,
    allocation_preview,
    api_credential_preview,
    baseline_preview,
    channel_sync_preview,
    connector_preview,
    loyalty_preview,
    picking_preview,
    pipeline_preview,
    replenishment_preview,
    scheduled_reports_preview,
    signed_event_preview,
    subscription_admin_preview,
    verify_event_preview,
    voucher_preview,
)

TODAY = date(2026, 12, 19)
CONFIG = {
    "smartstock_expansion_capabilities": [
        "pipeline", "loyalty", "vouchers", "replenishment", "allocation",
        "scheduled_reports", "connectors", "channel_sync", "api_events",
        "subscription_admin", "picking",
    ],
    "smartstock_loyalty_program": {
        "points_per_euro": 2, "cents_per_point": 1, "max_basket_percent": 50,
    },
    "smartstock_voucher_catalog": {
        "WELCOME10": {"percent_off": 10, "minimum_basket_cents": 2000,
                      "valid_until": "2026-12-31", "single_use": True},
        "FIXED500": {"amount_off_cents": 500, "single_use": False},
    },
    "smartstock_allocation_strategy": "fefo",
    "smartstock_connector_channels": ["shopify", "ebay"],
    "smartstock_channel_safety_buffer": 2,
    "smartstock_api_credentials": {
        "cred-1": {"company": "acme", "scopes": ["stock.read", "bogus"],
                   "revoked": False, "expires_on": "2027-01-31",
                   "secret": "test-signing-secret"},
        "cred-2": {"company": "acme", "scopes": ["orders.read"],
                   "revoked": True, "secret": "other-secret"},
    },
    "smartstock_subscription_admins": ["ops-1"],
}


class CommercialWiringTests(unittest.TestCase):
    def test_capabilities_default_off(self):
        with self.assertRaises(CommercialWiringError) as ctx:
            loyalty_preview({}, 10000)
        self.assertEqual(str(ctx.exception), "capability_not_enabled")
        with self.assertRaises(CommercialWiringError):
            pipeline_preview({"smartstock_expansion_capabilities": ["loyalty"]},
                             {"id": "opp-1", "customer_id": "cust-1",
                              "stage": "lead", "value_cents": 100,
                              "last_activity_on": "2026-12-18"},
                             "qualified", TODAY)

    def test_pipeline_transition_and_weighted_value(self):
        preview = pipeline_preview(
            CONFIG,
            {"id": "opp-1", "customer_id": "cust-1", "stage": "proposal",
             "value_cents": 100000, "last_activity_on": "2026-11-01"},
            "negotiation", TODAY)
        self.assertTrue(preview["allowed"])
        self.assertEqual(preview["weighted_value_cents"], 80000)
        self.assertTrue(preview["stale"])
        self.assertFalse(preview["applied"])

    def test_pipeline_won_is_terminal_and_bad_rows_refused(self):
        preview = pipeline_preview(
            CONFIG,
            {"id": "opp-1", "customer_id": "cust-1", "stage": "won",
             "value_cents": 5000, "last_activity_on": "2026-12-18"},
            "lead", TODAY)
        self.assertFalse(preview["allowed"])
        self.assertEqual(preview["reason"], "won_is_terminal")
        with self.assertRaises(CommercialWiringError):
            pipeline_preview(CONFIG, {"id": "opp 1"}, "lead", TODAY)

    def test_loyalty_earn_and_capped_redeem(self):
        preview = loyalty_preview(CONFIG, 10000, balance_points=9000,
                                  requested_points=9000)
        self.assertEqual(preview["points_earned"], 200)
        self.assertEqual(preview["points_redeemed"], 5000)
        self.assertEqual(preview["discount_cents"], 5000)
        self.assertEqual(preview["payable_cents"], 5000)
        self.assertEqual(preview["reason"], "capped_by_basket_share")

    def test_loyalty_unconfigured_program_refused(self):
        config = {"smartstock_expansion_capabilities": ["loyalty"]}
        with self.assertRaises(CommercialWiringError) as ctx:
            loyalty_preview(config, 10000)
        self.assertEqual(str(ctx.exception),
                         "loyalty_program_not_configured")

    def test_voucher_catalog_terms_and_single_use(self):
        preview = voucher_preview(CONFIG, "WELCOME10", 10000, TODAY)
        self.assertTrue(preview["allowed"])
        self.assertEqual(preview["discount_cents"], 1000)
        reused = voucher_preview(CONFIG, "WELCOME10", 10000, TODAY,
                                 redeemed_codes=["WELCOME10"])
        self.assertFalse(reused["allowed"])
        self.assertEqual(reused["reason"], "voucher_already_redeemed")
        reusable = voucher_preview(CONFIG, "FIXED500", 300, TODAY,
                                   redeemed_codes=["FIXED500"])
        self.assertTrue(reusable["allowed"])
        self.assertEqual(reusable["payable_cents"], 0)

    def test_voucher_unknown_code_refused(self):
        with self.assertRaises(CommercialWiringError) as ctx:
            voucher_preview(CONFIG, "NOPE", 10000, TODAY)
        self.assertEqual(str(ctx.exception), "voucher_not_configured")

    def test_replenishment_requires_approval_never_autonomous(self):
        previews = replenishment_preview(CONFIG, [{
            "sku": "RAM-001", "on_hand": 5, "reserved": 2, "incoming": 0,
            "average_daily_demand_milli": 1000, "lead_days": 7,
            "safety_days": 3, "target_cover_days": 30, "pack_size": 10,
        }])
        self.assertEqual(previews[0]["projected_units"], 3)
        self.assertEqual(previews[0]["reorder_point"], 10)
        self.assertEqual(previews[0]["suggested_units"], 30)
        self.assertEqual(previews[0]["urgency"], "stockout_risk")
        self.assertTrue(previews[0]["requires_approval"])
        self.assertFalse(previews[0]["autonomous_purchase"])
        with self.assertRaises(CommercialWiringError):
            replenishment_preview(CONFIG, [{"sku": "RAM-001", "on_hand": -1}])

    def test_fefo_allocation_excludes_expired(self):
        preview = allocation_preview(CONFIG, [
            {"lot_id": "lot-old", "quantity": 5,
             "received_on": "2026-01-01", "expires_on": "2026-12-01"},
            {"lot_id": "lot-soon", "quantity": 4,
             "received_on": "2026-06-01", "expires_on": "2027-01-15"},
            {"lot_id": "lot-later", "quantity": 4,
             "received_on": "2026-05-01", "expires_on": "2027-06-01"},
        ], 6, TODAY)
        self.assertEqual(preview["strategy"], "fefo")
        self.assertEqual(preview["lines"],
                         ({"lot_id": "lot-soon", "quantity": 4},
                          {"lot_id": "lot-later", "quantity": 2}))
        self.assertEqual(preview["expired_excluded"], 5)
        self.assertEqual(preview["shortfall"], 0)

    def test_allocation_strategy_must_be_configured(self):
        config = {"smartstock_expansion_capabilities": ["allocation"]}
        with self.assertRaises(CommercialWiringError) as ctx:
            allocation_preview(config, [], 1, TODAY)
        self.assertEqual(str(ctx.exception),
                         "allocation_strategy_not_configured")

    def test_scheduled_reports_and_alerts(self):
        preview = scheduled_reports_preview(
            CONFIG,
            [{"name": "daily-stock", "cadence": "daily",
              "last_sent_on": "2026-12-17"},
             {"name": "monthly-finance", "cadence": "monthly",
              "last_sent_on": "2026-11-30"}],
            {"stockouts": 12, "overselling": 0},
            {"stockouts": ["above", 10], "overselling": ["above", 0]},
            TODAY)
        self.assertTrue(preview["schedules"][0]["is_due"])
        self.assertEqual(preview["schedules"][0]["overdue_days"], 1)
        self.assertEqual(preview["schedules"][1]["due_on"], "2026-12-30")
        breached = [a["metric"] for a in preview["alerts"] if a["breached"]]
        self.assertEqual(breached, ["stockouts"])
        self.assertFalse(preview["sent"])

    def test_connector_health_and_duplicate_protection(self):
        state = {"enabled": True, "consecutive_failures": 6,
                 "last_success_age_minutes": 500}
        event = {"event_id": "evt-1", "payload": {"order": "A-1"}}
        first = connector_preview(CONFIG, "shopify", state, event=event)
        self.assertEqual(first["state"], "down")
        self.assertEqual(first["duplicate"]["outcome"], "new")
        seen = {"evt-1": first["duplicate"]["fingerprint"]}
        replay = connector_preview(CONFIG, "shopify", state, event=event,
                                   seen_events=seen)
        self.assertEqual(replay["duplicate"]["outcome"], "replay")
        self.assertFalse(replay["duplicate"]["accepted"])
        conflict = connector_preview(
            CONFIG, "shopify", state,
            event={"event_id": "evt-1", "payload": {"order": "A-2"}},
            seen_events=seen)
        self.assertEqual(conflict["duplicate"]["outcome"], "conflict")

    def test_connector_channel_evaluated_independently(self):
        with self.assertRaises(CommercialWiringError) as ctx:
            connector_preview(CONFIG, "kaufland", {"enabled": True})
        self.assertEqual(str(ctx.exception), "channel_not_configured")
        disabled = connector_preview(CONFIG, "ebay", {"enabled": False})
        self.assertEqual(disabled["state"], "disabled")

    def test_channel_sync_never_oversells(self):
        plans = channel_sync_preview(CONFIG, "shopify", [{
            "sku": "RAM-001", "on_hand": 10, "reserved": 3,
            "price_cents": 4999, "channel_quantity": 9,
            "channel_price_cents": 4999, "reported_quantity": 8,
        }, {
            "sku": "SSD-002", "on_hand": 1, "reserved": 4,
            "price_cents": 8999,
        }])
        self.assertEqual(plans[0]["publish_quantity"], 5)
        self.assertTrue(plans[0]["stock_changed"])
        self.assertFalse(plans[0]["price_changed"])
        self.assertTrue(plans[0]["oversell_protected"])
        self.assertEqual(plans[0]["reconciliation"]["state"],
                         "channel_overstates")
        self.assertEqual(plans[1]["publish_quantity"], 0)
        self.assertFalse(plans[1]["published"])

    def test_api_credential_scope_company_and_revocation(self):
        allowed = api_credential_preview(CONFIG, "cred-1", "acme",
                                         "stock.read", TODAY)
        self.assertTrue(allowed["allowed"])
        self.assertNotIn("secret", allowed)
        wrong_company = api_credential_preview(CONFIG, "cred-1", "other",
                                               "stock.read", TODAY)
        self.assertEqual(wrong_company["reason"], "company_scope_mismatch")
        wrong_scope = api_credential_preview(CONFIG, "cred-1", "acme",
                                             "orders.write", TODAY)
        self.assertEqual(wrong_scope["reason"], "scope_not_granted")
        revoked = api_credential_preview(CONFIG, "cred-2", "acme",
                                         "orders.read", TODAY)
        self.assertEqual(revoked["reason"], "credential_revoked")
        with self.assertRaises(CommercialWiringError):
            api_credential_preview(CONFIG, "cred-9", "acme", "stock.read",
                                   TODAY)

    def test_signed_event_round_trip_and_stale_rejection(self):
        event = {"type": "stock.changed", "payload": {"sku": "RAM-001"}}
        signed = signed_event_preview(CONFIG, "cred-1", event, 1_700_000_000)
        self.assertFalse(signed["delivered"])
        verified = verify_event_preview(
            CONFIG, "cred-1", event, 1_700_000_000, signed["signature"],
            now=1_700_000_100)
        self.assertTrue(verified["verified"])
        stale = verify_event_preview(
            CONFIG, "cred-1", event, 1_700_000_000, signed["signature"],
            now=1_700_001_000)
        self.assertFalse(stale["verified"])
        forged = verify_event_preview(
            CONFIG, "cred-1", event, 1_700_000_000, "0" * 64,
            now=1_700_000_100)
        self.assertFalse(forged["accepted"])

    def test_subscription_admin_operator_gate(self):
        summary = subscription_admin_preview(CONFIG, "ops-1", [
            {"id": "dep-1", "status": "active", "plan": "pro",
             "can_expand": True, "outstanding_cents": 0},
            {"id": "dep-2", "status": "suspended", "plan": "pro",
             "can_expand": False, "outstanding_cents": 12000},
        ])
        self.assertEqual(summary["deployments"], 2)
        self.assertEqual(summary["expansion_blocked"], ("dep-2",))
        self.assertEqual(summary["outstanding_cents"], 12000)
        with self.assertRaises(CommercialWiringError) as ctx:
            subscription_admin_preview(CONFIG, "mallory", [])
        self.assertEqual(str(ctx.exception), "operator_not_configured")

    def test_picking_route_and_transfer_suggestions(self):
        preview = picking_preview(
            CONFIG,
            [{"stop_id": "s-far", "aisle": 9, "bay": 9},
             {"stop_id": "s-near", "aisle": 1, "bay": 2}],
            sku="RAM-001",
            positions={"wh-a": 20, "wh-b": 2},
            minimums={"wh-a": 10, "wh-b": 8})
        self.assertEqual(preview["stops"], ("s-near", "s-far"))
        self.assertEqual(preview["transfer_suggestions"], ({
            "sku": "RAM-001", "from_warehouse": "wh-a",
            "to_warehouse": "wh-b", "quantity": 6,
            "requires_approval": True},))
        self.assertFalse(preview["applied"])

    def test_baseline_comparison_pairs(self):
        comparisons = baseline_preview(
            CONFIG,
            {"stockout_rate": 20, "overselling_incidents": 0},
            {"stockout_rate": 10, "overselling_incidents": 0})
        by_metric = {c["metric"]: c for c in comparisons}
        self.assertEqual(by_metric["stockout_rate"]["change_percent"], -50)
        self.assertTrue(by_metric["stockout_rate"]["improved"])
        self.assertIsNone(by_metric["overselling_incidents"]["improved"])
        with self.assertRaises(CommercialWiringError):
            baseline_preview(CONFIG, {"stockout_rate": 20}, {})


if __name__ == "__main__":
    unittest.main()
