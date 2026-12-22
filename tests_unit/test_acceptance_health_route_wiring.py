import unittest

from smartstock.acceptance_health_route_wiring import (
    AcceptanceHealthRoute,
    AcceptanceHealthRouteError,
)
from smartstock.acceptance_health_wiring import AcceptanceHealthError


def config(**overrides):
    base = {
        "smartstock_acceptance_health_route": {"enabled": True},
        "smartstock_acceptance_health": {"enabled": True},
        "smartstock_health": {"enabled": True},
    }
    base.update(overrides)
    return base


class FakeProbe:
    def __init__(self, ready=True):
        self.ready = ready
        self.calls = 0

    def probe(self):
        self.calls += 1
        return {
            "ready": self.ready,
            "recorded": True,
            "reasons": [] if self.ready else ["not_installed"],
            "state": "installed" if self.ready else "registered",
            "hooks_registered": 2,
            "probes": self.calls,
            "ready_probes": self.calls if self.ready else 0,
            "not_ready_probes": 0 if self.ready else self.calls,
            "candidate_revision": "secret-revision",
            "launch_authorised": False,
            "human_acceptance_required": True,
        }


class FakeRouter:
    def __init__(self, fail=False):
        self.routes = []
        self.fail = fail

    def add_route(self, route, handler, methods=None, endpoint=None):
        if self.fail:
            raise RuntimeError("boom")
        self.routes.append((route, handler, methods, endpoint))


class AcceptanceHealthRouteTest(unittest.TestCase):
    def make(self, ready=True, cfg=None):
        probe = FakeProbe(ready)
        route = AcceptanceHealthRoute(probe, lambda: cfg or config())
        return probe, route

    def test_ready_probe_serves_200_acceptance_component(self):
        _, route = self.make()
        result = route.handle("GET", actor="ops@example.com")
        self.assertEqual(result["status"], 200)
        self.assertTrue(result["ok"])
        component = result["components"]["acceptance"]
        self.assertTrue(component["ok"])
        self.assertTrue(component["installed"])
        self.assertTrue(component["registered"])
        self.assertFalse(result["launch_authorised"])
        self.assertNotIn("secret-revision", repr(result))

    def test_not_ready_probe_serves_503_degraded(self):
        _, route = self.make(ready=False)
        result = route.handle("GET", actor="ops@example.com")
        self.assertEqual(result["status"], 503)
        self.assertFalse(result["ok"])
        self.assertEqual(result["health"], "degraded")

    def test_each_opt_in_section_required_exactly(self):
        for section in (
            "smartstock_acceptance_health_route",
            "smartstock_acceptance_health",
            "smartstock_health",
        ):
            for bad in (None, {}, {"enabled": 1},
                        {"enabled": True, "extra": True}):
                cfg = config(**{section: bad})
                with self.assertRaises(AcceptanceHealthRouteError):
                    AcceptanceHealthRoute(FakeProbe(), lambda: cfg)

    def test_loader_failure_and_bad_probe_refused(self):
        def boom():
            raise RuntimeError("nope")

        with self.assertRaises(AcceptanceHealthRouteError):
            AcceptanceHealthRoute(FakeProbe(), boom)
        with self.assertRaises(AcceptanceHealthRouteError):
            AcceptanceHealthRoute(object(), lambda: config())

    def test_config_mutation_after_construction_does_not_widen(self):
        cfg = config()
        route = AcceptanceHealthRoute(FakeProbe(), lambda: cfg)
        cfg["smartstock_health"] = {"enabled": False}
        # Binding snapshot still serves; acceptance re-checks only
        # its own section, which is unchanged.
        result = route.handle("GET", actor="ops@example.com")
        self.assertEqual(result["status"], 200)

    def test_acceptance_section_turned_off_degrades(self):
        cfg = config()
        route = AcceptanceHealthRoute(FakeProbe(), lambda: cfg)
        cfg["smartstock_acceptance_health"] = {"enabled": False}
        result = route.handle("GET", actor="ops@example.com")
        self.assertEqual(result["status"], 503)
        self.assertFalse(result["ok"])

    def test_guest_and_method_refused(self):
        _, route = self.make()
        self.assertEqual(
            route.handle("GET", actor="Guest")["status"], 401)
        self.assertEqual(
            route.handle("POST", actor="ops@example.com")["status"],
            405)

    def test_head_has_no_body(self):
        _, route = self.make()
        result = route.handle("HEAD", actor="ops@example.com")
        self.assertEqual(result["status"], 200)
        self.assertNotIn("components", result)

    def test_register_exactly_once_and_replay(self):
        _, route = self.make()
        router = FakeRouter()
        first = route.register(router)
        self.assertTrue(first["ok"])
        self.assertFalse(first["already_registered"])
        self.assertEqual(len(router.routes), 1)
        self.assertEqual(router.routes[0][2], ["GET", "HEAD"])
        replay = route.register(router)
        self.assertTrue(replay["already_registered"])
        self.assertEqual(len(router.routes), 1)
        other = route.register(FakeRouter())
        self.assertFalse(other["ok"])
        self.assertEqual(other["status"], 409)

    def test_failed_registration_not_latched(self):
        _, route = self.make()
        bad = route.register(FakeRouter(fail=True))
        self.assertFalse(bad["ok"])
        good_router = FakeRouter()
        self.assertTrue(route.register(good_router)["ok"])

    def test_rehearsal_gate_agrees_with_route(self):
        _, route = self.make()
        gate = route.require_ready_for_rehearsal()
        self.assertTrue(gate["ready"])
        self.assertFalse(gate["launch_authorised"])
        _, not_ready = self.make(ready=False)
        with self.assertRaises(AcceptanceHealthError):
            not_ready.require_ready_for_rehearsal()

    def test_status_counts_only(self):
        _, route = self.make()
        route.handle("GET", actor="ops@example.com")
        route.register(FakeRouter())
        status = route.status()
        self.assertEqual(status["handles"], 1)
        self.assertEqual(status["registrations"], 1)
        self.assertEqual(status["healthy_checks"], 1)
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])
        self.assertNotIn("secret", repr(status))


if __name__ == "__main__":
    unittest.main()
