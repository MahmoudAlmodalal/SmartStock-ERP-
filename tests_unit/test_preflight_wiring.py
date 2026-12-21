import unittest

from smartstock.preflight_wiring import DeploymentPreflight, PreflightError


def config(**over):
    cfg = {
        "smartstock_preflight": {
            "enabled": True,
            "required_sections": ["smartstock_host_main",
                                  "smartstock_process_runner"],
        },
        "smartstock_host_main": {"enabled": True},
        "smartstock_process_runner": {"enabled": True},
    }
    cfg.update(over)
    return cfg


class FakeHostMain:
    def __init__(self, code=0):
        self.code = code
        self.calls = []

    def main(self, argv):
        self.calls.append(list(argv))
        if isinstance(self.code, Exception):
            raise self.code
        return self.code


class PreflightTests(unittest.TestCase):
    def test_ready(self):
        r = DeploymentPreflight(lambda: config()).check()
        self.assertTrue(r["ready"])
        self.assertEqual(r["required_count"], 2)
        self.assertTrue(r["human_acceptance_required"])

    def test_missing_section_not_ready(self):
        cfg = config()
        del cfg["smartstock_process_runner"]
        r = DeploymentPreflight(lambda: cfg).check()
        self.assertFalse(r["ready"])
        self.assertEqual(r["missing"], ["smartstock_process_runner"])

    def test_disabled_and_truthy_not_ready(self):
        for bad in ({"enabled": False}, {"enabled": 1}, {}, "yes"):
            r = DeploymentPreflight(
                lambda b=bad: config(smartstock_host_main=b)).check()
            self.assertFalse(r["ready"])
            self.assertEqual(r["disabled"], ["smartstock_host_main"])

    def test_flag_section(self):
        cfg = config()
        cfg["smartstock_preflight"]["required_sections"] = [
            "smartstock_e2e_enabled"]
        cfg["smartstock_e2e_enabled"] = True
        self.assertTrue(DeploymentPreflight(lambda: cfg).check()["ready"])
        cfg["smartstock_e2e_enabled"] = 1
        r = DeploymentPreflight(lambda: cfg).check()
        self.assertFalse(r["ready"])
        self.assertEqual(r["disabled"], ["smartstock_e2e_enabled"])

    def test_not_configured_fail_closed(self):
        for bad in ({}, {"smartstock_preflight": {"enabled": False}},
                    {"smartstock_preflight": {"enabled": 1}}, None, []):
            with self.assertRaises(PreflightError):
                DeploymentPreflight(lambda b=bad: b).check()

    def test_required_sections_validated(self):
        for req in ([], ["smartstock_nope"], ["smartstock_host_main"] * 2,
                    "smartstock_host_main", [1], None):
            cfg = config()
            cfg["smartstock_preflight"]["required_sections"] = req
            with self.assertRaises(PreflightError):
                DeploymentPreflight(lambda c=cfg: c).check()

    def test_unknown_keys_refused_and_forbid_unknown(self):
        cfg = config()
        cfg["smartstock_preflight"]["extra"] = 1
        with self.assertRaises(PreflightError):
            DeploymentPreflight(lambda: cfg).check()
        cfg = config(smartstock_mystery={"enabled": True})
        cfg["smartstock_preflight"]["forbid_unknown_sections"] = True
        r = DeploymentPreflight(lambda: cfg).check()
        self.assertFalse(r["ready"])
        self.assertEqual(r["unknown"], ["smartstock_mystery"])
        cfg["smartstock_preflight"]["forbid_unknown_sections"] = "yes"
        with self.assertRaises(PreflightError):
            DeploymentPreflight(lambda: cfg).check()

    def test_loader_failure_generic(self):
        def boom():
            raise RuntimeError("/secret/path value")
        p = DeploymentPreflight(boom)
        with self.assertRaises(PreflightError) as ctx:
            p.check()
        self.assertNotIn("secret", str(ctx.exception))
        self.assertEqual(p.status()["counts"]["loader_failures"], 1)

    def test_delegate_check_only(self):
        host = FakeHostMain(0)
        r = DeploymentPreflight(lambda: config(), host).check()
        self.assertTrue(r["ready"])
        self.assertTrue(r["delegate_checked"])
        self.assertEqual(host.calls, [["--check"]])

    def test_delegate_failure_not_ready_and_skipped_when_not_ready(self):
        for code in (1, True, RuntimeError("x")):
            r = DeploymentPreflight(lambda: config(), FakeHostMain(code)).check()
            self.assertFalse(r["ready"])
        host = FakeHostMain(0)
        cfg = config()
        del cfg["smartstock_host_main"]
        r = DeploymentPreflight(lambda: cfg, host).check()
        self.assertFalse(r["delegate_checked"])
        self.assertEqual(host.calls, [])

    def test_constructor_and_status(self):
        with self.assertRaises(PreflightError):
            DeploymentPreflight(None)
        with self.assertRaises(PreflightError):
            DeploymentPreflight(lambda: config(), object())
        p = DeploymentPreflight(lambda: config())
        p.check()
        s = p.status()
        self.assertEqual(s["counts"]["ready"], 1)
        self.assertGreater(s["known_section_count"], 10)
        self.assertTrue(s["human_acceptance_required"])


if __name__ == "__main__":
    unittest.main()
