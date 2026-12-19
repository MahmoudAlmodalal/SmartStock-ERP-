import unittest

from smartstock.asset_serving_wiring import asset_url
from smartstock.host_router_wiring import (
    dispatch_host_request,
    existing_routes_from_router,
    host_router_status,
    install_host_routes,
    uninstall_host_routes,
)

CONFIG = {
    "smartstock_preview_routes": {"enabled": True},
    "smartstock_preview_asset": {
        "enabled": True,
        "dispatch_path": "/api/method/smartstock.api.preview.dispatch_preview",
        "timeout_seconds": 15,
    },
}
HANDLER_NAMES = ["serve_asset", "dispatch_preview", "preview_catalogue",
                 "preview_console", "preview_persistence_status"]


def handlers(**overrides):
    base = {name: (lambda match, n=name: {"ok": True, "by": n})
            for name in HANDLER_NAMES}
    base.update(overrides)
    return base


class SimpleRouter:
    def __init__(self, existing=(), fail_on=None):
        self.routes = list(existing)
        self.added = []
        self.removed = []
        self.fail_on = fail_on

    def add_route(self, route):
        if route["name"] == self.fail_on:
            raise RuntimeError("boom secret")
        self.added.append(route)
        return True

    def remove_route(self, route):
        self.removed.append(route["name"])
        return True


class WerkzeugRouter:
    def __init__(self, existing=()):
        self.rules = list(existing)
        self.removed = []

    def add_url_rule(self, rule, endpoint=None, view_func=None, methods=None):
        self.rules.append({"rule": rule, "endpoint": endpoint,
                           "view_func": view_func, "methods": methods})
        return None

    def remove_url_rule(self, endpoint):
        self.removed.append(endpoint)
        return None


class Rule:
    def __init__(self, rule, methods):
        self.rule, self.methods = rule, methods


