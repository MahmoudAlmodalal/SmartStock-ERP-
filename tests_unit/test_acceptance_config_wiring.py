import copy
import unittest

from smartstock.acceptance_bootstrap_wiring import (
    _REQUIRED_SECTIONS as BOOTSTRAP_SECTIONS,
)
from smartstock.acceptance_config_wiring import (
    REQUIRED_SECTIONS,
    AcceptanceConfigCheck,
    AcceptanceConfigError,
    acceptance_config_template,
    merge_acceptance_template,
    validate_acceptance_config,
)


class TemplateTest(unittest.TestCase):
    def test_sections_match_bootstrap_preflight(self):
        self.assertEqual(REQUIRED_SECTIONS, BOOTSTRAP_SECTIONS)

    def test_template_is_exactly_required_enabled(self):
        template = acceptance_config_template()
        self.assertEqual(set(template), set(REQUIRED_SECTIONS))
        for value in template.values():
            self.assertEqual(value, {"enabled": True})
        self.assertTrue(validate_acceptance_config(template)["ok"])

    def test_template_is_fresh_copy(self):
        first = acceptance_config_template()
        first["smartstock_health"]["enabled"] = False
        self.assertTrue(
            acceptance_config_template()["smartstock_health"]["enabled"]
        )


class ValidateTest(unittest.TestCase):
    def test_missing_and_malformed_named_values_never_copied(self):
        config = acceptance_config_template()
        del config["smartstock_health"]
        config["smartstock_acceptance_hooks"] = {
            "enabled": True, "secret": "do-not-leak",
        }
        config["smartstock_acceptance_install"] = {"enabled": "yes"}
        result = validate_acceptance_config(config)
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], ["smartstock_health"])
        self.assertEqual(
            result["malformed"],
            ["smartstock_acceptance_install",
             "smartstock_acceptance_hooks"],
        )
        self.assertNotIn("do-not-leak", repr(result))
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])

    def test_disabled_and_non_mapping_sections_malformed(self):
        config = acceptance_config_template()
        config["smartstock_health"] = {"enabled": False}
        config["smartstock_acceptance_health"] = True
        result = validate_acceptance_config(config)
        self.assertEqual(
            result["malformed"],
            ["smartstock_acceptance_health", "smartstock_health"],
        )

    def test_non_mapping_config_refused_generically(self):
        for bad in (None, [], "enabled", 1):
            result = validate_acceptance_config(bad)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "acceptance_config_invalid")
            self.assertEqual(result["missing"], list(REQUIRED_SECTIONS))

    def test_extra_unrelated_sections_ignored(self):
        config = acceptance_config_template()
        config["unrelated"] = {"anything": 1}
        self.assertTrue(validate_acceptance_config(config)["ok"])


class MergeTest(unittest.TestCase):
    def test_merge_fills_missing_preserves_others_no_mutation(self):
        existing = {"unrelated": {"nested": [1, 2]},
                    "smartstock_health": {"enabled": True}}
        snapshot = copy.deepcopy(existing)
        merged = merge_acceptance_template(existing)
        self.assertEqual(existing, snapshot)
        self.assertEqual(merged["unrelated"], {"nested": [1, 2]})
        self.assertTrue(validate_acceptance_config(merged)["ok"])
        merged["unrelated"]["nested"].append(3)
        self.assertEqual(existing, snapshot)

    def test_merge_refuses_conflicting_existing_section(self):
        existing = {"smartstock_health": {"enabled": False}}
        with self.assertRaises(AcceptanceConfigError) as ctx:
            merge_acceptance_template(existing)
        self.assertEqual(ctx.exception.code, "acceptance_config_conflict")
        self.assertEqual(ctx.exception.sections, ("smartstock_health",))
        self.assertEqual(existing, {"smartstock_health": {"enabled": False}})

    def test_merge_non_mapping_refused(self):
        with self.assertRaises(AcceptanceConfigError):
            merge_acceptance_template(None)


class CheckTest(unittest.TestCase):
    def test_check_with_callable_and_load_object(self):
        check = AcceptanceConfigCheck(acceptance_config_template)
        self.assertTrue(check.check()["ok"])

        class Loader:
            def load(self):
                return {}

        check2 = AcceptanceConfigCheck(Loader())
        result = check2.check()
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], list(REQUIRED_SECTIONS))
        status = check2.status()
        self.assertEqual(
            (status["checks"], status["ok_checks"],
             status["failed_checks"], status["last_ok"]),
            (1, 0, 1, False),
        )
        self.assertFalse(status["launch_authorised"])

    def test_loader_failure_coded_never_raw(self):
        def boom():
            raise RuntimeError("secret path /etc/passwd")

        check = AcceptanceConfigCheck(boom)
        with self.assertRaises(AcceptanceConfigError) as ctx:
            check.check()
        self.assertEqual(
            ctx.exception.code, "acceptance_config_unavailable")
        self.assertNotIn("secret", str(ctx.exception))
        self.assertEqual(check.status()["failed_checks"], 1)

    def test_unconfigured_loader_refused(self):
        with self.assertRaises(AcceptanceConfigError):
            AcceptanceConfigCheck(None)
        with self.assertRaises(AcceptanceConfigError):
            AcceptanceConfigCheck(object())


if __name__ == "__main__":
    unittest.main()
