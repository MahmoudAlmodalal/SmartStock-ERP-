"""Tests for smartstock.host_entrypoint_wiring (#35)."""

from smartstock.host_entrypoint_wiring import HostEntrypoint

HANDLERS = {name: (lambda match: {"ok": True}) for name in (
    "serve_asset", "dispatch_preview", "preview_catalogue",
    "preview_console", "preview_persistence_status")}
SCENARIOS = [{"id": "E2E-001", "steps": [
    {"endpoint": "catalog_preview", "payload": {}}]}]


def config(root, **entrypoint):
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
        "smartstock_host_startup": {"enabled": True},
        "smartstock_host_entrypoint": {"enabled": True, **entrypoint},
        "smartstock_evidence_store": {"enabled": True,
                                      "root": str(root)},
        "smartstock_evidence_bundle": {
            "enabled": True, "candidate_revision": "af925e5"},
        "smartstock_e2e_enabled": True,
        "smartstock_rehearsal": {
            "enabled": True, "environment": "rehearsal",
            "candidate_revision": "af925e5",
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
    entry = HostEntrypoint()
    result = entry.install(app, {}, HANDLERS)
    assert result["error"] == "entrypoint_not_configured"
    off = config(tmp_path)
    off["smartstock_host_entrypoint"] = {"enabled": 1}
    assert entry.install(app, off, HANDLERS)["ok"] is False
    assert entry.install(None, config(tmp_path),
                         HANDLERS)["error"] == \
        "entrypoint_app_unavailable"
    assert app.router.added == []
    assert entry.status()["installed"] is False


def test_provider_failure_leaks_nothing(tmp_path):
    def boom():
        raise RuntimeError("secret path /private/root")

    result = HostEntrypoint().install(FakeApp(), boom, HANDLERS)
    assert result["error"] == "entrypoint_config_unavailable"
    assert "secret" not in str(result)


def test_install_exactly_once_same_app_only(tmp_path):
    app = FakeApp()
    entry = HostEntrypoint()
    result = entry.install(app, lambda: config(tmp_path), HANDLERS)
    assert result["ok"] is True
    assert result["booted"] is True
    assert result["route_count"] > 0
    assert result["evidence_store_configured"] is True
    assert str(tmp_path) not in str(result)
    added = list(app.router.added)
    again = entry.install(app, config(tmp_path), HANDLERS)
    assert again["already_installed"] is True
    assert app.router.added == added
    other = entry.install(FakeApp(), config(tmp_path), HANDLERS)
    assert other["error"] == "entrypoint_already_installed"
    assert other["status"] == 409
    status = entry.status()
    assert status["installed"] is True
    assert status["attempts"] == 1
    assert str(tmp_path) not in str(status)


def test_failed_install_not_latched(tmp_path):
    app = FakeApp()
    entry = HostEntrypoint()
    broken = config(tmp_path / "missing")
    result = entry.install(app, broken, HANDLERS)
    assert result["error"] == "evidence_store_unavailable"
    assert app.router.added == []
    fixed = entry.install(app, config(tmp_path), HANDLERS)
    assert fixed["ok"] is True
    assert entry.status()["attempts"] == 2
    assert entry.status()["last_error"] is None


def test_scheduled_rehearsal_delegate(tmp_path):
    entry = HostEntrypoint()
    early = entry.run_scheduled_rehearsal(
        SCENARIOS, lambda e, p, k: {"ok": True})
    assert early["error"] == "entrypoint_not_installed"
    assert entry.install(FakeApp(), config(tmp_path),
                         HANDLERS)["ok"] is True
    result = entry.run_scheduled_rehearsal(
        SCENARIOS, lambda e, p, k: {"ok": True})
    assert result["ok"] is True
    assert result["stored"] is True
    assert result["record_count"] == 1
    assert result["human_acceptance_required"] is True
    assert str(tmp_path) not in str(result)


def test_wrap_app_factory_builds_once(tmp_path):
    builds = []

    def factory():
        builds.append(1)
        return FakeApp()

    entry = HostEntrypoint()
    wrapped = entry.wrap_app_factory(
        factory, config(tmp_path), HANDLERS)
    app = wrapped()
    assert app is not None
    assert wrapped() is app
    assert builds == [1]
    assert wrapped.status()["built"] is True
    assert entry.status()["installed"] is True


def test_wrap_app_factory_failure_generic(tmp_path):
    def boom():
        raise RuntimeError("secret factory detail")

    entry = HostEntrypoint()
    wrapped = entry.wrap_app_factory(
        boom, config(tmp_path), HANDLERS)
    assert wrapped() is None
    assert wrapped.status()["last_error"] == \
        "entrypoint_factory_failed"
    assert "secret" not in str(wrapped.status())
    assert entry.status()["installed"] is False
    not_callable = entry.wrap_app_factory(
        None, config(tmp_path), HANDLERS)
    assert not_callable() is None
    assert not_callable.status()["last_error"] == \
        "entrypoint_factory_unavailable"