class HostRouterWiringTests(unittest.TestCase):
    def test_install_simple_router(self):
        router = SimpleRouter()
        result = install_host_routes(CONFIG, router, handlers())
        self.assertTrue(result["ok"])
        self.assertEqual(result["route_count"], 5)
        self.assertEqual(len(router.added), 5)
        self.assertTrue(all(callable(r["handler_fn"])
                            for r in router.added))
        self.assertIn("smartstock.preview_dispatch", result["endpoints"])

    def test_unconfigured_refused(self):
        router = SimpleRouter()
        result = install_host_routes({}, router, handlers())
        self.assertFalse(result["ok"])
        self.assertEqual(router.added, [])

    def test_missing_handler_refuses_all(self):
        router = SimpleRouter()
        bad = handlers()
        del bad["preview_console"]
        result = install_host_routes(CONFIG, router, bad)
        self.assertEqual(result["error"], "handler_not_configured")
        self.assertEqual(router.added, [])

    def test_non_callable_handler_refused(self):
        result = install_host_routes(
            CONFIG, SimpleRouter(), handlers(serve_asset="x"))
        self.assertFalse(result["ok"])

    def test_unsupported_router_refused(self):
        result = install_host_routes(CONFIG, object(), handlers())
        self.assertEqual(result["error"], "router_unsupported")

    def test_conflicting_existing_refused(self):
        router = SimpleRouter(existing=[{
            "method": "POST",
            "path": "/api/method/smartstock.api.preview.dispatch_preview",
        }])
        result = install_host_routes(CONFIG, router, handlers())
        self.assertEqual(result["error"], "route_conflict")
        self.assertEqual(router.added, [])

    def test_undiscoverable_existing_refused(self):
        class NoRoutes:
            def add_route(self, route):
                return True
        result = install_host_routes(CONFIG, NoRoutes(), handlers())
        self.assertEqual(result["error"], "existing_routes_unavailable")

    def test_explicit_existing_overrides_discovery(self):
        class NoRoutes:
            def __init__(self):
                self.added = []

            def add_route(self, route):
                self.added.append(route)
                return True
        router = NoRoutes()
        result = install_host_routes(CONFIG, router, handlers(), existing=[])
        self.assertTrue(result["ok"])

    def test_partial_failure_rolls_back(self):
        router = SimpleRouter(fail_on="preview_console")
        result = install_host_routes(CONFIG, router, handlers())
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "registration_failed")
        self.assertEqual(result["rolled_back"], 3)
        self.assertNotIn("secret", str(result))

    def test_werkzeug_router_rules_and_view(self):
        router = WerkzeugRouter()
        result = install_host_routes(CONFIG, router, handlers(), existing=[])
        self.assertTrue(result["ok"])
        asset = [r for r in router.rules
                 if r["endpoint"] == "smartstock.preview_asset"][0]
        self.assertIn("<string:hash16>", asset["rule"])
        self.assertEqual(asset["methods"], ["GET", "HEAD"])
        out = asset["view_func"](hash16="abc")
        self.assertEqual(out["by"], "serve_asset")

    def test_existing_from_url_map(self):
        class Map:
            def iter_rules(self):
                return [Rule("/other", {"GET", "HEAD"})]

        class R:
            url_map = Map()
        rows = existing_routes_from_router(R())
        self.assertEqual({r["method"] for r in rows}, {"GET", "HEAD"})
        self.assertTrue(all(r["path"] == "/other" for r in rows))

    def test_existing_invalid_rows_none(self):
        router = SimpleRouter(existing=[{"method": "GET", "path": "rel"}])
        self.assertIsNone(existing_routes_from_router(router))

    def test_uninstall_named_only(self):
        router = SimpleRouter()
        result = uninstall_host_routes(
            CONFIG, router, ["preview_console", "preview_asset"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["removed"], 2)
        self.assertEqual(router.removed,
                         ["preview_console", "preview_asset"])

    def test_uninstall_unknown_or_duplicate_refused(self):
        router = SimpleRouter()
        for names in (["nope"], ["preview_asset", "preview_asset"], []):
            result = uninstall_host_routes(CONFIG, router, names)
            self.assertFalse(result["ok"])
        self.assertEqual(router.removed, [])

    def test_dispatch_calls_fixed_handler(self):
        result = dispatch_host_request(
            CONFIG, "GET",
            "/api/method/smartstock.api.preview.preview_catalogue",
            user="alice", handlers=handlers())
        self.assertTrue(result["ok"])
        self.assertEqual(result["by"], "preview_catalogue")
        self.assertEqual(result["route"], "preview_catalogue")

    def test_dispatch_guest_and_wrong_method_refused(self):
        path = "/api/method/smartstock.api.preview.dispatch_preview"
        guest = dispatch_host_request(CONFIG, "POST", path, user="Guest",
                                      handlers=handlers())
        self.assertEqual(guest["status"], 401)
        wrong = dispatch_host_request(CONFIG, "GET", path, user="alice",
                                      handlers=handlers())
        self.assertEqual(wrong["status"], 405)

    def test_dispatch_asset_current_hash_only(self):
        url = asset_url(CONFIG)["url"]
        ok = dispatch_host_request(CONFIG, "GET", url, user="alice",
                                   handlers=handlers())
        self.assertTrue(ok["ok"])
        stale = dispatch_host_request(
            CONFIG, "GET",
            "/assets/smartstock-preview/0000000000000000/"
            "smartstock-preview-transport.js",
            user="alice", handlers=handlers())
        self.assertEqual(stale["status"], 404)

    def test_dispatch_handler_failure_generic(self):
        def boom(match):
            raise RuntimeError("db password hunter2")
        result = dispatch_host_request(
            CONFIG, "GET",
            "/api/method/smartstock.api.preview.preview_console",
            user="alice", handlers=handlers(preview_console=boom))
        self.assertEqual(result["error"], "handler_failed")
        self.assertNotIn("hunter2", str(result))

    def test_dispatch_non_dict_and_missing_handler(self):
        path = "/api/method/smartstock.api.preview.preview_console"
        bad = dispatch_host_request(
            CONFIG, "GET", path, user="alice",
            handlers=handlers(preview_console=lambda m: "x"))
        self.assertEqual(bad["error"], "handler_failed")
        missing = dispatch_host_request(CONFIG, "GET", path, user="alice",
                                        handlers={})
        self.assertEqual(missing["error"], "handler_not_configured")

    def test_status_counts_only(self):
        router = SimpleRouter(existing=[{"method": "GET", "path": "/x"}])
        status = host_router_status(CONFIG, router)
        self.assertTrue(status["enabled"])
        self.assertEqual(status["route_count"], 5)
        self.assertEqual(status["existing_route_count"], 1)
        self.assertNotIn("/x", str(status))


if __name__ == "__main__":
    unittest.main()
