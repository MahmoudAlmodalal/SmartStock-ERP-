import unittest

from smartstock.acceptance_host_main_wiring import AcceptanceHostMain
from smartstock.acceptance_signal_wiring import (
    AcceptanceSignalBinding,
    AcceptanceSignalError,
    build_acceptance_signal_binding,
)

ENABLED = {"smartstock_acceptance_signals": {"enabled": True}}


class FakeHostMain:
    def __init__(self, fail_stops=0):
        self.stops = 0
        self.fail_stops = fail_stops

    def stop(self):
        self.stops += 1
        if self.fail_stops:
            self.fail_stops -= 1
            raise RuntimeError("secret detail")
        return {"state": "stopped"}

    def status(self):
        return {"state": "started", "launch_authorised": False}


class FakeRegistrar:
    def __init__(self, fail_on=None, no_unregister_on=None,
                 fail_unregister_once=False):
        self.registered = {}
        self.order = []
        self.unregistered = []
        self.fail_on = fail_on
        self.no_unregister_on = no_unregister_on
        self.fail_unregister_once = fail_unregister_once

    def register(self, name, handler):
        if name == self.fail_on:
            raise RuntimeError("secret detail")
        self.registered[name] = handler
        self.order.append(name)
        if name == self.no_unregister_on:
            return None

        def unregister(name=name):
            if self.fail_unregister_once:
                self.fail_unregister_once = False
                raise RuntimeError("secret detail")
            self.unregistered.append(name)
            self.registered.pop(name, None)

        return unregister


_DEFAULT = object()


def binding(host=None, registrar=None, config=_DEFAULT):
    host = host or FakeHostMain()
    registrar = registrar or FakeRegistrar()
    config = ENABLED if config is _DEFAULT else config
    return (
        AcceptanceSignalBinding(
            host, registrar.register, lambda: config),
        host, registrar,
    )


