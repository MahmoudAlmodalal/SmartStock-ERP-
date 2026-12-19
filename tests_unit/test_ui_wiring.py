"""UI preview-console view model + Frappe binding (#35)."""

import sys
import types
import unittest

from smartstock import api_wiring, ui_wiring

ALL_BOUND = {"bound": [{"name": e.name} for e in api_wiring.ENDPOINTS],
             "unbound": [], "bound_count": len(api_wiring.ENDPOINTS),
             "unbound_count": 0, "preview_only": True}
ALL_CAPS = sorted({e.capability for e in api_wiring.ENDPOINTS})


def by_name(view):
    return {e["name"]: e for e in view["endpoints"]}


class ConsoleViewTests(unittest.TestCase):
    def test_all_bound_and_capable_is_runnable(self):
        view = ui_wiring.console_view(capabilities=ALL_CAPS,
                                      registry_status=ALL_BOUND)
        self.assertTrue(view["ok"] and view["preview_only"])
        self.assertEqual(view["counts"],
                         {"total": 21, "runnable": 21, "disabled": 0})
        self.assertEqual(view["dir"], "ltr")

    def test_missing_capability_disables_with_reason(self):
        view = ui_wiring.console_view(capabilities=["manage_orders"],
                                      registry_status=ALL_BOUND)
        rows = by_name(view)
        self.assertEqual(rows["pos.checkout_preview"]["state"], "runnable")
        self.assertEqual(rows["receiving.putaway_preview"]["reason"],
                         "missing_capability")

    def test_unbound_endpoint_is_not_configured(self):
        bound = {"bound": [{"name": "pos.checkout_preview"}]}
        view = ui_wiring.console_view(capabilities=ALL_CAPS,
                                      registry_status=bound)
        rows = by_name(view)
        self.assertEqual(rows["pos.checkout_preview"]["state"], "runnable")
        self.assertEqual(rows["sales.intake_preview"]["reason"],
                         "not_configured")

    def test_unknown_registry_status_disables_everything(self):
        for bad in (None, {}, {"bound": "pos"}, {"bound": [42]}):
            view = ui_wiring.console_view(capabilities=ALL_CAPS,
                                          registry_status=bad)
            self.assertEqual(view["counts"]["runnable"], 0)

    def test_no_capabilities_disables_everything(self):
        view = ui_wiring.console_view(capabilities=None,
                                      registry_status=ALL_BOUND)
        self.assertEqual(view["counts"]["runnable"], 0)
        self.assertTrue(all(e["reason"] == "missing_capability"
                            for e in view["endpoints"]))

    def test_unknown_and_duplicate_catalogue_rows_dropped(self):
        catalogue = [{"name": "pos.checkout_preview"},
                     {"name": "pos.checkout_preview"},
                     {"name": "evil.endpoint"}, "junk", {"name": 7}]
        view = ui_wiring.console_view(capabilities=ALL_CAPS,
                                      registry_status=ALL_BOUND,
                                      catalogue=catalogue)
        self.assertEqual([e["name"] for e in view["endpoints"]],
                         ["pos.checkout_preview"])

    def test_catalogue_row_cannot_forge_capability(self):
        catalogue = [{"name": "receiving.putaway_preview",
                      "capability": "manage_orders", "issue": 999}]
        view = ui_wiring.console_view(capabilities=["manage_orders"],
                                      registry_status=ALL_BOUND,
                                      catalogue=catalogue)
        row = view["endpoints"][0]
        self.assertEqual((row["capability"], row["issue"]),
                         ("receive_stock", 40))
        self.assertEqual(row["reason"], "missing_capability")

    def test_idempotency_label_only_when_required(self):
        rows = by_name(ui_wiring.console_view(capabilities=ALL_CAPS,
                                              registry_status=ALL_BOUND))
        self.assertIsNotNone(
            rows["pos.checkout_preview"]["idempotency_label"])
        self.assertIsNone(rows["reporting.report_preview"]
                          ["idempotency_label"])

    def test_arabic_locale_is_rtl_with_ltr_identifiers(self):
        view = ui_wiring.console_view(capabilities=ALL_CAPS,
                                      registry_status=ALL_BOUND,
                                      locale="ar-EG")
        self.assertEqual((view["locale"], view["dir"]), ("ar", "rtl"))
        self.assertTrue(all(e["identifier_dir"] == "ltr"
                            for e in view["endpoints"]))

    def test_german_and_unknown_locale_fallback(self):
        de = ui_wiring.console_view(registry_status=ALL_BOUND, locale="de_DE")
        self.assertEqual((de["locale"], de["dir"]), ("de", "ltr"))
        xx = ui_wiring.console_view(registry_status=ALL_BOUND, locale="xx")
        self.assertEqual(xx["locale"], "en")
        self.assertEqual(ui_wiring.normalize_locale(None), "en")

    def test_persistence_states_and_counts_only(self):
        cases = [
            ({"persistence": "disabled"}, "disabled"),
            ({"ok": True, "stored": 3, "capacity": 100}, "ready"),
            ({"ok": False}, "unavailable"),
            (None, "unknown"), ({"ok": "yes"}, "unknown"),
        ]
        for persistence, state in cases:
            view = ui_wiring.console_view(registry_status=ALL_BOUND,
                                          persistence=persistence)
            self.assertEqual(view["persistence"]["state"], state)
        view = ui_wiring.console_view(
            registry_status=ALL_BOUND,
            persistence={"ok": True, "stored": 3, "secret_token": "x",
                         "actor": "ops@example.com", "expired": -1})
        self.assertEqual(view["persistence"]["stored"], 3)
        self.assertNotIn("secret_token", view["persistence"])
        self.assertNotIn("actor", view["persistence"])
        self.assertNotIn("expired", view["persistence"])


def load_preview(conf, user="ops@example.com"):
    frappe = types.ModuleType("frappe")
    frappe.conf = conf
    frappe.session = types.SimpleNamespace(user=user)
    frappe.response = {}
    frappe.cache = None
    frappe.whitelist = lambda methods=None: (lambda fn: fn)
    registry = types.ModuleType("smartstock.handler_registry")
    registry.build_handlers = lambda config_provider=None: {}
    registry.registry_status = lambda: ALL_BOUND
    sys.modules["frappe"] = frappe
    sys.modules["smartstock.handler_registry"] = registry
    sys.modules.pop("smartstock.api.preview", None)
    import smartstock.api as api_pkg
    if hasattr(api_pkg, "preview"):
        delattr(api_pkg, "preview")
    from smartstock.api import preview
    return frappe, preview


CONF = {"smartstock_preview_capabilities":
        {"ops@example.com": ["manage_orders"]},
        "smartstock_preview_locale": "ar"}


class PreviewConsoleBindingTests(unittest.TestCase):
    def test_console_view_for_authenticated_user(self):
        frappe, preview = load_preview(dict(CONF))
        view = preview.preview_console()
        self.assertEqual(frappe.response["http_status_code"], 200)
        self.assertEqual((view["locale"], view["dir"]), ("ar", "rtl"))
        self.assertEqual(view["persistence"]["state"], "disabled")
        rows = by_name(view)
        self.assertEqual(rows["pos.checkout_preview"]["state"], "runnable")
        self.assertEqual(rows["receiving.putaway_preview"]["reason"],
                         "missing_capability")

    def test_guest_is_refused(self):
        frappe, preview = load_preview(dict(CONF), user="Guest")
        view = preview.preview_console()
        self.assertEqual(frappe.response["http_status_code"], 401)
        self.assertFalse(view["ok"])


if __name__ == "__main__":
    unittest.main()
