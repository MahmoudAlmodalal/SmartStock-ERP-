import unittest

from smartstock.console_render_wiring import render_console_html, render_result_html


def view(**over):
    base = {
        "ok": True,
        "preview_only": True,
        "locale": "en",
        "dir": "ltr",
        "title": "Preview console",
        "preview_only_label": "Preview only - nothing is saved or posted.",
        "endpoints": [
            {"name": "reporting_preview", "issue": 51, "capability": "view_reports",
             "requires_idempotency": False, "state": "runnable", "reason": None,
             "reason_label": "Runnable", "idempotency_label": None},
            {"name": "pos_preview", "issue": 49, "capability": "use_pos",
             "requires_idempotency": True, "state": "disabled",
             "reason": "missing_capability", "reason_label": "Missing capability",
             "idempotency_label": "Idempotency key required"},
        ],
        "persistence": {"state": "ready", "label": "Ready.", "stored": 3,
                        "capacity": 100, "contents": "never-echo"},
    }
    base.update(over)
    return base


class ConsoleRenderTests(unittest.TestCase):
    def test_renders_runnable_and_disabled(self):
        out = render_console_html(view())
        self.assertIn('data-endpoint="reporting_preview"', out)
        self.assertIn('data-state="runnable"', out)
        self.assertIn('data-state="disabled"', out)
        self.assertIn('data-reason="missing_capability"', out)
        self.assertIn(" disabled", out)
        self.assertIn("Idempotency key required", out)
        self.assertNotIn("<script", out)
        self.assertNotIn("onclick", out)

    def test_fail_closed_without_preview_only(self):
        for bad in (None, [], {}, view(preview_only=False), view(preview_only="yes")):
            out = render_console_html(bad)
            self.assertIn("unavailable", out)
            self.assertNotIn("reporting_preview", out)

    def test_escapes_html_everywhere(self):
        out = render_console_html(view(title="<img src=x onerror=alert(1)>"))
        self.assertNotIn("<img", out)
        self.assertIn("&lt;img", out)

    def test_forged_rows_dropped_and_duplicates(self):
        rows = view()["endpoints"] + [
            {"name": 'x"><script>', "capability": "use_pos", "state": "runnable"},
            {"name": "reporting_preview", "capability": "view_reports",
             "state": "runnable"},
            {"name": "ok_name", "capability": "bad cap!", "state": "runnable"},
            "junk",
        ]
        out = render_console_html(view(endpoints=rows))
        self.assertEqual(out.count('data-endpoint="reporting_preview"'), 1)
        self.assertNotIn("<script", out)
        self.assertNotIn("ok_name", out)

    def test_unknown_state_renders_disabled(self):
        rows = [{"name": "sales_preview", "issue": 43, "capability": "manage_orders",
                 "state": "enabled", "reason": "whatever", "reason_label": "Nope"}]
        out = render_console_html(view(endpoints=rows))
        self.assertIn('data-state="disabled"', out)
        self.assertIn('data-reason="not_configured"', out)
        self.assertIn(" disabled", out)

    def test_rtl_arabic_identifiers_ltr(self):
        out = render_console_html(view(locale="ar", dir="rtl", title="وحدة المعاينة"))
        self.assertIn('lang="ar" dir="rtl"', out)
        self.assertIn('<bdi dir="ltr">reporting_preview</bdi>', out)

    def test_bad_locale_and_dir_fall_back(self):
        out = render_console_html(view(locale="fr", dir="sideways"))
        self.assertIn('lang="en" dir="ltr"', out)

    def test_persistence_counts_only(self):
        out = render_console_html(view())
        self.assertIn('data-state="ready"', out)
        self.assertIn('data-count="stored">3<', out)
        self.assertNotIn("never-echo", out)

    def test_persistence_forged_state_unknown(self):
        out = render_console_html(view(
            persistence={"state": "hacked", "label": "L", "stored": -1}))
        self.assertIn('data-state="unknown"', out)
        self.assertNotIn("data-count", out)

    def test_result_redacts_secrets_and_nesting(self):
        out = render_result_html({"ok": True, "stored": 2, "api_key": "shh",
                                   "payload": {"a": 1}, "note": "<b>x</b>"})
        self.assertIn('data-ok="true"', out)
        self.assertNotIn("shh", out)
        self.assertNotIn("api_key", out)
        self.assertIn("[1]", out)
        self.assertIn("&lt;b&gt;", out)

    def test_result_fail_closed(self):
        self.assertIn('role="status"', render_result_html(None))
        self.assertIn('data-ok="false"', render_result_html({"ok": "yes"}))


if __name__ == "__main__":
    unittest.main()
