"""Preview persistence hookup: http layer + Frappe binding (#35)."""

import json
import sys
import types
import unittest

from smartstock import http_wiring
from smartstock.persistence_wiring import InMemoryPreviewStore

NOW = 1_800_000_000.0
HEADERS = {"Content-Type": "application/json", "Idempotency-Key": "k1"}
BODY = json.dumps({"endpoint": "pos.checkout_preview",
                   "payload": {"amount_cents": 880}})


def session():
    return "ops@example.com", ["manage_orders"]


def handler_factory(calls):
    def handler(body):
        calls.append(body)
        return {"total_cents": 880}
    return {"pos.checkout_preview": handler}


class HttpHookupTests(unittest.TestCase):
    def call(self, calls, **kw):
        return http_wiring.handle_request(
            "POST", HEADERS, BODY, session=session,
            handlers=handler_factory(calls), now=NOW, **kw)

    def test_no_persistence_config_is_plain_dispatch(self):
        calls = []
        status, env = self.call(calls)
        self.assertEqual(status, 200)
        self.assertNotIn("persistence", env)
        self.assertEqual(len(calls), 1)

    def test_disabled_config_marks_disabled_and_runs(self):
        calls = []
        status, env = self.call(calls, persistence_config={},
                                persistence_store=InMemoryPreviewStore())
        self.assertEqual((status, env["persistence"]), (200, "disabled"))
        self.assertEqual(len(calls), 1)

    def test_enabled_stores_then_replays_without_rerunning(self):
        calls, store = [], InMemoryPreviewStore()
        kw = dict(persistence_config={"enabled": True, "ttl_seconds": 3600},
                  persistence_store=store)
        s1, e1 = self.call(calls, **kw)
        s2, e2 = self.call(calls, **kw)
        self.assertEqual((s1, e1["persistence"]), (200, "stored"))
        self.assertEqual((s2, e2["persistence"]), (200, "replayed"))
        self.assertTrue(e2["replayed"])
        self.assertEqual(len(calls), 1)

    def test_same_key_different_payload_is_409(self):
        calls, store = [], InMemoryPreviewStore()
        kw = dict(persistence_config={"enabled": True, "ttl_seconds": 3600},
                  persistence_store=store)
        self.call(calls, **kw)
        other = json.dumps({"endpoint": "pos.checkout_preview",
                            "payload": {"amount_cents": 870}})
        status, env = http_wiring.handle_request(
            "POST", HEADERS, other, session=session,
            handlers=handler_factory(calls), now=NOW, **kw)
        self.assertEqual(status, 409)
        self.assertEqual(env["error"]["code"], "idempotency_conflict")
        self.assertEqual(len(calls), 1)

    def test_enabled_without_store_is_503_and_never_runs(self):
        calls = []
        status, env = self.call(
            calls, persistence_config={"enabled": True, "ttl_seconds": 3600},
            persistence_store=None)
        self.assertEqual(status, 503)
        self.assertEqual(env["error"]["code"], "persistence_unavailable")
        self.assertEqual(calls, [])

    def test_payload_cannot_enable_persistence(self):
        calls = []
        body = json.dumps({
            "endpoint": "pos.checkout_preview",
            "payload": {"amount_cents": 880,
                        "smartstock_preview_persistence":
                            {"enabled": True, "ttl_seconds": 3600}}})
        status, env = http_wiring.handle_request(
            "POST", HEADERS, body, session=session,
            handlers=handler_factory(calls), now=NOW,
            persistence_config={}, persistence_store=InMemoryPreviewStore())
        self.assertEqual(env["persistence"], "disabled")
        self.assertEqual(len(calls), 1)

    def test_read_only_endpoint_not_required(self):
        calls = []
        body = json.dumps({"endpoint": "reporting.report_preview",
                           "payload": {}})
        status, env = http_wiring.handle_request(
            "POST", HEADERS, body, session=session,
            handlers={"reporting.report_preview": lambda b: {"rows": 0}},
            now=NOW,
            persistence_config={"enabled": True, "ttl_seconds": 3600},
            persistence_store=InMemoryPreviewStore())
        self.assertEqual((status, env["persistence"]), (200, "not_required"))


class FakeCache:
    def __init__(self):
        self.data = {}

    def get_value(self, key):
        return self.data.get(key)

    def set_value(self, key, value, expires_in_sec=None):
        self.data[key] = value

    def delete_value(self, key):
        self.data.pop(key, None)

    def get_keys(self, pattern):
        prefix = pattern.rstrip("*")
        return [k for k in self.data if k.startswith(prefix)]


