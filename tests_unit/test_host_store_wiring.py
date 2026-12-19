import unittest

from smartstock.host_store_wiring import (
    CachePreviewStore,
    DbPreviewStore,
    StoreCorruptError,
    build_store,
    decode_record,
    encode_record,
    parse_store_config,
    store_health,
)
from smartstock.persistence_wiring import dispatch_persisted, record_key

NOW = 1_700_000_000.0
KEY = record_key("pos.checkout_preview", "ops@example.com", "k1")
REC = {"endpoint": "pos.checkout_preview", "created_at": NOW,
       "expires_at": NOW + 3600, "payload_fingerprint": "f" * 64,
       "envelope": {"ok": True, "result": {"total_cents": 880}}}


class FakeCache:
    def __init__(self):
        self.data = {}
        self.ttls = {}

    def get_value(self, key):
        return self.data.get(key)

    def set_value(self, key, value, expires_in_sec=None):
        self.data[key] = value
        self.ttls[key] = expires_in_sec

    def delete_value(self, key):
        self.data.pop(key, None)

    def get_keys(self, pattern):
        prefix = pattern.rstrip("*")
        return [k for k in self.data if k.startswith(prefix)]


class FakeDb:
    def __init__(self):
        self.rows = {}

    def fetch(self, key):
        return self.rows.get(key)

    def upsert(self, key, record_json, expires_at):
        self.rows[key] = {"record_key": key, "record_json": record_json,
                          "expires_at": expires_at}

    def delete(self, key):
        self.rows.pop(key, None)

    def scan(self):
        return list(self.rows.values())


def db_store(db):
    return DbPreviewStore(fetch=db.fetch, upsert=db.upsert,
                          delete=db.delete, scan=db.scan)


class ConfigTests(unittest.TestCase):
    def test_malformed_config_builds_nothing(self):
        for raw in (None, {}, {"backend": "redis"}, {"backend": "cache",
                    "namespace": "bad ns!"}, {"backend": "cache",
                    "namespace": ""}, "cache"):
            self.assertIsNone(parse_store_config(raw)["backend"], raw)
            self.assertIsNone(build_store(raw, cache=FakeCache()), raw)

    def test_valid_backends(self):
        self.assertIsInstance(build_store({"backend": "memory"}), object)
        self.assertIsInstance(
            build_store({"backend": "cache"}, cache=FakeCache()),
            CachePreviewStore)
        db = FakeDb()
        self.assertIsInstance(build_store(
            {"backend": "db"},
            db={"fetch": db.fetch, "upsert": db.upsert,
                "delete": db.delete, "scan": db.scan}), DbPreviewStore)

    def test_missing_backend_objects_fail_closed(self):
        self.assertIsNone(build_store({"backend": "cache"}))
        self.assertIsNone(build_store({"backend": "db"}))
        self.assertIsNone(build_store({"backend": "db"}, db={"fetch": len}))


class CodecTests(unittest.TestCase):
    def test_roundtrip_and_absence(self):
        self.assertEqual(decode_record(encode_record(REC)), REC)
        self.assertIsNone(decode_record(None))

    def test_corruption_raises_not_absent(self):
        for raw in ("{nope", "[1,2]", "", 42, b"\xff\xfe"):
            with self.assertRaises(StoreCorruptError, msg=repr(raw)):
                decode_record(raw)

    def test_oversized_refused_both_ways(self):
        big = {"blob": "x" * 70_000}
        with self.assertRaises(ValueError):
            encode_record(big)
        with self.assertRaises(StoreCorruptError):
            decode_record('{"blob":"' + "x" * 70_000 + '"}')


class CacheStoreTests(unittest.TestCase):
    def test_put_get_delete_items_namespaced(self):
        cache = FakeCache()
        cache.data["other:app:key"] = "{}"
        store = CachePreviewStore(cache)
        store.put(KEY, REC)
        self.assertEqual(store.get(KEY), REC)
        self.assertEqual([k for k, _ in store.items()], [KEY])
        self.assertTrue(all(k.startswith("smartstock:preview:")
                            for k in cache.data if k != "other:app:key"))
        store.delete(KEY)
        self.assertIsNone(store.get(KEY))

    def test_ttl_derived_from_record(self):
        cache = FakeCache()
        CachePreviewStore(cache).put(KEY, REC)
        self.assertEqual(list(cache.ttls.values()), [3601])

    def test_bad_key_and_corrupt_value(self):
        cache = FakeCache()
        store = CachePreviewStore(cache)
        with self.assertRaises(ValueError):
            store.get("../../etc")
        cache.data["smartstock:preview:" + KEY] = "{broken"
        with self.assertRaises(StoreCorruptError):
            store.get(KEY)

    def test_no_enumeration_refuses(self):
        class NoKeys(FakeCache):
            get_keys = None
        with self.assertRaises(StoreCorruptError):
            CachePreviewStore(NoKeys()).items()


class DbStoreTests(unittest.TestCase):
    def test_put_get_delete_items(self):
        db = FakeDb()
        store = db_store(db)
        store.put(KEY, REC)
        self.assertEqual(store.get(KEY), REC)
        self.assertEqual(db.rows[KEY]["expires_at"], NOW + 3600)
        self.assertEqual([k for k, _ in store.items()], [KEY])
        store.delete(KEY)
        self.assertIsNone(store.get(KEY))

    def test_foreign_rows_never_surfaced(self):
        db = FakeDb()
        db.rows["junk"] = {"record_key": "junk", "record_json": "{}"}
        db_store(db).put(KEY, REC)
        self.assertEqual([k for k, _ in db_store(db).items()], [KEY])


class IntegrationTests(unittest.TestCase):
    def test_cache_store_replays_without_rerunning(self):
        store = build_store({"backend": "cache"}, cache=FakeCache())
        calls = []

        def handler(body):
            calls.append(body)
            return {"total_cents": 880}

        kw = dict(config={"enabled": True, "ttl_seconds": 3600},
                  store=store, now=NOW, actor="ops@example.com",
                  capabilities=["manage_orders"],
                  payload={"amount_cents": 880}, idempotency_key="k1",
                  handlers={"pos.checkout_preview": handler})
        first = dispatch_persisted("pos.checkout_preview", **kw)
        second = dispatch_persisted("pos.checkout_preview", **kw)
        self.assertTrue(first["ok"] and second["ok"])
        self.assertEqual(len(calls), 1)

    def test_corrupt_cache_refuses_instead_of_rerunning(self):
        cache = FakeCache()
        cache.data["smartstock:preview:" + KEY] = "{broken"
        store = CachePreviewStore(cache)
        calls = []
        out = dispatch_persisted(
            "pos.checkout_preview",
            config={"enabled": True, "ttl_seconds": 3600}, store=store,
            now=NOW, actor="ops@example.com", capabilities=["manage_orders"],
            payload={"amount_cents": 880}, idempotency_key="k1",
            handlers={"pos.checkout_preview":
                      lambda body: calls.append(body) or {"x": 1}})
        self.assertFalse(out["ok"])
        self.assertEqual(calls, [])

    def test_health_counts_only(self):
        store = build_store({"backend": "memory"})
        store.put(KEY, REC)
        health = store_health(store, now=NOW)
        self.assertEqual((health["ok"], health["live"]), (True, 1))
        self.assertNotIn("ops@example.com", str(health))
        self.assertFalse(store_health(None, now=NOW)["ok"])


if __name__ == "__main__":
    unittest.main()
