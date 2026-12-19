"""Unit tests for smartstock.handler_registry (fake wiring modules)."""

import types
import unittest

from smartstock import handler_registry as registry


def fake_modules():
    reporting = types.SimpleNamespace(
        viewer_from_config=lambda cfg, uid: ("viewer", uid, cfg.get("k")),
        parse_definition_row=lambda row: ("definition", row),
        run_report_preview=lambda v, d, rows, cutoff=None: {
            "viewer": v, "definition": d, "rows": rows, "cutoff": cutoff},
    )
    portal = types.SimpleNamespace(
        account_from_config=lambda cfg, aid: ("account", aid),
        order_preview=lambda acc, row, session_customer_id=None: {
            "account": acc, "row": row, "session": session_customer_id},
    )
    localization = types.SimpleNamespace(
        parse_money_cents=lambda text, locale: 1234)
    security = types.SimpleNamespace(
        authorize_request=lambda cfg, **kw: {"config": cfg, **kw})
    migration = types.SimpleNamespace(
        rehearsal_preview=lambda cfg, op, site, export, **kw: {
            "operator": op, "site": site, "export": export, **kw})
    commercial = types.SimpleNamespace(
        channel_sync_preview=lambda cfg, ch, rows: {
            "channel": ch, "rows": rows, "cfg": cfg})
    subscription = types.SimpleNamespace(
        rebuild_subscription=lambda rows: ("subscription", rows),
        entitlement_preview=lambda sub, today, active: {
            "subscription": sub, "today": today, "active": active})
    modules = {
        "reporting_wiring": reporting, "portal_wiring": portal,
        "localization_wiring": localization, "security_wiring": security,
        "migration_wiring": migration, "commercial_wiring": commercial,
        "subscription_wiring": subscription,
    }
    for module_name, function_name in registry.BODY_BINDINGS.values():
        modules[module_name] = types.SimpleNamespace(**{
            function_name: (lambda fn: lambda body: {"fn": fn, "body": body})(
                function_name)})
    return modules


