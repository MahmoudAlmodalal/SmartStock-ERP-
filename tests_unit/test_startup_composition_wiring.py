"""Tests for smartstock.startup_composition_wiring (#35)."""

from smartstock.startup_composition_wiring import HostStartup

HANDLERS = {name: (lambda match: {"ok": True}) for name in (
    "serve_asset", "dispatch_preview", "preview_catalogue",
    "preview_console", "preview_persistence_status")}
SCENARIOS = [{"id": "E2E-001", "steps": [
    {"endpoint": "catalog_preview", "payload": {}}]}]


def config(root, **startup):
    return {
        "smartstock_preview_asset": {
            "enabled": True,
            "dispatch_path":
                "/api/method/smartstock.api.preview.dispatch_preview",
            "timeout_seconds": 15,
        },
        "smartstock_preview_routes": {"enabled": True},
        "smartstock_preview_boot": {"enabled": True,
                                    "environment": "development"},
        "smartstock_preview_callsite": {"enabled": True},
        "smartstock_host_startup": {"enabled": True, **startup},
        "smartstock_evidence_store": {"enabled": True,
                                      "root": str(root)},
        "smartstock_evidence_bundle": {
            "enabled": True, "candidate_revision": "4a28478"},
        "smartstock_e2e_enabled": True,
        "smartstock_rehearsal": {
            "enabled": True, "environment": "rehearsal",
            "candidate_revision": "4a28478",
            "actor": "ops@example.com"},
    }


class FakeRouter:
    def __init__(self):
        self.routes = []
        self.added = []

    def add_route(self, route):
        self.added.append(route["name"])
        self.routes.append({"method": route["methods"][0],
                            "path": route["path"]})
        return True

    def remove_route(self, route):
        self.routes = [r for r in self.routes
                       if r["path"] != route["path"]]
        return True


class FakeApp:
    def __init__(self):
        self.router = FakeRouter()


def test_unconfigured_fail_closed(tmp_path):
    app = FakeApp()
    result = HostStartup({}, HANDLERS).startup(app)
    assert result["error"] == "startup_not_configured"
    off = config(tmp_path)
    off["smartstock_host_startup"] = {"enabled": 1}
    assert HostStartup(off, HANDLERS).startup(app)["ok"] is False
    bad = config(tmp_path, require_evidence_store="yes")
    assert HostStartup(bad, HANDLERS).startup(app)["ok"] is False
    assert app.router.added == []


def test_provider_failure_leaks_nothing(tmp_path):
    def boom():
        raise RuntimeError("secret path /private/root")

    result = HostStartup(boom, HANDLERS).startup(FakeApp())
    assert result["error"] == "startup_config_unavailable"
    assert "secret" not in str(result)


def test_missing_store_refuses_before_boot(tmp_path):
    cfg = config(tmp_path / "missing")
    app = FakeApp()
    result = HostStartup(cfg, HANDLERS).startup(app)
    assert result["error"] == "evidence_store_unavailable"
    assert app.router.added == []


def test_startup_exactly_once_counts_only(tmp_path):
    app = FakeApp()
    startup = HostStartup(lambda: config(tmp_path), HANDLERS)
    result = startup.startup(app)
    assert result["ok"] is True
    assert result["booted"] is True
    assert result["route_count"] > 0
    assert result["evidence_store_configured"] is True
    assert result["rehearsal_configured"] is True
    assert str(tmp_path) not in str(result)
    added = list(app.router.added)
    again = startup.startup(app)
    assert again["already_started"] is True
    assert app.router.added == added
    status = startup.status()
    assert status["started"] is True
    assert status["attempts"] == 1
    assert str(tmp_path) not in str(status)


def test_rehearsal_persist_end_to_end(tmp_path):
    startup = HostStartup(config(tmp_path), HANDLERS)
    early = startup.run_rehearsal_and_persist(
        SCENARIOS, lambda e, p, k: {"ok": True})
    assert early["error"] == "startup_not_completed"
    assert startup.startup(FakeApp())["ok"] is True
    result = startup.run_rehearsal_and_persist(
        SCENARIOS, lambda e, p, k: {"ok": True})
    assert result["ok"] is True
    assert result["stored"] is True
    assert result["already_present"] is False
    assert result["record_count"] == 1
    assert result["human_acceptance_required"] is True
    assert str(tmp_path) not in str(result)
    again = startup.run_rehearsal_and_persist(
        SCENARIOS, lambda e, p, k: {"ok": True})
    assert again["already_present"] is True
    assert again["fingerprint"] == result["fingerprint"]


def test_store_optional_but_persist_refuses(tmp_path):
    cfg = config(tmp_path / "missing", require_evidence_store=False)
    startup = HostStartup(cfg, HANDLERS)
    result = startup.startup(FakeApp())
    assert result["ok"] is True
    assert result["evidence_store_configured"] is False
    refused = startup.run_rehearsal_and_persist(
        SCENARIOS, lambda e, p, k: {"ok": True})
    assert refused["error"] == "evidence_store_unavailable"
