"""Tests for smartstock.rehearsal_wiring (#35)."""

from smartstock.boot_callsite_wiring import BootCallSite
from smartstock.rehearsal_wiring import rehearsal_status, run_rehearsal

CONFIG = {
    "smartstock_e2e_enabled": True,
    "smartstock_rehearsal": {
        "enabled": True, "environment": "rehearsal",
        "candidate_revision": "acf0b27", "actor": "ops@example.com",
    },
}
SCENARIOS = [
    {"id": "E2E-002", "steps": [{"endpoint": "sales_preview",
                                 "payload": {"api_token": "x"}}]},
    {"id": "E2E-001", "steps": [{"endpoint": "catalog_preview",
                                 "payload": {}}]},
]


class FakeCallSite:
    def __init__(self, booted=True, route_count=5):
        self.booted = booted
        self.route_count = route_count

    def status(self):
        return {"booted": self.booted, "route_count": self.route_count}


def ok_dispatch(endpoint, payload, key):
    return {"ok": True}


def test_unconfigured_fail_closed():
    for bad in ({}, {**CONFIG, "smartstock_e2e_enabled": 1},
                {**CONFIG, "smartstock_rehearsal": {"enabled": 1}}):
        result = run_rehearsal(bad, FakeCallSite(), SCENARIOS, ok_dispatch)
        assert result["error"] == "rehearsal_not_configured"
    prod = {"smartstock_e2e_enabled": True,
            "smartstock_rehearsal": {**CONFIG["smartstock_rehearsal"],
                                     "environment": "production"}}
    assert run_rehearsal(prod, FakeCallSite(), SCENARIOS,
                         ok_dispatch)["ok"] is False
    guest = {"smartstock_e2e_enabled": True,
             "smartstock_rehearsal": {**CONFIG["smartstock_rehearsal"],
                                      "actor": "Guest"}}
    assert run_rehearsal(guest, FakeCallSite(), SCENARIOS,
                         ok_dispatch)["ok"] is False


def test_unbooted_stack_refuses():
    for site in (FakeCallSite(False), FakeCallSite(True, 0), object()):
        result = run_rehearsal(CONFIG, site, SCENARIOS, ok_dispatch)
        assert result["error"] == "preview_not_booted"
    assert run_rehearsal(CONFIG, FakeCallSite(), SCENARIOS,
                         None)["error"] == "rehearsal_dispatch_unavailable"


def test_invalid_scenarios_refused():
    for bad in ([], [{"id": "X", "steps": []}],
                SCENARIOS + [SCENARIOS[0]]):
        assert run_rehearsal(CONFIG, FakeCallSite(), bad,
                             ok_dispatch)["error"] == \
            "rehearsal_scenarios_invalid"


def test_happy_path_bundle():
    keys = []
    result = run_rehearsal(
        CONFIG, FakeCallSite(), SCENARIOS,
        lambda e, p, k: keys.append(k) or {"ok": True})
    assert result["ok"] is True and result["all_passed"] is True
    assert result["human_acceptance_required"] is True
    bundle = result["bundle"]
    assert bundle["candidate_revision"] == "acf0b27"
    assert [r["scenario_id"] for r in bundle["records"]] == \
        ["E2E-001", "E2E-002"]  # registry order, not input order
    assert keys == ["E2E-001:acf0b27:0", "E2E-002:acf0b27:0"]
    assert bundle["records"][1]["payloads"][0]["api_token"] == "[redacted]"
    assert len(bundle["fingerprint"]) == 64
    assert bundle["stopped_boot_lost"] is False


def test_failed_scenario_continues_but_not_all_passed():
    def dispatch(endpoint, payload, key):
        return {"ok": endpoint != "catalog_preview",
                "error": "no_stock"}
    result = run_rehearsal(CONFIG, FakeCallSite(), SCENARIOS, dispatch)
    assert result["ok"] is True and result["all_passed"] is False
    assert result["bundle"]["summary"]["failed"] == ["E2E-001"]
    assert len(result["bundle"]["records"]) == 2


def test_boot_lost_mid_run_stops_with_missing():
    site = FakeCallSite()

    def dispatch(endpoint, payload, key):
        site.booted = False
        return {"ok": True}
    result = run_rehearsal(CONFIG, site, SCENARIOS, dispatch)
    assert result["all_passed"] is False
    assert result["bundle"]["stopped_boot_lost"] is True
    assert result["bundle"]["summary"]["missing"] == ["E2E-002"]


def test_status_counts_only():
    status = rehearsal_status(CONFIG, FakeCallSite())
    assert status == {"ok": True, "preview_only": True,
                      "configured": True, "booted": True,
                      "human_acceptance_required": True}
    assert rehearsal_status({}, object())["configured"] is False


def test_against_real_booted_callsite():
    boot_config = {
        "smartstock_preview_asset": {
            "enabled": True,
            "dispatch_path":
                "/api/method/smartstock.api.preview.dispatch_preview",
            "timeout_seconds": 15},
        "smartstock_preview_routes": {"enabled": True},
        "smartstock_preview_boot": {"enabled": True,
                                    "environment": "development"},
        "smartstock_preview_callsite": {"enabled": True},
        **CONFIG,
    }
    handlers = {name: (lambda match: {"ok": True}) for name in (
        "serve_asset", "dispatch_preview", "preview_catalogue",
        "preview_console", "preview_persistence_status")}

    class Router:
        def __init__(self):
            self.routes = []

        def add_route(self, route):
            self.routes.append({"method": route["methods"][0],
                                "path": route["path"]})
            return True

        def remove_route(self, route):
            self.routes = [r for r in self.routes
                           if r["path"] != route["path"]]
            return True

    class App:
        def __init__(self):
            self.router = Router()

    site = BootCallSite(boot_config, handlers)
    # Not booted yet: rehearsal refuses.
    assert run_rehearsal(boot_config, site, SCENARIOS,
                         ok_dispatch)["error"] == "preview_not_booted"
    assert site.startup(App())["ok"] is True
    result = run_rehearsal(boot_config, site, SCENARIOS, ok_dispatch)
    assert result["all_passed"] is True
