"""Unit tests for smartstock.host_fetch_wiring (#35)."""

import json

from smartstock.console_page_wiring import ClickSession, build_click_request
from smartstock.host_fetch_wiring import build_fetch_request, execute_click

PATH = "/api/method/smartstock.api.preview.dispatch_preview"


def view():
    return {
        "preview_only": True,
        "locale": "en",
        "endpoints": [
            {"name": "reporting.preview", "capability": "view_reports",
             "state": "runnable", "requires_idempotency": False},
            {"name": "finance.preview", "capability": "view_finance",
             "state": "runnable", "requires_idempotency": True},
        ],
    }


def built(endpoint="reporting.preview", key=None):
    return build_click_request(view(), endpoint, {"branch": "main"},
                               idempotency_key=key)


def test_descriptor_is_same_origin_post_json():
    out = build_fetch_request(built(), PATH, csrf_token="csrf-token-1234")
    assert out["ok"] is True and out["preview_only"] is True
    fetch = out["fetch"]
    assert fetch["url"] == PATH and fetch["method"] == "POST"
    assert fetch["credentials"] == "same-origin"
    assert fetch["headers"]["X-Frappe-CSRF-Token"] == "csrf-token-1234"
    assert json.loads(fetch["body"]) == {
        "endpoint": "reporting.preview", "payload": {"branch": "main"}}


def test_offsite_and_traversal_paths_refused():
    for bad in ("https://evil.example/x", "//evil.example/x", "/a/../b",
                "/a?x=1", "/a#frag", "relative/path", "/a\\b", "", None, 42):
        out = build_fetch_request(built(), bad)
        assert out["ok"] is False and out["error"] == "invalid_dispatch_path", bad


def test_forged_envelopes_refused():
    good = built()
    for mutate in (
        lambda b: b.update(ok=False),
        lambda b: b.update(preview_only=False),
        lambda b: b["request"].update(method="GET"),
        lambda b: b["request"]["body"].update(endpoint="finance.preview"),
        lambda b: b["request"]["headers"].update(
            {"Content-Type": "text/plain"}),
        lambda b: b["request"]["headers"].update(
            {"Idempotency-Key": "click-2026-9999"}),
    ):
        forged = json.loads(json.dumps(good))
        mutate(forged)
        out = build_fetch_request(forged, PATH)
        assert out["ok"] is False and out["error"] == "invalid_request"


def test_idempotency_mismatch_refused():
    forged = json.loads(json.dumps(built("finance.preview", "click-2026-0001")))
    forged["request"]["headers"]["Idempotency-Key"] = "click-2026-0002"
    assert build_fetch_request(forged, PATH)["ok"] is False


def test_bad_csrf_and_timeout_refused():
    assert build_fetch_request(built(), PATH, csrf_token="has space")["error"] \
        == "invalid_csrf_token"
    for bad in (0, 61, True, "15", None):
        assert build_fetch_request(built(), PATH, timeout_seconds=bad)["error"] \
            == "invalid_timeout"


def test_execute_success_classifies_without_values_or_csrf():
    seen = []

    def transport(fetch):
        seen.append(fetch)
        return 200, {"ok": True, "result": {"rows": [1], "api_secret": "x"}}

    out = execute_click(built(), transport, PATH, csrf_token="csrf-token-1234")
    assert out["ok"] is True and out["result_keys"] == ["rows"]
    assert "csrf-token-1234" not in json.dumps(out)
    assert seen[0]["headers"]["X-Frappe-CSRF-Token"] == "csrf-token-1234"


def test_execute_accepts_mapping_and_json_text_bodies():
    out = execute_click(
        built(), lambda f: {"status": 200, "body": '{"ok": true, "result": {}}'},
        PATH)
    assert out["ok"] is True


def test_http_error_never_retried():
    calls = []

    def transport(fetch):
        calls.append(fetch)
        return 403, {"ok": False, "error": "missing_capability"}

    out = execute_click(built("finance.preview", "click-2026-0001"),
                        transport, PATH)
    assert out["ok"] is False and out["error"] == "missing_capability"
    assert len(calls) == 1


def test_transport_exception_retried_once_only_with_key():
    calls = []

    def flaky(fetch):
        calls.append(fetch)
        if len(calls) == 1:
            raise ConnectionError("boom with secret detail")
        return 200, {"ok": True, "result": {}}

    out = execute_click(built("finance.preview", "click-2026-0001"),
                        flaky, PATH)
    assert out["ok"] is True and len(calls) == 2
    assert calls[0]["body"] == calls[1]["body"]
    assert calls[0]["headers"]["Idempotency-Key"] == "click-2026-0001"


def test_transport_exception_without_key_not_retried_and_generic():
    calls = []

    def down(fetch):
        calls.append(fetch)
        raise ConnectionError("secret host detail")

    out = execute_click(built(), down, PATH)
    assert out == {"ok": False, "error": "transport_failed",
                   "endpoint": "reporting.preview", "preview_only": True}
    assert len(calls) == 1


def test_session_guard_blocks_second_send():
    session = ClickSession()
    calls = []

    def transport(fetch):
        calls.append(fetch)
        return 200, {"ok": True, "result": {}}

    first = execute_click(built(), transport, PATH, session=session)
    second = execute_click(built(), transport, PATH, session=session)
    assert first["ok"] is True
    assert second["ok"] is False and second["error"] == "already_completed"
    assert len(calls) == 1


def test_failed_click_retryable_with_same_key_via_session():
    session = ClickSession()
    state = {"fail": True}

    def transport(fetch):
        if state["fail"]:
            return 503, {"ok": False, "error": "persistence_unavailable"}
        return 200, {"ok": True, "result": {}}

    click = built("finance.preview", "click-2026-0001")
    assert execute_click(click, transport, PATH, session=session)["ok"] is False
    state["fail"] = False
    assert execute_click(click, transport, PATH, session=session)["ok"] is True


def test_unusable_transport_and_session_refused():
    assert execute_click(built(), None, PATH)["error"] == "transport_unavailable"
    assert execute_click(built(), lambda f: (200, {}), PATH,
                         session=object())["error"] == "invalid_session"


def test_garbage_transport_return_is_invalid_response():
    for raw in (None, "ok", (200,), {"status": 200, "body": "not json"}):
        out = execute_click(built(), lambda f, r=raw: r, PATH)
        assert out["ok"] is False and out["error"] == "invalid_response", raw
