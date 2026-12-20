"""Unit tests for smartstock.lifecycle_wiring (#35)."""

from __future__ import annotations

import unittest

from smartstock.lifecycle_wiring import HostLifecycle


def _config(**lifecycle):
    section = {"enabled": True}
    section.update(lifecycle)
    return {
        "smartstock_lifecycle": section,
        "smartstock_host_composition": {"enabled": True},
        "smartstock_shutdown": {"enabled": True,
                                "drain_timeout_seconds": 5},
    }


class _FakeComposition:
    def __init__(self, fail_first=False):
        self.calls = 0
        self.fail_first = fail_first

    def install(self, app, config, handlers, **kwargs):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            return {"ok": False, "error": "composition_failed",
                    "status": 503}
        return {"ok": True}


class _FakeShutdown:
    def __init__(self, config, steps, in_flight=None):
        self.config = config
        self.steps = steps
        self.registered = None
        self.shutdown_calls = 0
        self.fail_shutdown_first = False

    def register(self, register_shutdown):
        register_shutdown(self.shutdown)
        self.registered = True
        return {"ok": True}

    def shutdown(self):
        self.shutdown_calls += 1
        if self.fail_shutdown_first and self.shutdown_calls == 1:
            return {"ok": False, "error": "shutdown_step_failed",
                    "status": 503}
        return {"ok": True}


def _lifecycle(composition=None):
    made = {}

    def factory(config, steps, in_flight=None):
        made["binding"] = _FakeShutdown(config, steps, in_flight)
        return made["binding"]

    return HostLifecycle(composition=composition or _FakeComposition(),
                         shutdown_factory=factory), made


def _start(lifecycle, app, config=None, **overrides):
    kwargs = {"router": object(), "scheduler": object(),
              "register_shutdown": lambda fn: None,
              "stop_steps": {"scheduler": lambda: {"ok": True}}}
    kwargs.update(overrides)
    return lifecycle.start(app, config or _config(), {}, **kwargs)


class LifecycleWiringTests(unittest.TestCase):
    def test_start_installs_then_registers_shutdown(self):
        lifecycle, made = _lifecycle()
        result = _start(lifecycle, object())
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"], "running")
        self.assertTrue(result["composition_installed"])
        self.assertTrue(result["shutdown_registered"])
        self.assertTrue(made["binding"].registered)

    def test_not_configured_installs_nothing(self):
        composition = _FakeComposition()
        lifecycle, _ = _lifecycle(composition)
        result = _start(lifecycle, object(),
                        config={"smartstock_host_composition":
                                {"enabled": True}})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "lifecycle_not_configured")
        self.assertEqual(composition.calls, 0)

    def test_invalid_shutdown_preflight_installs_nothing(self):
        composition = _FakeComposition()
        lifecycle, _ = _lifecycle(composition)
        config = _config()
        config["smartstock_shutdown"]["drain_timeout_seconds"] = 9999
        result = _start(lifecycle, object(), config=config)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"],
                         "lifecycle_shutdown_not_configured")
        self.assertEqual(composition.calls, 0)

    def test_invalid_opt_out_value_refused(self):
        lifecycle, _ = _lifecycle()
        result = _start(lifecycle, object(),
                        config=_config(shutdown="yes"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "lifecycle_not_configured")

    def test_shutdown_opt_out_starts_and_stop_is_disclosed_noop(self):
        lifecycle, made = _lifecycle()
        result = _start(lifecycle, object(),
                        config=_config(shutdown=False),
                        register_shutdown=None, stop_steps=None)
        self.assertTrue(result["ok"])
        self.assertFalse(result["shutdown_registered"])
        self.assertNotIn("binding", made)
        stopped = lifecycle.stop()
        self.assertTrue(stopped["ok"])
        self.assertTrue(stopped["shutdown_opted_out"])
        self.assertEqual(stopped["state"], "stopped")

    def test_failed_composition_resumes_same_host_only(self):
        composition = _FakeComposition(fail_first=True)
        lifecycle, _ = _lifecycle(composition)
        app, router, scheduler = object(), object(), object()
        first = _start(lifecycle, app, router=router,
                       scheduler=scheduler)
        self.assertFalse(first["ok"])
        self.assertEqual(first["failed_step"], "composition")
        changed = _start(lifecycle, object(), router=router,
                         scheduler=scheduler)
        self.assertEqual(changed["error"], "lifecycle_host_changed")
        self.assertEqual(changed["status"], 409)
        retry = _start(lifecycle, app, router=router,
                       scheduler=scheduler)
        self.assertTrue(retry["ok"])
        self.assertEqual(retry["state"], "running")

    def test_stop_exactly_once_and_no_restart(self):
        lifecycle, made = _lifecycle()
        app = object()
        router, scheduler = object(), object()
        _start(lifecycle, app, router=router, scheduler=scheduler)
        stopped = lifecycle.stop()
        self.assertTrue(stopped["ok"])
        self.assertEqual(made["binding"].shutdown_calls, 1)
        again = lifecycle.stop()
        self.assertTrue(again["already_stopped"])
        self.assertEqual(made["binding"].shutdown_calls, 1)
        restart = _start(lifecycle, app, router=router,
                         scheduler=scheduler)
        self.assertFalse(restart["ok"])
        self.assertEqual(restart["error"], "lifecycle_already_stopped")

    def test_failed_stop_stays_stopping_and_retries(self):
        lifecycle, made = _lifecycle()
        _start(lifecycle, object())
        made["binding"].fail_shutdown_first = True
        first = lifecycle.stop()
        self.assertFalse(first["ok"])
        self.assertEqual(first["state"], "stopping")
        retry = lifecycle.stop()
        self.assertTrue(retry["ok"])
        self.assertEqual(retry["state"], "stopped")

    def test_stop_before_start_refused(self):
        lifecycle, _ = _lifecycle()
        result = lifecycle.stop()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "lifecycle_not_started")
        self.assertEqual(result["status"], 409)


if __name__ == "__main__":
    unittest.main()