class AcceptanceSignalTests(unittest.TestCase):
    def test_construction_calls_nothing(self):
        calls = []
        host = FakeHostMain()
        AcceptanceSignalBinding(
            host,
            lambda *a: calls.append(a),
            lambda: calls.append("config") or ENABLED,
        )
        self.assertEqual(calls, [])
        self.assertEqual(host.stops, 0)

    def test_unusable_shapes_refused(self):
        for args in [
            (None, lambda *a: None, lambda: ENABLED),
            (FakeHostMain(), None, lambda: ENABLED),
            (FakeHostMain(), lambda *a: None, None),
        ]:
            with self.assertRaises(AcceptanceSignalError) as ctx:
                AcceptanceSignalBinding(*args)
            self.assertEqual(
                ctx.exception.code,
                "acceptance_signals_not_configured")

    def test_disabled_or_malformed_config_registers_nothing(self):
        for config in [
            {}, None, {"smartstock_acceptance_signals": {}},
            {"smartstock_acceptance_signals": {"enabled": False}},
            {"smartstock_acceptance_signals":
             {"enabled": True, "extra": 1}},
            {"smartstock_acceptance_signals": {"enabled": 1}},
        ]:
            b, host, reg = binding(config=config)
            with self.assertRaises(AcceptanceSignalError) as ctx:
                b.install()
            self.assertEqual(
                ctx.exception.code,
                "acceptance_signals_not_enabled")
            self.assertEqual(reg.registered, {})
            self.assertEqual(b.status()["state"], "not_installed")

    def test_install_registers_both_and_replays(self):
        b, host, reg = binding()
        status = b.install()
        self.assertEqual(reg.order, ["SIGTERM", "SIGINT"])
        self.assertEqual(status["registered_signals"],
                         ["SIGINT", "SIGTERM"])
        b.install()
        self.assertEqual(reg.order, ["SIGTERM", "SIGINT"])
        self.assertEqual(b.status()["install_replays"], 1)

    def test_second_registration_failure_rolls_back_first(self):
        reg = FakeRegistrar(fail_on="SIGINT")
        b, host, reg = binding(registrar=reg)
        with self.assertRaises(AcceptanceSignalError):
            b.install()
        self.assertEqual(reg.unregistered, ["SIGTERM"])
        self.assertEqual(reg.registered, {})
        self.assertEqual(b.status()["state"], "not_installed")
        reg.fail_on = None  # failed install is retryable
        b.install()
        self.assertEqual(b.status()["state"], "installed")

    def test_missing_unregister_rolls_back(self):
        reg = FakeRegistrar(no_unregister_on="SIGINT")
        b, host, reg = binding(registrar=reg)
        with self.assertRaises(AcceptanceSignalError):
            b.install()
        self.assertEqual(reg.unregistered, ["SIGTERM"])
        self.assertEqual(b.status()["state"], "not_installed")

    def test_first_signal_stops_once_further_counted(self):
        b, host, reg = binding()
        b.install()
        reg.registered["SIGTERM"](15, None)
        reg.registered["SIGINT"](2, None)
        b.handle_signal("SIGTERM")
        self.assertEqual(host.stops, 1)
        status = b.status()
        self.assertEqual(status["signals_received"], 3)
        self.assertEqual(status["stops"], 1)
        self.assertEqual(status["last_signal"], "SIGTERM")

    def test_failed_stop_retried_by_next_signal_never_raises(self):
        host = FakeHostMain(fail_stops=1)
        b, host, reg = binding(host=host)
        b.install()
        reg.registered["SIGTERM"]()  # must not raise
        self.assertEqual(b.status()["failed_stops"], 1)
        self.assertEqual(b.status()["stops"], 0)
        reg.registered["SIGINT"]()
        self.assertEqual(host.stops, 2)
        self.assertEqual(b.status()["stops"], 1)

    def test_unknown_and_pre_install_signals_ignored(self):
        b, host, reg = binding()
        b.handle_signal("SIGTERM")  # not installed yet
        b.install()
        b.handle_signal("SIGHUP")
        b.handle_signal(None)
        self.assertEqual(host.stops, 0)
        self.assertEqual(b.status()["unknown_signals"], 2)
        self.assertIsNone(b.status()["last_signal"])

    def test_uninstall_reverse_order_terminal_no_host_stop(self):
        b, host, reg = binding()
        b.uninstall()  # replay before install is a no-op
        b.install()
        b.uninstall()
        self.assertEqual(reg.unregistered, ["SIGINT", "SIGTERM"])
        self.assertEqual(host.stops, 0)
        b.uninstall()
        self.assertEqual(b.status()["uninstall_replays"], 2)
        with self.assertRaises(AcceptanceSignalError) as ctx:
            b.install()
        self.assertEqual(ctx.exception.code,
                         "acceptance_signals_uninstalled")

    def test_failed_unregister_stays_installed_and_retries(self):
        reg = FakeRegistrar(fail_unregister_once=True)
        b, host, reg = binding(registrar=reg)
        b.install()
        with self.assertRaises(AcceptanceSignalError):
            b.uninstall()
        self.assertEqual(b.status()["state"], "installed")
        b.uninstall()
        self.assertEqual(b.status()["state"], "uninstalled")
        self.assertEqual(sorted(reg.unregistered),
                         ["SIGINT", "SIGTERM"])

    def test_status_counts_only_never_authorises_launch(self):
        b, host, reg = binding()
        b.install()
        status = b.status()
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])
        self.assertNotIn("secret", repr(status))
        self.assertNotIn("enabled", repr(status))

    def test_build_helper_and_real_host_main(self):
        class FakeEnablement:
            def __init__(self):
                self.uninstalls = 0

            def check(self):
                return {"ok": True}

            def enable(self, router):
                return {"enabled": True}

            def uninstall(self):
                self.uninstalls += 1
                return {"uninstalled": True}

            def handle(self, method="GET", actor=None):
                return {"ok": True}

            def require_ready_for_rehearsal(self):
                return {"ready": True}

            def status(self):
                return {"state": "enabled"}

        enablement = FakeEnablement()

        class FakeCliHost:
            def __init__(self):
                self.enablement = enablement

            def run(self, argv=None):
                return 0

            def status(self):
                return {"last_exit_code": 0}

        host_main = AcceptanceHostMain(FakeCliHost())
        host_main.start(object())
        reg = FakeRegistrar()
        b = build_acceptance_signal_binding(
            host_main, reg.register, lambda: ENABLED)
        b.install()
        reg.registered["SIGTERM"]()
        self.assertEqual(enablement.uninstalls, 1)
        self.assertEqual(host_main.status()["state"], "stopped")
        with self.assertRaises(AcceptanceSignalError):
            build_acceptance_signal_binding(
                None, reg.register, lambda: ENABLED)


if __name__ == "__main__":
    unittest.main()
