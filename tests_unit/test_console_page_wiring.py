"""Unit tests for smartstock.console_page_wiring (#35)."""

from smartstock.console_page_wiring import (
    ClickSession,
    build_click_request,
    parse_click_response,
)


def view(**overrides):
    base = {
        "preview_only": True,
        "locale": "en",
        "endpoints": [
            {"name": "reporting.preview", "capability": "view_reports",
             "state": "runnable", "requires_idempotency": False},
            {"name": "finance.preview", "capability": "view_finance",
             "state": "runnable", "requires_idempotency": True},
            {"name": "pos.preview", "capability": "use_pos",
             "state": "disabled", "reason": "missing_capability"},
        ],
    }
    base.update(overrides)
    return base


def test_runnable_click_builds_post_envelope():
    built = build_click_request(view(), "reporting.preview", {"branch": "main"})
    assert built["ok"] is True and built["preview_only"] is True
    request = built["request"]
    assert request["method"] == "POST"
    assert request["headers"] == {"Content-Type": "application/json"}
    assert request["body"] == {
        "endpoint": "reporting.preview", "payload": {"branch": "main"}}
    assert request["capability"] == "view_reports"


def test_idempotency_key_carried_in_header_and_body():
    built = build_click_request(
        view(), "finance.preview", {}, idempotency_key="click-2026-0001")
    assert built["ok"] is True
    assert built["request"]["headers"]["Idempotency-Key"] == "click-2026-0001"
    assert built["request"]["body"]["idempotency_key"] == "click-2026-0001"


def test_missing_required_idempotency_key_refused():
    built = build_click_request(view(), "finance.preview", {})
    assert built["ok"] is False
    assert built["error"] == "idempotency_key_required"


def test_invalid_idempotency_key_refused():
    for bad in ("short", "has space in it", 42, ""):
        built = build_click_request(
            view(), "finance.preview", {}, idempotency_key=bad)
        assert built["ok"] is False
        assert built["error"] == "invalid_idempotency_key"


def test_non_preview_view_fails_closed():
    for bad in (None, {}, view(preview_only=False), view(preview_only="yes")):
        built = build_click_request(bad, "reporting.preview", {})
        assert built["ok"] is False
        assert built["error"] == "console_unavailable"


def test_disabled_unknown_and_forged_endpoints_refused():
    for name in ("pos.preview", "nope.preview", "../etc", 42, None):
        built = build_click_request(view(), name, {})
        assert built["ok"] is False
        assert built["error"] == "endpoint_not_runnable"


def test_duplicate_endpoint_rows_refused():
    dup = view()
    dup["endpoints"] = dup["endpoints"] + [dict(dup["endpoints"][0])]
    built = build_click_request(dup, "reporting.preview", {})
    assert built["ok"] is False
    assert built["error"] == "endpoint_not_runnable"


def test_forged_capability_refused():
    forged = view()
    forged["endpoints"][0]["capability"] = "Admin; DROP"
    built = build_click_request(forged, "reporting.preview", {})
    assert built["ok"] is False


def test_payload_must_be_bounded_json_object():
    for bad in (None, [], "x", {"a": object()}, {1: "x"}, {"": "x"}):
        built = build_click_request(view(), "reporting.preview", bad)
        assert built["ok"] is False
        assert built["error"] == "invalid_payload"
    deep = current = {}
    for _ in range(12):
        current["n"] = {}
        current = current["n"]
    assert build_click_request(view(), "reporting.preview", deep)["ok"] is False
    big = {"blob": "x" * (70 * 1024)}
    assert build_click_request(view(), "reporting.preview", big)["ok"] is False


def test_secret_payload_keys_refused_anywhere():
    for payload in ({"api_key": "x"}, {"nested": {"password": "x"}},
                    {"rows": [{"auth_token": "x"}]}):
        built = build_click_request(view(), "reporting.preview", payload)
        assert built["ok"] is False
        assert built["error"] == "invalid_payload"


def test_error_messages_localized():
    built = build_click_request(view(locale="ar"), "pos.preview", {})
    assert built["ok"] is False
    assert "غير متاحة" in built["message"]
    built = build_click_request(view(locale="xx"), "pos.preview", {})
    assert "not available" in built["message"]


def test_session_blocks_double_submit_and_replay():
    session = ClickSession()
    built = build_click_request(view(), "reporting.preview", {})
    assert session.begin(built)["ok"] is True
    again = session.begin(built)
    assert again["ok"] is False and again["error"] == "double_submit"
    assert session.complete("reporting.preview", True)["state"] == "completed"
    replay = session.begin(built)
    assert replay["ok"] is False and replay["error"] == "already_completed"
    assert session.status()["counts"] == {
        "in_flight": 0, "completed": 1, "failed": 0}


def test_session_retry_after_failure_same_key_only():
    session = ClickSession()
    built = build_click_request(
        view(), "finance.preview", {}, idempotency_key="click-2026-0002")
    assert session.begin(built)["ok"] is True
    assert session.complete("finance.preview", False)["state"] == "failed"
    other = build_click_request(
        view(), "finance.preview", {}, idempotency_key="click-2026-9999")
    refused = session.begin(other)
    assert refused["ok"] is False
    assert refused["error"] == "invalid_idempotency_key"
    assert session.begin(built)["ok"] is True


def test_session_rejects_forged_requests():
    session = ClickSession()
    for bad in (None, {}, {"ok": True}, {"ok": True, "request": {}},
                {"ok": False, "error": "x"}):
        assert session.begin(bad)["ok"] is False
    assert session.complete("reporting.preview", True)["ok"] is False


def test_parse_click_response_classifies_and_redacts():
    ok = parse_click_response(200, {"ok": True, "result": {
        "total": 3, "api_token": "sekret", "rows": []}})
    assert ok["ok"] is True
    assert ok["result_keys"] == ["rows", "total"]
    err = parse_click_response(409, {"ok": False, "error": "idempotency_conflict"})
    assert err == {"ok": False, "error": "idempotency_conflict",
                   "status": 409, "preview_only": True}
    forged = parse_click_response(500, {"error": "<script>"})
    assert forged["error"] == "dispatch_failed"
    assert parse_click_response("200", {"ok": True})["ok"] is False
    assert parse_click_response(200, None)["ok"] is False
    assert parse_click_response(200, {"ok": False})["ok"] is False
