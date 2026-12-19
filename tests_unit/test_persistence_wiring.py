import unittest

from smartstock.persistence_wiring import (
    InMemoryPreviewStore,
    dispatch_persisted,
    parse_config,
    payload_fingerprint,
    prune_expired,
    record_key,
    store_status,
)

CFG = {"enabled": True, "ttl_seconds": 3600, "max_records": 10}
NOW = 1_700_000_000.0


def run(store, payload=None, key="k1", actor="ops@example.com", cfg=CFG, now=NOW, calls=None):
    def handler(body):
        if calls is not None:
            calls.append(body)
        return {"total_cents": 880}

    return dispatch_persisted(
        "pos.checkout_preview",
        config=cfg,
        store=store,
        now=now,
        actor=actor,
        capabilities=["manage_orders"],
        payload=payload if payload is not None else {"amount_cents": 880},
        idempotency_key=key,
        handlers={"pos.checkout_preview": handler},
    )


class ConfigTests(unittest.TestCase):
    def test_disabled_by_default_and_on_malformed(self):
        for raw in (None, {}, {"enabled": False}, {"enabled": True},
                    {"enabled": True, "ttl_seconds": 10},
                    {"enabled": True, "ttl_seconds": 999999},
                    {"enabled": True, "ttl_seconds": True},
                    {"enabled": True, "ttl_seconds": 3600, "max_records": 0}):
            self.assertFalse(parse_config(raw)["enabled"], raw)

    def test_valid_config(self):
        cfg = parse_config({"enabled": True, "ttl_seconds": 3600})
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["max_records"], 1000)


class FingerprintTests(unittest.TestCase):
    def test_key_order_irrelevant_and_secrets_redacted(self):
        a = payload_fingerprint({"b": 1, "a": 2, "api_key": "one"})
        b = payload_fingerprint({"a": 2, "b": 1, "api_key": "two"})
        self.assertEqual(a, b)
        self.assertNotEqual(a, payload_fingerprint({"a": 2, "b": 3}))

    def test_record_key_scoped_by_actor_and_endpoint(self):
        self.assertNotEqual(
            record_key("pos.checkout_preview", "a", "k"),
            record_key("pos.checkout_preview", "b", "k"),
        )
        self.assertNotEqual(
            record_key("pos.checkout_preview", "a", "k"),
            record_key("sales.intake_preview", "a", "k"),
        )


class DispatchPersistedTests(unittest.TestCase):
    def test_first_run_stores_second_replays_without_handler(self):
        store, calls = InMemoryPreviewStore(), []
        first = run(store, calls=calls)
        self.assertTrue(first["ok"])
        self.assertEqual(first["persistence"], "stored")
        second = run(store, calls=calls)
        self.assertEqual(second["persistence"], "replayed")
        self.assertTrue(second["replayed"])
        self.assertEqual(second["result"], {"total_cents": 880})
        self.assertEqual(len(calls), 1)

    def test_same_key_different_payload_conflicts(self):
        store, calls = InMemoryPreviewStore(), []
        run(store, calls=calls)
        conflict = run(store, payload={"amount_cents": 870}, calls=calls)
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["error"]["code"], "idempotency_conflict")
        self.assertEqual(len(calls), 1)

    def test_expired_record_reruns(self):
        store, calls = InMemoryPreviewStore(), []
        run(store, calls=calls)
        later = run(store, now=NOW + 3601, calls=calls)
        self.assertEqual(later["persistence"], "stored")
        self.assertEqual(len(calls), 2)

    def test_disabled_config_never_stores(self):
        store, calls = InMemoryPreviewStore(), []
        out = run(store, cfg=None, calls=calls)
        self.assertEqual(out["persistence"], "disabled")
        self.assertEqual(store_status(store, now=NOW)["records"], 0)

    def test_refusals_not_stored(self):
        store = InMemoryPreviewStore()
        out = dispatch_persisted(
            "pos.checkout_preview", config=CFG, store=store, now=NOW,
            actor="ops@example.com", capabilities=[],
            payload={}, idempotency_key="k1", handlers={},
        )
        self.assertFalse(out["ok"])
        self.assertEqual(out["persistence"], "not_stored")
        self.assertEqual(store_status(store, now=NOW)["records"], 0)

    def test_enabled_but_store_missing_refuses_without_handler(self):
        calls = []
        out = run(None, calls=calls)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["code"], "persistence_unavailable")
        self.assertEqual(calls, [])

    def test_store_lookup_failure_refuses_without_handler(self):
        class Broken(InMemoryPreviewStore):
            def get(self, key):
                raise RuntimeError("db down")

        calls = []
        out = run(Broken(), calls=calls)
        self.assertFalse(out["ok"])
        self.assertEqual(out["persistence"], "store_failed")
        self.assertEqual(calls, [])

    def test_store_put_failure_disclosed_but_preview_returned(self):
        class BrokenPut(InMemoryPreviewStore):
            def put(self, key, record):
                raise RuntimeError("db down")

        out = run(BrokenPut())
        self.assertTrue(out["ok"])
        self.assertEqual(out["persistence"], "store_failed")

    def test_capacity_evicts_oldest(self):
        store = InMemoryPreviewStore()
        cfg = {"enabled": True, "ttl_seconds": 3600, "max_records": 2}
        run(store, key="k1", cfg=cfg, now=NOW)
        run(store, key="k2", cfg=cfg, now=NOW + 1)
        run(store, key="k3", cfg=cfg, now=NOW + 2)
        self.assertEqual(store_status(store, now=NOW + 3)["records"], 2)
        replay = run(store, key="k1", cfg=cfg, now=NOW + 3)
        self.assertEqual(replay["persistence"], "stored")  # evicted, re-ran

    def test_non_idempotent_endpoint_not_required(self):
        out = dispatch_persisted(
            "reporting.report_preview", config=CFG,
            store=InMemoryPreviewStore(), now=NOW, actor="ops@example.com",
            capabilities=["manage_orders"], payload={},
            handlers={"reporting.report_preview": lambda body: {"rows": 1}},
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["persistence"], "not_required")

    def test_unknown_endpoint_plain_refusal(self):
        out = dispatch_persisted("nope", config=CFG, store=InMemoryPreviewStore(), now=NOW)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["code"], "unknown_endpoint")


class PruneStatusTests(unittest.TestCase):
    def test_prune_and_status_counts_only(self):
        store = InMemoryPreviewStore()
        run(store, key="k1")
        run(store, key="k2", now=NOW + 10)
        status = store_status(store, now=NOW + 3605)
        self.assertEqual((status["records"], status["live"], status["expired"]), (2, 1, 1))
        self.assertNotIn("ops@example.com", str(status))
        pruned = prune_expired(store, now=NOW + 3605)
        self.assertEqual(pruned["removed"], 1)

    def test_invalid_requests(self):
        self.assertFalse(prune_expired(None, now=NOW)["ok"])
        self.assertFalse(store_status(InMemoryPreviewStore(), now=float("nan"))["ok"])


if __name__ == "__main__":
    unittest.main()
