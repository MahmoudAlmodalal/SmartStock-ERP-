"""Unit tests for smartstock.browser_adapter_wiring (#35)."""

import hashlib
import unittest

from smartstock.browser_adapter_wiring import (
    adapter_manifest,
    render_browser_adapter,
)

PATH = "/api/method/smartstock.api.preview.dispatch_preview"


class RenderTests(unittest.TestCase):
    def test_renders_pinned_script_with_checksum(self):
        out = render_browser_adapter(PATH)
        self.assertTrue(out["ok"])
        self.assertTrue(out["preview_only"])
        self.assertEqual(out["filename"], "smartstock-preview-transport.js")
        self.assertEqual(out["content_type"], "application/javascript")
        encoded = out["javascript"].encode("utf-8")
        self.assertEqual(out["bytes"], len(encoded))
        self.assertEqual(out["sha256"], hashlib.sha256(encoded).hexdigest())
        self.assertIn('"' + PATH + '"', out["javascript"])
        self.assertIn("window.SmartStockPreviewTransport", out["javascript"])

    def test_render_is_deterministic(self):
        self.assertEqual(
            render_browser_adapter(PATH, 20), render_browser_adapter(PATH, 20)
        )

    def test_rejects_offsite_or_malformed_paths(self):
        for bad in (
            "https://evil.example/x",
            "//evil.example/x",
            "/api/../secret",
            "/api/x?y=1",
            "/api/x#frag",
            "/api\\x",
            "api/relative",
            "",
            None,
            42,
        ):
            out = render_browser_adapter(bad)
            self.assertFalse(out["ok"], bad)
            self.assertEqual(out["error"], "invalid_dispatch_path")
            self.assertNotIn("javascript", out)

    def test_rejects_out_of_range_timeouts(self):
        for bad in (0, 61, -1, 1.5, True, "15", None):
            out = render_browser_adapter(PATH, bad)
            self.assertFalse(out["ok"], bad)
            self.assertEqual(out["error"], "invalid_timeout")

    def test_accepts_timeout_bounds(self):
        for good in (1, 60):
            out = render_browser_adapter(PATH, good)
            self.assertTrue(out["ok"])
            self.assertEqual(out["timeout_seconds"], good)
            self.assertIn("= %d;" % good, out["javascript"])


class ScriptInvariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = render_browser_adapter(PATH)["javascript"]

    def test_request_is_pinned(self):
        for fragment in (
            'method: "POST"',
            'credentials: "same-origin"',
            'redirect: "error"',
            'cache: "no-store"',
            'referrerPolicy: "same-origin"',
            "AbortController",
            "controller.abort()",
        ):
            self.assertIn(fragment, self.js)

    def test_descriptor_revalidated_in_browser(self):
        for fragment in (
            "descriptor.url !== DISPATCH_PATH",
            'descriptor.method !== "POST"',
            'descriptor.credentials !== "same-origin"',
            'headers["Content-Type"] !== "application/json"',
            "MAX_BODY_BYTES",
            "MAX_RESPONSE_BYTES",
        ):
            self.assertIn(fragment, self.js)

    def test_header_whitelist_only(self):
        for name in (
            "Content-Type",
            "Accept",
            "Idempotency-Key",
            "X-Frappe-CSRF-Token",
        ):
            self.assertIn('"%s": true' % name, self.js)
        self.assertNotIn("Authorization", self.js)

    def test_no_dom_storage_cookie_console_or_eval(self):
        for banned in (
            "eval(",
            "innerHTML",
            "localStorage",
            "sessionStorage",
            "document.cookie",
            "console.",
            "document.",
        ):
            self.assertNotIn(banned, self.js)

    def test_failures_are_generic(self):
        self.assertIn('throw new Error("transport_failed")', self.js)
        self.assertNotIn("err.message", self.js)
        self.assertNotIn("String(err)", self.js)

    def test_returns_status_body_shape(self):
        self.assertIn("return { status: response.status, body: body };", self.js)
        self.assertIn("JSON.parse(text)", self.js)

    def test_no_secret_rendered(self):
        # Rendering takes no secret input; nothing token-like is baked in.
        self.assertNotIn("csrf_token", self.js.lower().replace(
            "x-frappe-csrf-token", ""))
        self.assertNotIn("password", self.js.lower())


class ManifestTests(unittest.TestCase):
    def test_manifest_is_counts_and_checksum_only(self):
        out = adapter_manifest(PATH, 30)
        self.assertTrue(out["ok"])
        self.assertNotIn("javascript", out)
        self.assertEqual(out["global_name"], "SmartStockPreviewTransport")
        self.assertEqual(out["timeout_seconds"], 30)
        rendered = render_browser_adapter(PATH, 30)
        self.assertEqual(out["sha256"], rendered["sha256"])
        self.assertEqual(out["bytes"], rendered["bytes"])

    def test_manifest_fails_closed(self):
        out = adapter_manifest("https://evil.example/x")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"], "invalid_dispatch_path")


if __name__ == "__main__":
    unittest.main()
