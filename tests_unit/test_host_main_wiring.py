import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.host_main_wiring import HostMain, HostMainError

CONFIG = {"smartstock_host_main": {"enabled": True}}


class FakeRunner:
    def __init__(self, code=0, exc=False):
        self.code, self.exc, self.calls = code, exc, []

    def run(self, app, handlers, serve=None):
        self.calls.append((app, handlers, serve))
        if self.exc:
            raise RuntimeError("secret path /etc/x")
        return self.code


def make(config=CONFIG, runner=None, serve=None, **over):
    runner = runner if runner is not None else FakeRunner()
    kw = dict(config_loader=lambda: config, app_factory=lambda: object(),
              handlers_factory=lambda: {}, runner_factory=lambda: runner,
              serve=serve)
    kw.update(over)
    return HostMain(**kw), runner


class HostMainTests(unittest.TestCase):
    def test_check_validates_without_running(self):
        hm, runner = make()
        self.assertEqual(hm.main(["--check"]), 0)
        self.assertEqual(runner.calls, [])
        self.assertEqual(hm.status()["counts"]["checks"], 1)
        self.assertTrue(hm.status()["human_acceptance_required"])

    def test_run_delegates_and_returns_code(self):
        hm, runner = make(runner=FakeRunner(code=7))
        self.assertEqual(hm.main(["--run"]), 7)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(hm.status()["counts"]["exit_code"], 7)

    def test_run_passes_serve(self):
        serve = lambda: 0
        hm, runner = make(serve=serve)
        hm.main(["--run"])
        self.assertIs(runner.calls[0][2], serve)

    def test_argv_refused(self):
        hm, _ = make()
        for bad in ([], ["--run", "--check"], ["--config=/etc/x"], "--run", [1], None):
            with self.assertRaises(HostMainError):
                hm.main(bad)
        self.assertEqual(hm.status()["counts"]["argv_refused"], 6)

    def test_config_fail_closed(self):
        for cfg in ({}, {"smartstock_host_main": {"enabled": 1}},
                    {"smartstock_host_main": {"enabled": True, "x": 1}},
                    {"smartstock_host_main": {"enabled": True, "allow_check": 1}}):
            hm, _ = make(config=cfg)
            with self.assertRaises(HostMainError):
                hm.main(["--check"])

    def test_check_disabled(self):
        hm, _ = make(config={"smartstock_host_main": {"enabled": True, "allow_check": False}})
        with self.assertRaises(HostMainError) as ctx:
            hm.main(["--check"])
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(hm.main(["--run"]), 0)

    def test_loader_and_factory_failures_generic(self):
        def boom():
            raise RuntimeError("secret")
        hm, _ = make(config_loader=boom)
        with self.assertRaises(HostMainError) as ctx:
            hm.main(["--check"])
        self.assertNotIn("secret", str(ctx.exception))
        hm, _ = make(app_factory=boom)
        with self.assertRaises(HostMainError):
            hm.main(["--run"])
        self.assertEqual(hm.status()["state"], "finished")

    def test_runner_failure_and_bad_code_map_to_1(self):
        hm, _ = make(runner=FakeRunner(exc=True))
        self.assertEqual(hm.main(["--run"]), 1)
        for code in (True, -1, 256, "0", None):
            hm, _ = make(runner=FakeRunner(code=code))
            self.assertEqual(hm.main(["--run"]), 1)

    def test_run_exactly_once_check_repeatable(self):
        hm, _ = make()
        hm.main(["--check"]); hm.main(["--check"])
        self.assertEqual(hm.main(["--run"]), 0)
        with self.assertRaises(HostMainError) as ctx:
            hm.main(["--run"])
        self.assertEqual(ctx.exception.status, 409)

    def test_invalid_factories_refused_at_construction(self):
        with self.assertRaises(HostMainError):
            make(config_loader=None)
        with self.assertRaises(HostMainError):
            make(serve=1)


if __name__ == "__main__":
    unittest.main()
