import unittest

from smartstock.acceptance_runtime_wiring import (
    AcceptanceRuntime,
    AcceptanceRuntimeError,
    build_acceptance_runtime,
)

ENABLED = {"smartstock_acceptance_signals": {"enabled": True}}


class Coded(Exception):
    def __init__(self, code, missing=()):
        super().__init__(code)
        self.code = code
        self.missing = missing


class FakeHostMain:
    def __init__(self, fail_starts=0, fail_stops=0):
        self.state = "not_started"
        self.starts = 0
        self.stops = 0
        self.fail_starts = fail_starts
        self.fail_stops = fail_stops
        self.router = None

    def start(self, router):
        self.starts += 1
        if self.fail_starts:
            self.fail_starts -= 1
            raise Coded("config_incomplete", missing=("health",))
        self.router = router
        self.state = "started"
        return self.status()

    def stop(self):
        if self.state != "started":
            return self.status()
        self.stops += 1
        if self.fail_stops:
            self.fail_stops -= 1
            raise RuntimeError("secret detail")
        self.state = "stopped"
        return self.status()

    def run_cli(self, argv=None):
        return 2

    def check(self):
        return {"ok": False, "missing": ["health"]}

    def handle(self, method="GET", actor=None):
        return {"state": self.state}

    def require_ready_for_rehearsal(self):
        raise Coded("not_ready")

    def status(self):
        return {"state": self.state, "launch_authorised": False}


class FakeRegistrar:
    def __init__(self, fail_unregister_once=False):
        self.registered = {}
        self.order = []
        self.unregistered = []
        self.fail_unregister_once = fail_unregister_once

    def register(self, name, handler):
        self.registered[name] = handler
        self.order.append(name)

        def unregister(name=name):
            if self.fail_unregister_once:
                self.fail_unregister_once = False
                raise RuntimeError("secret detail")
            self.unregistered.append(name)
            self.registered.pop(name, None)

        return unregister


def runtime(host=None, registrar=None, config=ENABLED):
    host = host or FakeHostMain()
    registrar = registrar or FakeRegistrar()
    rt = build_acceptance_runtime(
        host, registrar.register, lambda: config
    )
    return rt, host, registrar