class HandlerRegistryTests(unittest.TestCase):
    def setUp(self):
        self.modules = fake_modules()
        self.handlers = registry.build_handlers(
            config_provider=lambda: {"k": "v"},
            importer=lambda name: self.modules[name])

    def test_binds_only_verified_endpoints(self):
        self.assertEqual(set(self.handlers),
                         set(registry.BINDINGS) | set(registry.BODY_BINDINGS))
        self.assertEqual(len(self.handlers), 21)

    def test_status_splits_catalogue(self):
        status = registry.registry_status()
        self.assertEqual(status["bound_count"], 21)
        self.assertEqual(status["unbound_count"], 0)
        self.assertEqual(status["bound_count"] + status["unbound_count"], 21)
        self.assertTrue(status["preview_only"])

    def test_body_bindings_match_catalogue_modules(self):
        from smartstock import api_wiring
        catalogue = {e.name: e.module for e in api_wiring.ENDPOINTS}
        for endpoint, (module_name, _fn) in registry.BODY_BINDINGS.items():
            self.assertEqual(catalogue[endpoint], module_name)
        for endpoint, (module_name, _r, _o) in registry.BINDINGS.items():
            self.assertEqual(catalogue[endpoint], module_name)

    def test_body_adapter_passes_payload_through(self):
        out = self.handlers["catalog.price_preview"](
            {"company_id": "c1", "sku": "ABC"})
        self.assertEqual(out, {"fn": "resolve_catalog_price",
                               "body": {"company_id": "c1", "sku": "ABC"}})

    def test_body_adapter_refuses_grant_injection(self):
        for key in ("config", "capabilities", "actor", "site_config"):
            with self.assertRaises(registry.HandlerRegistryError):
                self.handlers["approval.check"](
                    {"company_id": "c1", key: {"evil": True}})

    def test_body_adapter_refuses_empty_or_non_mapping(self):
        for bad in ({}, [], "x", None):
            with self.assertRaises(registry.HandlerRegistryError):
                self.handlers["pos.checkout_preview"](bad)

    def test_subscription_adapter_rebuilds_from_event_rows(self):
        out = self.handlers["subscription.entitlement_preview"](
            {"event_rows": [{"kind": "provisioned"}], "today": "2026-12-19",
             "active_warehouses": 2})
        self.assertEqual(out["subscription"],
                         ("subscription", [{"kind": "provisioned"}]))
        self.assertEqual(out["active"], 2)

    def test_reporting_adapter(self):
        out = self.handlers["reporting.report_preview"](
            {"user_id": "u1", "definition": {"name": "x"},
             "document_rows": [1], "cutoff": "2026-12-19"})
        self.assertEqual(out["viewer"], ("viewer", "u1", "v"))
        self.assertEqual(out["cutoff"], "2026-12-19")

    def test_portal_adapter(self):
        out = self.handlers["portal.order_preview"](
            {"account_id": "a1", "row": {"id": 1}})
        self.assertEqual(out["account"], ("account", "a1"))
        self.assertIsNone(out["session"])

    def test_localization_adapter(self):
        out = self.handlers["localization.money_parse"](
            {"text": "12,34", "locale": "de"})
        self.assertEqual(out, {"cents": 1234})

    def test_security_adapter_config_from_provider_not_payload(self):
        payload = {"operation": "op", "method": "POST", "session_row": {},
                   "membership_row": None, "claimed_row": None,
                   "now": "t", "site": "s", "user": "u"}
        out = self.handlers["security.authorize_preview"](payload)
        self.assertEqual(out["config"], {"k": "v"})
        self.assertFalse(out["external_grant_verified"])

    def test_migration_adapter(self):
        out = self.handlers["migration.rehearsal_preview"](
            {"operator": "o", "site": "s", "export": {},
             "outbound_disabled": True})
        self.assertTrue(out["outbound_disabled"])
        self.assertFalse(out["require_opening_stock"])

    def test_commercial_adapter(self):
        out = self.handlers["commercial.channel_sync_preview"](
            {"channel": "shopify", "stock_rows": []})
        self.assertEqual(out["cfg"], {"k": "v"})

    def test_unknown_key_refused(self):
        with self.assertRaises(registry.HandlerRegistryError):
            self.handlers["localization.money_parse"](
                {"text": "1", "locale": "de", "config": {"evil": True}})

    def test_missing_key_refused(self):
        with self.assertRaises(registry.HandlerRegistryError):
            self.handlers["localization.money_parse"]({"text": "1"})

    def test_non_mapping_payload_refused(self):
        with self.assertRaises(registry.HandlerRegistryError):
            self.handlers["localization.money_parse"](["text"])

    def test_no_config_provider_means_empty_config(self):
        handlers = registry.build_handlers(
            importer=lambda name: self.modules[name])
        out = handlers["commercial.channel_sync_preview"](
            {"channel": "c", "stock_rows": []})
        self.assertEqual(out["cfg"], {})

    def test_bad_config_provider_means_empty_config(self):
        handlers = registry.build_handlers(
            config_provider=lambda: "nope",
            importer=lambda name: self.modules[name])
        out = handlers["commercial.channel_sync_preview"](
            {"channel": "c", "stock_rows": []})
        self.assertEqual(out["cfg"], {})

    def test_config_provider_called_per_request(self):
        calls = []
        handlers = registry.build_handlers(
            config_provider=lambda: calls.append(1) or {},
            importer=lambda name: self.modules[name])
        handlers["commercial.channel_sync_preview"](
            {"channel": "c", "stock_rows": []})
        handlers["commercial.channel_sync_preview"](
            {"channel": "c", "stock_rows": []})
        self.assertEqual(len(calls), 2)

    def test_non_mapping_result_refused(self):
        self.modules["commercial_wiring"].channel_sync_preview = \
            lambda cfg, ch, rows: ["not", "a", "dict"]
        with self.assertRaises(registry.HandlerRegistryError):
            self.handlers["commercial.channel_sync_preview"](
                {"channel": "c", "stock_rows": []})

    def test_lazy_import_only_on_call(self):
        loaded = []
        registry.build_handlers(
            importer=lambda name: loaded.append(name) or self.modules[name])
        self.assertEqual(loaded, [])


if __name__ == "__main__":
    unittest.main()
