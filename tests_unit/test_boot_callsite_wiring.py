"""Tests for smartstock.boot_callsite_wiring (#35)."""

import pytest

from smartstock.boot_callsite_wiring import (
    BootCallSite,
    PreviewBootError,
    wrap_app_factory,
)

CONFIG = {
    "smartstock_preview_asset": {
        "enabled": True,
        "dispatch_path": "/api/method/smartstock.api.preview.dispatch_preview",
        "timeout_seconds": 15,
    },
    "smartstock_preview_routes": {"enabled": True},
    "smartstock_preview_boot": {"enabled": True,
                                "environment": "development"},
    "smartstock_preview_callsite": {"enabled": True},
}
HANDLERS = {name: (lambda match: {"ok": True}) for name in (
    "serve_asset", "dispatch_preview", "preview_catalogue",
    "preview_console", "preview_persistence_status")}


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


def test_unconfigured_callsite_fail_closed():
    app = FakeApp()
    result = BootCallSite({}, HANDLERS).startup(app)
    assert result["error"] == "callsite_not_configured"
    off = {**CONFIG, "smartstock_preview_callsite": {"enabled": 1}}
    assert BootCallSite(off, HANDLERS).startup(app)["ok"] is False
    assert app.router.added == []


def test_startup_boots_exactly_once():
    app = FakeApp()
    site = BootCallSite(CONFIG, HANDLERS)
    result = site.startup(app)
    assert result["ok"] is True
    assert result["route_count"] == 5
    again = site.startup(app)
    assert again["ok"] is True
    assert again["already_booted"] is True
    assert len(app.router.added) == 5
    assert site.status()["attempts"] == 1


def test_expected_environment_mismatch_refused():
    app = FakeApp()
    config = {**CONFIG, "smartstock_preview_callsite":
              {"enabled": True, "expected_environment": "production"}}
    result = BootCallSite(config, HANDLERS).startup(app)
    assert result["error"] == "callsite_not_configured"
    assert app.router.added == []
    matching = {**CONFIG, "smartstock_preview_callsite":
                {"enabled": True, "expected_environment": "development"}}
    assert BootCallSite(matching, HANDLERS).startup(app)["ok"] is True


def test_bad_failure_policy_refused_before_boot():
    app = FakeApp()
    config = {**CONFIG, "smartstock_preview_callsite":
              {"enabled": True, "on_boot_failure": "ignore"}}
    assert BootCallSite(config, HANDLERS).startup(app)["ok"] is False
    assert app.router.added == []


def test_providers_resolved_at_startup():
    app = FakeApp()
    calls = []
    site = BootCallSite(lambda: calls.append("config") or CONFIG,
                        lambda: calls.append("handlers") or HANDLERS)
    assert calls == []  # nothing resolved before startup
    assert site.startup(app)["ok"] is True
    assert calls == ["config", "handlers"]


def test_provider_failure_boots_nothing_and_leaks_nothing():
    app = FakeApp()

    def boom():
        raise RuntimeError("secret-config-value")

    result = BootCallSite(boom, HANDLERS).startup(app)
    assert result["error"] == "callsite_config_unavailable"
    assert "secret" not in str(result)
    assert BootCallSite(CONFIG, boom).startup(app)["error"] == \
        "callsite_handlers_unavailable"
    assert BootCallSite(CONFIG, "handlers").startup(app)["ok"] is False
    assert app.router.added == []


def test_invalid_shutdown_hook_refused_before_install():
    app = FakeApp()
    site = BootCallSite(CONFIG, HANDLERS, register_shutdown="x")
    assert site.startup(app)["error"] == "shutdown_hook_invalid"
    assert app.router.added == []


def test_shutdown_hook_passed_through():
    app = FakeApp()
    hooks = []
    site = BootCallSite(CONFIG, HANDLERS, register_shutdown=hooks.append)
    assert site.startup(app)["ok"] is True
    assert len(hooks) == 1
    assert hooks[0]()["ok"] is True
    assert site.status()["booted"] is False


def test_wrap_app_factory_builds_and_boots_once():
    built = []

    def factory(name):
        built.append(name)
        return FakeApp()

    create = wrap_app_factory(factory, BootCallSite(CONFIG, HANDLERS))
    app = create("host")
    assert built == ["host"]
    assert len(app.router.added) == 5


def test_wrap_raises_by_default_on_boot_failure():
    create = wrap_app_factory(FakeApp, BootCallSite({}, HANDLERS))
    with pytest.raises(PreviewBootError) as caught:
        create()
    assert caught.value.code == "callsite_not_configured"


def test_wrap_serve_without_preview_only_when_explicit():
    config = {**CONFIG,
              "smartstock_preview_boot": {"enabled": True,
                                          "environment": "production"},
              "smartstock_preview_callsite":
              {"enabled": True,
               "on_boot_failure": "serve_without_preview"}}
    site = BootCallSite(config, HANDLERS)
    app = wrap_app_factory(FakeApp, site)()
    assert app.router.added == []  # production boot refused, app served
    assert site.status()["last_error"] == "boot_not_configured"


def test_wrap_rejects_invalid_factory_and_callsite():
    with pytest.raises(PreviewBootError):
        wrap_app_factory("factory", BootCallSite(CONFIG, HANDLERS))
    with pytest.raises(PreviewBootError):
        wrap_app_factory(FakeApp, object())


def test_failed_startup_can_retry_after_fix():
    app = FakeApp()
    state = {"config": {}}
    site = BootCallSite(lambda: state["config"], HANDLERS)
    assert site.startup(app)["ok"] is False
    state["config"] = CONFIG
    assert site.startup(app)["ok"] is True
    assert site.status()["attempts"] == 2
    assert site.status()["last_error"] is None


def test_status_counts_only():
    app = FakeApp()
    site = BootCallSite(CONFIG, HANDLERS)
    assert site.startup(app)["ok"] is True
    status = site.status()
    assert status["booted"] is True
    assert status["route_count"] == 5
    assert "path" not in str(status) and "handler" not in str(status)
    assert "dispatch" not in str(status)
