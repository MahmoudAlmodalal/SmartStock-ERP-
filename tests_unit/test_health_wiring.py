import unittest

from smartstock.health_wiring import HealthBinding

CFG = {"smartstock_health": {"enabled": True}}


def ok_provider():
    return {"ok": True, "installed": True, "runs": 3,
            "secret_token": "leak", "root_path": "/srv/x",
            "note": "free text with spaces"}


class HealthWiringTests(unittest.TestCase):
    def test_ok_aggregate_sanitised(self):
        b = HealthBinding(CFG, {"scheduler": ok_provider})
        r = b.handle("GET", "ops@example.com")
        self.assertTrue(r["ok"]); self.assertEqual(r["status"], 200)
        comp = r["components"]["scheduler"]
        self.assertEqual(comp["runs"], 3)
        self.assertNotIn("secret_token", comp)
        self.assertNotIn("root_path", comp)
        self.assertNotIn("note", comp)
        self.assertEqual(r["headers"]["Cache-Control"], "no-store")

    def test_fail_closed_without_config(self):
        for cfg in (None, {}, {"smartstock_health": {"enabled": 1}}):
            r = HealthBinding(cfg, {"s": ok_provider}).handle("GET", "ops")
            self.assertEqual(r["status"], 503)
            self.assertEqual(r["error"], "health_not_configured")

    def test_guest_and_method_refused(self):
        b = HealthBinding(CFG, {"s": ok_provider})
        self.assertEqual(b.handle("GET", "Guest")["status"], 401)
        self.assertEqual(b.handle("GET", None)["status"], 401)
        self.assertEqual(b.handle("POST", "ops")["status"], 405)

    def test_failed_provider_degrades_generically(self):
        def boom():
            raise RuntimeError("db password hunter2")
        r = HealthBinding(CFG, {"s": boom}).handle("GET", "ops")
        self.assertFalse(r["ok"]); self.assertEqual(r["status"], 503)
        self.assertNotIn("hunter2", str(r))
        self.assertEqual(r["degraded_probes"], 1)

    def test_not_installed_component_degrades(self):
        r = HealthBinding(CFG, {"entrypoint": lambda: {
            "ok": True, "installed": False}}).handle("GET", "ops")
        self.assertFalse(r["ok"])

    def test_head_has_no_body(self):
        r = HealthBinding(CFG, {"s": ok_provider}).handle("HEAD", "ops")
        self.assertTrue(r["ok"]); self.assertNotIn("components", r)

    def test_object_provider_and_register_once(self):
        class Sched:
            def health_status(self):
                return {"ok": True, "registered": True, "runs": 1}
        class Router:
            def __init__(self): self.routes = []
            def add_route(self, path, handler, methods=None, endpoint=None):
                self.routes.append((path, tuple(methods), endpoint))
        b = HealthBinding(CFG, {"scheduler": Sched()})
        router = Router()
        self.assertTrue(b.register(router)["ok"])
        self.assertTrue(b.register(router)["already_registered"])
        self.assertEqual(b.register(Router())["status"], 409)
        self.assertEqual(router.routes[0][1], ("GET", "HEAD"))
        self.assertTrue(b.handle("GET", "ops")["ok"])


if __name__ == "__main__":
    unittest.main()
