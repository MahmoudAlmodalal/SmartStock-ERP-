"""Tests for smartstock.asset_serving_wiring (#35)."""

from smartstock.asset_serving_wiring import (
    asset_status,
    asset_url,
    loading_plan,
    script_tag,
    serve_asset,
    verify_asset,
)

CONFIG = {
    "smartstock_preview_asset": {
        "enabled": True,
        "dispatch_path": "/api/method/smartstock.api.preview.dispatch_preview",
        "timeout_seconds": 15,
    }
}


def _request(**overrides):
    asset = asset_url(CONFIG)
    request = {"method": "GET", "path": asset["url"], "headers": {}}
    request.update(overrides)
    return request


def test_unconfigured_and_disabled_fail_closed():
    assert asset_url({})["ok"] is False
    assert asset_url(None)["ok"] is False
    disabled = {"smartstock_preview_asset": {"enabled": False,
                "dispatch_path": "/api/x"}}
    assert asset_url(disabled)["status"] == 503
    assert serve_asset(disabled, _request())["status"] == 503
    assert asset_status(disabled) == {
        "ok": True, "preview_only": True, "enabled": False}


def test_invalid_dispatch_path_fails_closed():
    bad = {"smartstock_preview_asset": {"enabled": True,
           "dispatch_path": "https://evil.example/x"}}
    assert asset_url(bad)["ok"] is False
    bad_timeout = {"smartstock_preview_asset": {"enabled": True,
                   "dispatch_path": "/api/x", "timeout_seconds": 999}}
    assert asset_url(bad_timeout)["ok"] is False


def test_asset_url_is_content_addressed_with_sri():
    asset = asset_url(CONFIG)
    assert asset["ok"] is True
    assert asset["url"].startswith("/assets/smartstock-preview/")
    assert asset["url"].endswith("/smartstock-preview-transport.js")
    assert asset["sha256"][:16] in asset["url"]
    assert asset["integrity"].startswith("sha256-")
    assert asset["global_name"] == "SmartStockPreviewTransport"


def test_serve_get_returns_script_and_pinned_headers():
    response = serve_asset(CONFIG, _request())
    assert response["status"] == 200
    assert "SmartStockPreviewTransport" in response["body"]
    headers = response["headers"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "immutable" in headers["Cache-Control"]
    assert headers["ETag"].strip('"') == asset_url(CONFIG)["sha256"]
    assert int(headers["Content-Length"]) == len(
        response["body"].encode("utf-8"))
    assert "Set-Cookie" not in headers


def test_serve_head_has_no_body():
    response = serve_asset(CONFIG, _request(method="HEAD"))
    assert response["status"] == 200
    assert response["body"] == ""


def test_if_none_match_returns_304():
    etag = serve_asset(CONFIG, _request())["headers"]["ETag"]
    response = serve_asset(
        CONFIG, _request(headers={"If-None-Match": etag}))
    assert response["status"] == 304
    assert response["body"] == ""


def test_wrong_hash_or_filename_is_generic_404():
    asset = asset_url(CONFIG)
    wrong_hash = asset["url"].replace(asset["sha256"][:16], "0" * 16)
    assert serve_asset(CONFIG, _request(path=wrong_hash))["status"] == 404
    wrong_name = asset["url"].replace(
        "smartstock-preview-transport.js", "other.js")
    assert serve_asset(CONFIG, _request(path=wrong_name))["status"] == 404


def test_traversal_and_query_paths_refused():
    for path in (
        "/assets/smartstock-preview/../secret.js",
        "/assets/smartstock-preview/%2e%2e/smartstock-preview-transport.js",
        asset_url(CONFIG)["url"] + "?v=1",
        "//assets/smartstock-preview/x/smartstock-preview-transport.js",
    ):
        assert serve_asset(CONFIG, _request(path=path))["status"] == 404


def test_non_get_methods_refused():
    for method in ("POST", "PUT", "DELETE", "get", None):
        assert serve_asset(CONFIG, _request(method=method))["status"] == 405


def test_request_cannot_override_config():
    request = _request()
    request["smartstock_preview_asset"] = {
        "enabled": True, "dispatch_path": "/evil"}
    response = serve_asset({}, request)
    assert response["status"] == 503


def test_script_tag_external_with_sri_and_defer():
    result = script_tag(CONFIG)
    assert result["ok"] is True
    tag = result["tag"]
    assert tag.startswith('<script src="/assets/smartstock-preview/')
    assert 'integrity="sha256-' in tag
    assert "defer" in tag
    assert tag.endswith("></script>")
    assert "SmartStockPreviewTransport =" not in tag  # no inline script


def test_script_tag_nonce_validated_and_escaped():
    ok = script_tag(CONFIG, nonce="abcDEF1234567890+/=_-xyz")
    assert ok["ok"] is True
    assert 'nonce="abcDEF1234567890+/=_-xyz"' in ok["tag"]
    for bad in ('"><script>alert(1)</script>', "short", 12345):
        assert script_tag(CONFIG, nonce=bad)["ok"] is False


def test_verify_asset_accepts_served_bytes_only():
    body = serve_asset(CONFIG, _request())["body"]
    assert verify_asset(body, CONFIG)["ok"] is True
    assert verify_asset(body.encode("utf-8"), CONFIG)["ok"] is True
    assert verify_asset(body + " ", CONFIG)["ok"] is False
    assert verify_asset(body.replace("fetch", "eval"), CONFIG)["ok"] is False
    assert verify_asset(None, CONFIG)["ok"] is False


def test_loading_plan_requires_global():
    plan = loading_plan(CONFIG)
    assert plan["ok"] is True
    steps = [step["step"] for step in plan["steps"]]
    assert steps == ["insert_script_tag", "await_load", "require_global"]
    assert plan["steps"][-1]["on_missing"] == "refuse_preview"
    assert loading_plan({})["ok"] is False


def test_status_is_checksum_only():
    status = asset_status(CONFIG)
    assert status["enabled"] is True
    assert "javascript" not in status
    assert status["sha256"] == asset_url(CONFIG)["sha256"]
