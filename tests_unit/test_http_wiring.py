import json
import sys
import types
import unittest

from smartstock import http_wiring

JSON = {"Content-Type": "application/json"}
SESSION = lambda: ("ops@example.com", ["manage_orders", "receive_stock"])  # noqa: E731
HANDLERS = {"sales.intake_preview": lambda payload: {"echo": payload, "api_key": "x"}}


def body(**kw):
    return json.dumps(kw)


class HandleRequestTests(unittest.TestCase):
    def call(self, method="POST", headers=None, raw=None, session=SESSION, handlers=HANDLERS):
        return http_wiring.handle_request(
            method, JSON if headers is None else headers, raw,
            session=session, handlers=handlers,
        )

    def test_happy_path_redacts_and_echoes_key(self):
        status, env = self.call(
            headers={**JSON, "Idempotency-Key": "k-1"},
            raw=body(endpoint="sales.intake_preview", payload={"a": 1}),
        )
        self.assertEqual(status, 200)
        self.assertTrue(env["ok"])
        self.assertEqual(env["idempotency_key"], "k-1")
        self.assertEqual(env["result"]["api_key"], "***")

    def test_body_idempotency_fallback(self):
        status, env = self.call(raw=body(
            endpoint="sales.intake_preview", payload={}, idempotency_key="k-2"))
        self.assertEqual((status, env["idempotency_key"]), (200, "k-2"))

    def test_method_not_allowed(self):
        status, env = self.call(method="GET", raw=body(endpoint="sales.intake_preview"))
        self.assertEqual((status, env["error"]["code"]), (405, "method_not_allowed"))

    def test_content_type_required(self):
        status, env = self.call(headers={"Content-Type": "text/plain"}, raw="{}")
        self.assertEqual(status, 415)
        status, _ = self.call(headers={"content-type": "application/json; charset=utf-8"},
                              raw=body(endpoint="sales.intake_preview", payload={},
                                       idempotency_key="k"))
        self.assertEqual(status, 200)

    def test_invalid_json_and_non_object(self):
        for raw in ("{nope", "[1,2]", "", None, b"\xff\xfe"):
            status, env = self.call(raw=raw)
            self.assertEqual(status, 400, raw)
            self.assertFalse(env["ok"])

    def test_oversized_body(self):
        raw = body(endpoint="sales.intake_preview",
                   payload={"x": "y" * (http_wiring.MAX_BODY_BYTES + 1)})
        status, env = self.call(raw=raw)
        self.assertEqual((status, env["error"]["code"]), (413, "payload_too_large"))

    def test_guest_and_missing_session_refused(self):
        raw = body(endpoint="sales.intake_preview", payload={}, idempotency_key="k")
        for session in (lambda: ("Guest", ["manage_orders"]), lambda: None, None,
                        lambda: 1 / 0):
            status, env = self.call(raw=raw, session=session)
            self.assertEqual((status, env["error"]["code"]), (401, "unauthenticated"))

    def test_forbidden_and_unknown_and_unconfigured(self):
        raw = body(endpoint="dispatch.plan_preview", payload={}, idempotency_key="k")
        status, env = self.call(raw=raw)
        self.assertEqual((status, env["error"]["code"]), (403, "forbidden"))
        status, env = self.call(raw=body(endpoint="nope", payload={}))
        self.assertEqual((status, env["error"]["code"]), (404, "unknown_endpoint"))
        status, env = self.call(
            raw=body(endpoint="sales.intake_preview", payload={}, idempotency_key="k"),
            handlers={})
        self.assertEqual((status, env["error"]["code"]), (503, "not_configured"))

    def test_missing_idempotency_key(self):
        status, env = self.call(raw=body(endpoint="sales.intake_preview", payload={}))
        self.assertEqual((status, env["error"]["code"]), (400, "idempotency_key_required"))

    def test_handler_failure_is_generic_500(self):
        def boom(payload):
            raise RuntimeError("secret internals")
        status, env = self.call(
            raw=body(endpoint="sales.intake_preview", payload={}, idempotency_key="k"),
            handlers={"sales.intake_preview": boom})
        self.assertEqual(status, 500)
        self.assertNotIn("secret internals", json.dumps(env))

    def test_catalogue_filtered_and_guest_refused(self):
        status, env = http_wiring.catalogue(session=SESSION)
        self.assertEqual(status, 200)
        names = {e["name"] for e in env["endpoints"]}
        self.assertIn("sales.intake_preview", names)
        self.assertNotIn("dispatch.plan_preview", names)
        status, _ = http_wiring.catalogue(session=lambda: ("Guest", []))
        self.assertEqual(status, 401)


class PreviewBindingTests(unittest.TestCase):
    def setUp(self):
        frappe = types.ModuleType("frappe")
        frappe.whitelist = lambda **kw: (lambda fn: fn)
        frappe.session = types.SimpleNamespace(user="ops@example.com")
        frappe.conf = {"smartstock_preview_capabilities":
                       {"ops@example.com": ["manage_orders"]}}
        frappe.response = {}
        frappe.request = types.SimpleNamespace(
            method="POST",
            headers={"Content-Type": "application/json", "Idempotency-Key": "k-9"},
            get_data=lambda: json.dumps(
                {"endpoint": "sales.intake_preview", "payload": {"n": 1}}).encode(),
        )
        sys.modules["frappe"] = frappe
        sys.modules.pop("smartstock.api.preview", None)
        import smartstock.api.preview as preview
        self.preview, self.frappe = preview, frappe

    def tearDown(self):
        sys.modules.pop("frappe", None)
        sys.modules.pop("smartstock.api.preview", None)

    def test_unregistered_handler_is_not_configured(self):
        env = self.preview.dispatch_preview()
        self.assertEqual(self.frappe.response["http_status_code"], 503)
        self.assertEqual(env["error"]["code"], "not_configured")

    def test_registered_handler_dispatches(self):
        self.preview.register_handler("sales.intake_preview", lambda p: {"n": p["n"]})
        env = self.preview.dispatch_preview()
        self.assertEqual(self.frappe.response["http_status_code"], 200)
        self.assertEqual(env["result"], {"n": 1})

    def test_unconfigured_user_has_no_capabilities(self):
        self.frappe.session.user = "stranger@example.com"
        self.preview.register_handler("sales.intake_preview", lambda p: {})
        env = self.preview.dispatch_preview()
        self.assertEqual(self.frappe.response["http_status_code"], 403)
        self.assertEqual(env["error"]["code"], "forbidden")


if __name__ == "__main__":
    unittest.main()