def load_preview(conf, user="ops@example.com", cache=None):
    frappe = types.ModuleType("frappe")
    frappe.conf = conf
    frappe.session = types.SimpleNamespace(user=user)
    frappe.response = {}
    frappe.cache = cache
    frappe.whitelist = lambda methods=None: (lambda fn: fn)
    frappe.request = types.SimpleNamespace(
        method="POST", headers=dict(HEADERS), get_data=lambda: BODY)
    registry = types.ModuleType("smartstock.handler_registry")
    registry.build_handlers = lambda config_provider=None: {}
    sys.modules["frappe"] = frappe
    sys.modules["smartstock.handler_registry"] = registry
    sys.modules.pop("smartstock.api.preview", None)
    import importlib
    preview = importlib.import_module("smartstock.api.preview")
    return frappe, preview


BASE_CONF = {"smartstock_preview_capabilities":
             {"ops@example.com": ["manage_orders"]}}


class PreviewBindingTests(unittest.TestCase):
    def test_unconfigured_persistence_dispatches_disabled(self):
        frappe, preview = load_preview(dict(BASE_CONF))
        calls = []
        preview.register_handler(
            "pos.checkout_preview",
            lambda b: calls.append(b) or {"total_cents": 880})
        env = preview.dispatch_preview()
        self.assertTrue(env["ok"])
        self.assertEqual(env["persistence"], "disabled")
        self.assertEqual(frappe.response["http_status_code"], 200)

    def test_cache_backend_replays_across_requests(self):
        conf = {**BASE_CONF,
                "smartstock_preview_persistence":
                    {"enabled": True, "ttl_seconds": 3600},
                "smartstock_preview_store": {"backend": "cache"}}
        frappe, preview = load_preview(conf, cache=FakeCache())
        calls = []
        preview.register_handler(
            "pos.checkout_preview",
            lambda b: calls.append(b) or {"total_cents": 880})
        first = preview.dispatch_preview()
        second = preview.dispatch_preview()
        self.assertEqual(first["persistence"], "stored")
        self.assertEqual(second["persistence"], "replayed")
        self.assertEqual(len(calls), 1)

    def test_enabled_but_no_backend_refuses_503(self):
        conf = {**BASE_CONF,
                "smartstock_preview_persistence":
                    {"enabled": True, "ttl_seconds": 3600}}
        frappe, preview = load_preview(conf)
        calls = []
        preview.register_handler(
            "pos.checkout_preview",
            lambda b: calls.append(b) or {"total_cents": 880})
        env = preview.dispatch_preview()
        self.assertFalse(env["ok"])
        self.assertEqual(frappe.response["http_status_code"], 503)
        self.assertEqual(calls, [])

    def test_db_backend_uses_registered_callables(self):
        conf = {**BASE_CONF,
                "smartstock_preview_persistence":
                    {"enabled": True, "ttl_seconds": 3600},
                "smartstock_preview_store": {"backend": "db"}}
        frappe, preview = load_preview(conf)
        rows = {}
        preview.register_preview_db(
            fetch=lambda k: rows.get(k),
            upsert=lambda k, v, exp: rows.__setitem__(k, v),
            delete=lambda k: rows.pop(k, None),
            scan=lambda: [{'record_key': k, 'record_json': v} for k, v in rows.items()])
        preview.register_handler(
            "pos.checkout_preview", lambda b: {"total_cents": 880})
        env = preview.dispatch_preview()
        self.assertEqual(env["persistence"], "stored")
        self.assertEqual(len(rows), 1)

    def test_status_counts_only_and_guest_refused(self):
        conf = {**BASE_CONF,
                "smartstock_preview_persistence":
                    {"enabled": True, "ttl_seconds": 3600},
                "smartstock_preview_store": {"backend": "cache"}}
        frappe, preview = load_preview(conf, cache=FakeCache())
        preview.register_handler(
            "pos.checkout_preview", lambda b: {"total_cents": 880})
        preview.dispatch_preview()
        status = preview.preview_persistence_status()
        self.assertTrue(status["ok"])
        self.assertEqual(status["live"], 1)
        self.assertNotIn("ops@example.com", str(status))
        frappe2, preview2 = load_preview(conf, user="Guest",
                                         cache=FakeCache())
        refused = preview2.preview_persistence_status()
        self.assertFalse(refused["ok"])
        self.assertEqual(frappe2.response["http_status_code"], 401)

    def test_status_disabled_when_unconfigured(self):
        frappe, preview = load_preview(dict(BASE_CONF))
        status = preview.preview_persistence_status()
        self.assertEqual(status["persistence"], "disabled")
        self.assertEqual(frappe.response["http_status_code"], 200)


if __name__ == "__main__":
    unittest.main()