class AcceptanceRuntimeTests(unittest.TestCase):
    def test_construction_registers_and_starts_nothing(self):
        rt, host, registrar = runtime()
        self.assertEqual(registrar.order, [])
        self.assertEqual(host.starts, 0)
        self.assertEqual(rt.status()["state"], "not_started")
        self.assertFalse(rt.status()["launch_authorised"])

    def test_start_installs_handlers_before_host_start(self):
        rt, host, registrar = runtime()
        seen = []
        original = host.start

        def start(router):
            seen.append(sorted(registrar.registered))
            return original(router)

        host.start = start
        status = rt.start(object())
        self.assertEqual(seen, [["SIGINT", "SIGTERM"]])
        self.assertEqual(status["state"], "started")
        self.assertEqual(status["signal_state"], "installed")

    def test_signal_refusal_never_touches_host(self):
        rt, host, registrar = runtime(config={})
        with self.assertRaises(AcceptanceRuntimeError) as ctx:
            rt.start(object())
        self.assertEqual(
            ctx.exception.code, "acceptance_signals_not_enabled"
        )
        self.assertEqual(host.starts, 0)
        self.assertEqual(registrar.order, [])

    def test_failed_host_start_retries_reusing_handlers(self):
        host = FakeHostMain(fail_starts=1)
        rt, host, registrar = runtime(host=host)
        router = object()
        with self.assertRaises(AcceptanceRuntimeError) as ctx:
            rt.start(router)
        self.assertEqual(ctx.exception.code, "config_incomplete")
        self.assertEqual(ctx.exception.missing, ("health",))
        self.assertEqual(rt.status()["state"], "not_started")
        rt.start(router)
        self.assertEqual(registrar.order, ["SIGTERM", "SIGINT"])
        self.assertEqual(rt.status()["starts"], 1)
        self.assertEqual(rt.status()["failed_starts"], 1)

    def test_start_replay_and_router_conflict(self):
        rt, host, registrar = runtime()
        router = object()
        rt.start(router)
        rt.start(router)
        self.assertEqual(host.starts, 1)
        with self.assertRaises(AcceptanceRuntimeError) as ctx:
            rt.start(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_runtime_router_conflict",
        )

    def test_stop_stops_host_then_uninstalls_once(self):
        rt, host, registrar = runtime()
        rt.start(object())
        status = rt.stop()
        self.assertEqual(host.stops, 1)
        self.assertEqual(
            registrar.unregistered, ["SIGINT", "SIGTERM"]
        )
        self.assertEqual(status["state"], "stopped")
        rt.stop()
        self.assertEqual(host.stops, 1)
        self.assertEqual(len(registrar.unregistered), 2)

    def test_stop_before_start_is_noop_and_start_still_works(self):
        rt, host, registrar = runtime()
        rt.stop()
        rt.start(object())
        self.assertEqual(rt.status()["state"], "started")

    def test_start_after_stop_refused(self):
        rt, host, registrar = runtime()
        router = object()
        rt.start(router)
        rt.stop()
        with self.assertRaises(AcceptanceRuntimeError) as ctx:
            rt.start(router)
        self.assertEqual(
            ctx.exception.code, "acceptance_runtime_stopped"
        )

    def test_failed_host_stop_keeps_handlers_for_retry(self):
        host = FakeHostMain(fail_stops=1)
        rt, host, registrar = runtime(host=host)
        rt.start(object())
        with self.assertRaises(AcceptanceRuntimeError):
            rt.stop()
        self.assertEqual(sorted(registrar.registered),
                         ["SIGINT", "SIGTERM"])
        self.assertEqual(rt.status()["state"], "started")
        rt.stop()
        self.assertEqual(rt.status()["state"], "stopped")
        self.assertEqual(host.stops, 2)

    def test_failed_uninstall_retried_without_restopping_host(self):
        registrar = FakeRegistrar(fail_unregister_once=True)
        rt, host, registrar = runtime(registrar=registrar)
        rt.start(object())
        with self.assertRaises(AcceptanceRuntimeError):
            rt.stop()
        self.assertEqual(rt.status()["state"], "started")
        rt.stop()
        self.assertEqual(host.stops, 1)
        self.assertEqual(rt.status()["state"], "stopped")

    def test_signal_stop_then_explicit_stop_uninstalls(self):
        rt, host, registrar = runtime()
        rt.start(object())
        registrar.registered["SIGTERM"]()
        self.assertEqual(host.state, "stopped")
        self.assertEqual(host.stops, 1)
        rt.stop()
        self.assertEqual(host.stops, 1)
        self.assertEqual(
            registrar.unregistered, ["SIGINT", "SIGTERM"]
        )
        self.assertEqual(rt.status()["state"], "stopped")

    def test_running_context_stops_on_body_error(self):
        rt, host, registrar = runtime()
        with self.assertRaises(ValueError):
            with rt.running(object()):
                raise ValueError("boom")
        self.assertEqual(host.state, "stopped")
        self.assertEqual(registrar.registered, {})

    def test_delegates_cli_check_handle_and_gate(self):
        rt, host, registrar = runtime()
        self.assertEqual(rt.run_cli(["--text"]), 2)
        self.assertEqual(rt.check()["missing"], ["health"])
        self.assertEqual(rt.handle()["state"], "not_started")
        with self.assertRaises(AcceptanceRuntimeError) as ctx:
            rt.require_ready_for_rehearsal()
        self.assertEqual(ctx.exception.code, "not_ready")

    def test_unusable_objects_refused_generically(self):
        with self.assertRaises(AcceptanceRuntimeError):
            AcceptanceRuntime(object(), object())
        with self.assertRaises(AcceptanceRuntimeError):
            build_acceptance_runtime(object(), None, None)


if __name__ == "__main__":
    unittest.main()
