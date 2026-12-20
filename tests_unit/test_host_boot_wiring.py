"""Tests for smartstock.host_boot_wiring (#35)."""

from smartstock.host_boot_wiring import (
    boot_preview,
    boot_status,
    shutdown_preview,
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


def test_unconfigured_boot_fail_closed():
    app = FakeApp()
    assert boot_preview({}, app, HANDLERS)["error"] == "boot_not_configured"
    no_env = {**CONFIG, "smartstock_preview_boot": {"enabled": True}}
    assert boot_preview(no_env, app, HANDLERS)["ok"] is False
    bad_env = {**CONFIG, "smartstock_preview_boot":
               {"enabled": True, "environment": "prod"}}
    assert boot_preview(bad_env, app, HANDLERS)["ok"] is False
    assert app.router.added == []


def test_production_needs_explicit_allowance():
    app = FakeApp()
    prod = {**CONFIG, "smartstock_preview_boot":
            {"enabled": True, "environment": "production"}}
    assert boot_preview(prod, app, HANDLERS)["ok"] is False
    assert app.router.added == []
    allowed = {**CONFIG, "smartstock_preview_boot":
               {"enabled": True, "environment": "production",
                "allow_production": True}}
    assert boot_preview(allowed, app, HANDLERS)["ok"] is True


def test_boot_installs_all_routes_once():
    app = FakeApp()
    result = boot_preview(CONFIG, app, HANDLERS)
    assert result["ok"] is True
    assert result["already_booted"] is False
    assert result["route_count"] == 5
    assert len(app.router.added) == 5
    again = boot_preview(CONFIG, app, HANDLERS)
    assert again["ok"] is True
    assert again["already_booted"] is True
    assert len(app.router.added) == 5  # no duplicate install


def test_boot_conflict_on_changed_fingerprint():
    app = FakeApp()
    assert boot_preview(CONFIG, app, HANDLERS)["ok"] is True
    changed = {**CONFIG, "smartstock_preview_asset":
               {**CONFIG["smartstock_preview_asset"],
                "timeout_seconds": 30}}
    result = boot_preview(changed, app, HANDLERS)
    assert result["ok"] is False
    assert result["error"] == "boot_conflict"
    assert len(app.router.added) == 5


def test_app_itself_as_router():
    router = FakeRouter()
    result = boot_preview(CONFIG, router, HANDLERS)
    assert result["ok"] is True
    assert len(router.added) == 5


def test_unsupported_app_refused():
    assert boot_preview(CONFIG, object(), HANDLERS)["error"] == \
        "router_unsupported"


def test_missing_handler_installs_nothing():
    app = FakeApp()
    handlers = {k: v for k, v in HANDLERS.items() if k != "serve_asset"}
    result = boot_preview(CONFIG, app, handlers)
    assert result["ok"] is False
    assert app.router.added == []
    assert boot_status(CONFIG, app)["booted"] is False


def test_shutdown_removes_exactly_booted_routes():
    app = FakeApp()
    app.router.routes.append({"method": "GET", "path": "/host/thing"})
    assert boot_preview(CONFIG, app, HANDLERS)["ok"] is True
    result = shutdown_preview(CONFIG, app)
    assert result["ok"] is True
    assert result["removed"] == 5
    assert app.router.routes == [{"method": "GET", "path": "/host/thing"}]
    assert shutdown_preview(CONFIG, app)["error"] == "not_booted"
    # A fresh boot after shutdown works again.
    assert boot_preview(CONFIG, app, HANDLERS)["ok"] is True


def test_shutdown_hook_registered_once_and_works():
    app = FakeApp()
    hooks = []
    result = boot_preview(CONFIG, app, HANDLERS,
                          register_shutdown=hooks.append)
    assert result["ok"] is True
    assert len(hooks) == 1
    assert hooks[0]()["ok"] is True
    assert boot_status(CONFIG, app)["booted"] is False


def test_shutdown_hook_failure_rolls_back():
    app = FakeApp()

    def boom(_fn):
        raise RuntimeError("nope")

    result = boot_preview(CONFIG, app, HANDLERS, register_shutdown=boom)
    assert result["ok"] is False
    assert result["error"] == "shutdown_hook_failed"
    assert app.router.routes == []
    assert boot_status(CONFIG, app)["booted"] is False


def test_invalid_shutdown_hook_refused_before_install():
    app = FakeApp()
    result = boot_preview(CONFIG, app, HANDLERS, register_shutdown="x")
    assert result["ok"] is False
    assert app.router.added == []


def test_marker_failure_rolls_back():
    class FrozenApp:
        def __init__(self):
            object.__setattr__(self, "router", FakeRouter())

        def __setattr__(self, name, value):
            raise AttributeError("frozen")

    app = FrozenApp()
    result = boot_preview(CONFIG, app, HANDLERS)
    assert result["ok"] is False
    assert result["error"] == "boot_marker_failed"
    assert app.router.routes == []


def test_boot_status_counts_only():
    app = FakeApp()
    before = boot_status(CONFIG, app)
    assert before["boot_configured"] is True
    assert before["booted"] is False
    assert before["route_count"] == 0
    assert boot_preview(CONFIG, app, HANDLERS)["ok"] is True
    after = boot_status(CONFIG, app)
    assert after["booted"] is True
    assert after["route_count"] == 5
    assert after["environment"] == "development"
    assert "path" not in str(after) and "handler" not in str(after)


def test_existing_route_conflict_refused_at_boot():
    app = FakeApp()
    existing = [{"method": "POST",
                 "path": "/api/method/smartstock.api.preview.dispatch_preview"}]
    result = boot_preview(CONFIG, app, HANDLERS, existing=existing)
    assert result["ok"] is False
    assert app.router.added == []
