"""Tests for smartstock.route_registration_wiring (#35)."""

from smartstock.asset_serving_wiring import asset_url
from smartstock.route_registration_wiring import (
    check_registration,
    match_route,
    register_routes,
    route_status,
    route_table,
)

CONFIG = {
    "smartstock_preview_asset": {
        "enabled": True,
        "dispatch_path": "/api/method/smartstock.api.preview.dispatch_preview",
        "timeout_seconds": 15,
    },
    "smartstock_preview_routes": {"enabled": True},
}
DISPATCH = "/api/method/smartstock.api.preview.dispatch_preview"


def test_unconfigured_or_disabled_fail_closed():
    assert route_table({})["status"] == 503
    disabled = {**CONFIG, "smartstock_preview_routes": {"enabled": False}}
    assert route_table(disabled)["ok"] is False
    # Routes without the configured asset are refused too.
    no_asset = {"smartstock_preview_routes": {"enabled": True}}
    assert route_table(no_asset)["ok"] is False
    assert route_status({})["enabled"] is False


def test_route_table_is_fixed_no_guest_no_wildcards():
    table = route_table(CONFIG)
    assert table["ok"] is True
    names = [r["name"] for r in table["routes"]]
    assert names == ["preview_asset", "preview_dispatch",
                     "preview_catalogue", "preview_console",
                     "preview_persistence_status"]
    for route in table["routes"]:
        assert route["guest"] is False
        assert route["preview_only"] is True
        assert "*" not in route["path"]
    dispatch = table["routes"][1]
    assert dispatch["methods"] == ["POST"]
    assert dispatch["path"] == DISPATCH


def test_check_registration_clean_host():
    result = check_registration(CONFIG, [
        {"method": "GET", "path": "/api/method/other.thing"},
        {"method": "POST", "path": DISPATCH + "_extra"},
    ])
    assert result["ok"] is True
    assert result["route_count"] == 5
    assert result["existing_count"] == 2


def test_exact_conflict_refused():
    result = check_registration(CONFIG, [
        {"method": "POST", "path": DISPATCH}])
    assert result["ok"] is False
    assert result["status"] == 409
    assert result["conflicts"] == ["preview_dispatch"]


def test_wildcard_and_prefix_shadowing_refused():
    for host_path in ("/*", "/api/method/smartstock.api.preview/*",
                      "/assets/*"):
        result = check_registration(CONFIG, [
            {"method": "*", "path": host_path}])
        assert result["ok"] is False, host_path


def test_concrete_host_asset_path_conflicts():
    result = check_registration(CONFIG, [
        {"method": "GET",
         "path": "/assets/smartstock-preview/" + "a" * 16
         + "/smartstock-preview-transport.js"}])
    assert result["conflicts"] == ["preview_asset"]


def test_invalid_existing_routes_refused():
    for bad in (None, "x", [{"method": "GET"}], [{"path": "/x"}],
                [{"method": "GET", "path": "relative"}], [42]):
        assert check_registration(CONFIG, bad)["ok"] is False


def test_register_adds_all_routes_in_order():
    added = []
    result = register_routes(CONFIG, [], lambda r: added.append(r) or True)
    assert result["ok"] is True
    assert result["route_count"] == 5
    assert [r["name"] for r in added] == result["registered"]


def test_register_conflict_adds_nothing():
    added = []
    result = register_routes(
        CONFIG, [{"method": "GET",
                  "path": "/api/method/smartstock.api.preview.preview_console"}],
        lambda r: added.append(r) or True)
    assert result["ok"] is False
    assert added == []


def test_register_failure_rolls_back():
    added, removed = [], []

    def add(route):
        if route["name"] == "preview_console":
            raise RuntimeError("router exploded with secret detail")
        added.append(route["name"])
        return True

    result = register_routes(
        CONFIG, [], add, lambda r: removed.append(r["name"]) or True)
    assert result["ok"] is False
    assert result["error"] == "registration_failed"
    assert "secret" not in str(result)
    assert removed == list(reversed(added))
    assert result["rolled_back"] == len(added)


def test_register_false_result_is_failure():
    result = register_routes(CONFIG, [], lambda r: False)
    assert result["ok"] is False
    assert result["added"] == 0


def test_match_dispatch_and_console():
    assert match_route(CONFIG, "POST", DISPATCH)["name"] == "preview_dispatch"
    console = match_route(
        CONFIG, "GET", "/api/method/smartstock.api.preview.preview_console")
    assert console["handler"] == "preview_console"
    assert console["guest"] is False


def test_match_asset_only_current_hash():
    url = asset_url(CONFIG)["url"]
    assert match_route(CONFIG, "GET", url)["name"] == "preview_asset"
    assert match_route(CONFIG, "HEAD", url)["ok"] is True
    stale = url.replace(asset_url(CONFIG)["sha256"][:16], "0" * 16)
    assert match_route(CONFIG, "GET", stale)["status"] == 404


def test_match_wrong_method_405_with_allow():
    result = match_route(CONFIG, "GET", DISPATCH)
    assert result["status"] == 405
    assert result["allow"] == ["POST"]


def test_match_unknown_traversal_and_query_refused():
    for path in ("/api/method/smartstock.api.preview.evil",
                 DISPATCH + "?x=1", "/assets/../secret",
                 DISPATCH + "/extra", None, 42):
        assert match_route(CONFIG, "POST", path)["status"] == 404


def test_status_counts_only():
    status = route_status(CONFIG)
    assert status["enabled"] is True
    assert status["route_count"] == 5
    assert status["methods"] == ["GET", "HEAD", "POST"]
    assert "routes" not in status
