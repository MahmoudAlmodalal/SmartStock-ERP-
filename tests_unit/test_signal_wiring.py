"""Isolated tests for smartstock.signal_wiring (#35)."""

import signal
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from smartstock.signal_wiring import SignalBinding, SignalWiringError


class FakeLifecycle:
    def __init__(self, fail_first=False):
        self.stop_calls = 0
        self._fail_first = fail_first

    def stop(self):
        self.stop_calls += 1
        if self._fail_first and self.stop_calls == 1:
            raise RuntimeError("boom /secret/path")


class FakeRegistrar:
    def __init__(self, fail_on_call=None):
        self.handlers = {}
        self.calls = []
        self._fail_on_call = fail_on_call

    def __call__(self, signum, handler):
        self.calls.append(signum)
        if self._fail_on_call == len(self.calls):
            raise ValueError("not main thread")
        previous = self.handlers.get(signum, f"prev-{signum}")
        self.handlers[signum] = handler
        return previous


def config(section):
    return lambda: {"smartstock_signal_handling": section}


ENABLED = {"enabled": True}


class SignalWiringTests(unittest.TestCase):
    def make(self, section=ENABLED, lifecycle=None, registrar=None):
        return SignalBinding(
            config(section),
            lifecycle or FakeLifecycle(),
            registrar=registrar or FakeRegistrar(),
        )

    def test_install_registers_term_and_int_by_default(self):
        registrar = FakeRegistrar()
        binding = self.make(registrar=registrar)
        status = binding.install()
        self.assertEqual(status["state"], "installed")
        self.assertEqual(status["signals"], ["SIGTERM", "SIGINT"])
        self.assertEqual(set(registrar.handlers), {signal.SIGTERM, signal.SIGINT})

    def test_fail_closed_when_not_enabled_exactly(self):
        for section in ({}, {"enabled": 1}, {"enabled": "true"}, {"enabled": False}):
            registrar = FakeRegistrar()
            with self.assertRaises(SignalWiringError) as ctx:
                self.make(section, registrar=registrar).install()
            self.assertEqual(ctx.exception.status, 503)
            self.assertEqual(registrar.calls, [])

    def test_invalid_signal_config_refused(self):
        for section in (
            {"enabled": True, "signals": []},
            {"enabled": True, "signals": ["SIGHUP"]},
            {"enabled": True, "signals": ["SIGTERM", "SIGTERM"]},
            {"enabled": True, "signals": "SIGTERM"},
            {"enabled": True, "unknown": 1},
        ):
            with self.assertRaises(SignalWiringError):
                self.make(section).install()

    def test_configured_subset_only(self):
        registrar = FakeRegistrar()
        self.make({"enabled": True, "signals": ["SIGTERM"]}, registrar=registrar).install()
        self.assertEqual(set(registrar.handlers), {signal.SIGTERM})

    def test_signal_stops_lifecycle_exactly_once(self):
        lifecycle, registrar = FakeLifecycle(), FakeRegistrar()
        binding = self.make(lifecycle=lifecycle, registrar=registrar)
        binding.install()
        handler = registrar.handlers[signal.SIGTERM]
        handler(signal.SIGTERM, None)
        handler(signal.SIGINT, None)  # repeat while stopped: counted, ignored
        self.assertEqual(lifecycle.stop_calls, 1)
        status = binding.status()
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(status["counts"]["signals_ignored"], 1)

    def test_failed_stop_is_generic_and_retryable_by_next_signal(self):
        lifecycle, registrar = FakeLifecycle(fail_first=True), FakeRegistrar()
        binding = self.make(lifecycle=lifecycle, registrar=registrar)
        binding.install()
        handler = registrar.handlers[signal.SIGTERM]
        handler(signal.SIGTERM, None)  # must not raise / leak
        self.assertEqual(binding.status()["state"], "installed")
        handler(signal.SIGTERM, None)
        self.assertEqual(lifecycle.stop_calls, 2)
        self.assertEqual(binding.status()["counts"]["stop_failures"], 1)

    def test_partial_registration_rolls_back_and_not_latched(self):
        registrar = FakeRegistrar(fail_on_call=2)
        binding = self.make(registrar=registrar)
        with self.assertRaises(SignalWiringError) as ctx:
            binding.install()
        self.assertEqual(ctx.exception.status, 503)
        # SIGTERM restored to its previous handler.
        self.assertEqual(registrar.handlers[signal.SIGTERM], f"prev-{signal.SIGTERM}")
        self.assertEqual(binding.status()["state"], "not_installed")
        registrar._fail_on_call = None
        self.assertEqual(binding.install()["state"], "installed")

    def test_exactly_once_and_conflicting_lifecycle_refused(self):
        lifecycle, registrar = FakeLifecycle(), FakeRegistrar()
        binding = self.make(lifecycle=lifecycle, registrar=registrar)
        binding.install()
        calls = len(registrar.calls)
        binding.install()  # same lifecycle resume: no re-register
        binding.install(lifecycle)
        self.assertEqual(len(registrar.calls), calls)
        with self.assertRaises(SignalWiringError) as ctx:
            binding.install(FakeLifecycle())
        self.assertEqual(ctx.exception.status, 409)

    def test_uninstall_restores_previous_exactly_once(self):
        registrar = FakeRegistrar()
        binding = self.make(registrar=registrar)
        with self.assertRaises(SignalWiringError):
            binding.uninstall()
        binding.install()
        self.assertEqual(binding.uninstall()["state"], "uninstalled")
        self.assertEqual(registrar.handlers[signal.SIGTERM], f"prev-{signal.SIGTERM}")
        calls = len(registrar.calls)
        binding.uninstall()
        self.assertEqual(len(registrar.calls), calls)
        with self.assertRaises(SignalWiringError):
            binding.install()

    def test_invalid_lifecycle_and_status_counts_only(self):
        with self.assertRaises(SignalWiringError):
            SignalBinding(config(ENABLED), object(), registrar=FakeRegistrar())
        status = self.make().install()
        self.assertTrue(status["human_acceptance_required"])
        self.assertNotIn("config", str(status).lower())


if __name__ == "__main__":
    unittest.main()
