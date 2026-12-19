import unittest

from smartstock.api_wiring import ENDPOINTS, dispatch, list_endpoints, redact


def ok_handler(payload):
    return {"echo": payload, "total_cents": 100}


HANDLERS = {e.name: ok_handler for e in ENDPOINTS}
ALL_CAPS = sorted({e.capability for e in ENDPOINTS})


def call(name="finance.allocation_preview", **kw):
    kw.setdefault("actor", "user@example.com")
    kw.setdefault("capabilities", ALL_CAPS)
    kw.setdefault("payload", {"amount_cents": 300})
    kw.setdefault("idempotency_key", "key-1")
    kw.setdefault("handlers", HANDLERS)
    return dispatch(name, **kw)


class ApiWiringTests(unittest.TestCase):
    def test_catalogue_covers_all_wiring_slices(self):
        self.assertEqual([e.issue for e in ENDPOINTS], list(range(37, 58)))
        self.assertEqual(len(list_endpoints()), 21)

    def test_catalogue_filtered_by_capability(self):
        names = [e["name"] for e in list_endpoints(["receive_stock"])]
        self.assertEqual(names, ["receiving.putaway_preview"])
        self.assertEqual(list_endpoints([]), [])

    def test_happy_path_envelope(self):
        out = call()
        self.assertTrue(out["ok"])
        self.assertTrue(out["preview_only"])
        self.assertEqual(out["issue"], 48)
        self.assertEqual(out["idempotency_key"], "key-1")
        self.assertEqual(out["result"]["total_cents"], 100)

    def test_unknown_endpoint_refused(self):
        out = call("nope.nope")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["code"], "unknown_endpoint")

    def test_non_string_endpoint_refused(self):
        self.assertFalse(dispatch(42)["ok"])

    def test_wrong_method_refused(self):
        self.assertEqual(call(method="GET")["error"]["code"], "method_not_allowed")

    def test_missing_actor_refused_and_handler_not_called(self):
        called = []
        out = call(actor="  ", handlers={"finance.allocation_preview": lambda p: called.append(p)})
        self.assertEqual(out["error"]["code"], "unauthenticated")
        self.assertEqual(called, [])

    def test_missing_capability_refused(self):
        out = call("receiving.putaway_preview", capabilities=["manage_orders"])
        self.assertEqual(out["error"]["code"], "forbidden")

    def test_capabilities_wrong_type_fails_closed(self):
        self.assertEqual(call(capabilities="manage_orders")["error"]["code"], "forbidden")

    def test_idempotency_key_required_where_state_modelled(self):
        out = call(idempotency_key=None)
        self.assertEqual(out["error"]["code"], "idempotency_key_required")

    def test_read_only_preview_needs_no_idempotency_key(self):
        out = call("reporting.report_preview", idempotency_key=None)
        self.assertTrue(out["ok"])
        self.assertIsNone(out["idempotency_key"])

    def test_unconfigured_handler_refused(self):
        out = call(handlers={})
        self.assertEqual(out["error"]["code"], "not_configured")

    def test_payload_must_be_object(self):
        self.assertEqual(call(payload=[1, 2])["error"]["code"], "invalid_payload")

    def test_payload_none_becomes_empty_object(self):
        self.assertTrue(call(payload=None)["ok"])

    def test_deep_payload_refused(self):
        deep = cur = {}
        for _ in range(10):
            cur["a"] = {}
            cur = cur["a"]
        self.assertEqual(call(payload=deep)["error"]["code"], "payload_too_deep")

    def test_unsupported_payload_type_refused(self):
        self.assertEqual(
            call(payload={"x": object()})["error"]["code"], "unsupported_payload_type"
        )

    def test_handler_exception_is_generic(self):
        def boom(payload):
            raise RuntimeError("db password hunter2")

        out = call(handlers={"finance.allocation_preview": boom})
        self.assertEqual(out["error"]["code"], "handler_failed")
        self.assertNotIn("hunter2", str(out))

    def test_handler_non_dict_result_refused(self):
        out = call(handlers={"finance.allocation_preview": lambda p: [1]})
        self.assertEqual(out["error"]["code"], "invalid_result")

    def test_secret_values_redacted_in_result(self):
        out = call(
            handlers={
                "finance.allocation_preview": lambda p: {
                    "api_key": "sk-live",
                    "nested": {"password": "x", "keep": 1},
                }
            }
        )
        self.assertEqual(out["result"]["api_key"], "***")
        self.assertEqual(out["result"]["nested"], {"password": "***", "keep": 1})

    def test_redact_leaves_plain_values(self):
        self.assertEqual(redact({"a": [1, "b", None]}), {"a": [1, "b", None]})


if __name__ == "__main__":
    unittest.main()
