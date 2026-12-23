import io
import json
import unittest

from smartstock.acceptance_cli_host_wiring import AcceptanceCliHost
from smartstock.acceptance_config_wiring import REQUIRED_SECTIONS
from smartstock.acceptance_host_main_wiring import (
    AcceptanceHostMain,
    AcceptanceHostMainError,
    build_acceptance_host_main,
)


class CodedError(Exception):
    def __init__(self, code, missing=(), malformed=()):
        super().__init__(code)
        self.code = code
        self.missing = tuple(missing)
        self.malformed = tuple(malformed)


class FakeEnablement:
    def __init__(self, missing=()):
        self._missing = list(missing)
        self.state = "not_enabled"
        self.calls = []
        self.enable_failures = 0
        self.uninstall_failures = 0

    def check(self):
        self.calls.append("check")
        return {"ok": not self._missing,
                "missing": list(self._missing), "malformed": []}

    def status(self):
        self.calls.append("status")
        return {"state": self.state}

    def enable(self, router):
        self.calls.append("enable")
        if self.enable_failures:
            self.enable_failures -= 1
            raise CodedError(
                "acceptance_enablement_not_enabled",
                missing=self._missing)
        self.state = "enabled"
        return {"state": self.state}

    def uninstall(self):
        self.calls.append("uninstall")
        if self.uninstall_failures:
            self.uninstall_failures -= 1
            raise RuntimeError("secret detail")
        self.state = "uninstalled"
        return {"state": self.state}

    def handle(self, method="GET", actor=None):
        self.calls.append("handle")
        return {"ok": self.state == "enabled"}

    def require_ready_for_rehearsal(self):
        self.calls.append("gate")
        if self.state != "enabled":
            raise CodedError("acceptance_enablement_not_enabled")
        return {"ok": True}


def make_main(enablement=None):
    out, err = io.StringIO(), io.StringIO()
    enablement = enablement if enablement is not None \
        else FakeEnablement()
    main = AcceptanceHostMain(
        AcceptanceCliHost(enablement, stdout=out, stderr=err))
    return main, enablement, out, err


class AcceptanceHostMainTest(unittest.TestCase):
    def test_construction_calls_nothing(self):
        main, enablement, _, _ = make_main()
        self.assertEqual(enablement.calls, [])
        self.assertIs(main.enablement, enablement)
        status = main.status()
        self.assertEqual(status["state"], "not_started")
        self.assertIs(status["launch_authorised"], False)
        self.assertIs(status["human_acceptance_required"], True)

    def test_rejects_unusable_cli_host(self):
        for bad in (None, object(), "host"):
            with self.assertRaises(AcceptanceHostMainError) as ctx:
                AcceptanceHostMain(bad)
            self.assertEqual(
                ctx.exception.code,
                "acceptance_host_main_not_configured")

    def test_start_enables_once_replay_same_router(self):
        main, enablement, _, _ = make_main()
        router = object()
        self.assertEqual(main.start(router)["state"], "started")
        self.assertEqual(main.start(router)["start_replays"], 1)
        self.assertEqual(enablement.calls.count("enable"), 1)
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            main.start(object())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_host_main_router_conflict")
        self.assertEqual(enablement.calls.count("enable"), 1)

    def test_start_requires_router_and_failure_retries(self):
        main, enablement, _, _ = make_main(
            FakeEnablement(missing=[REQUIRED_SECTIONS[0]]))
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            main.start(None)
        self.assertEqual(
            ctx.exception.code,
            "acceptance_host_main_router_required")
        enablement.enable_failures = 1
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            main.start(object())
        self.assertEqual(
            ctx.exception.code, "acceptance_enablement_not_enabled")
        self.assertEqual(
            ctx.exception.missing, (REQUIRED_SECTIONS[0],))
        self.assertEqual(main.status()["state"], "not_started")
        self.assertEqual(main.status()["failed_starts"], 2)
        self.assertEqual(main.start(object())["state"], "started")

    def test_stop_uninstalls_once_and_start_after_stop_refused(self):
        main, enablement, _, _ = make_main()
        router = object()
        main.start(router)
        self.assertEqual(main.stop()["state"], "stopped")
        self.assertEqual(main.stop()["stop_replays"], 1)
        self.assertEqual(enablement.calls.count("uninstall"), 1)
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            main.start(router)
        self.assertEqual(
            ctx.exception.code, "acceptance_host_main_stopped")

    def test_stop_before_start_is_noop_and_start_still_works(self):
        main, enablement, _, _ = make_main()
        self.assertEqual(main.stop()["state"], "not_started")
        self.assertNotIn("uninstall", enablement.calls)
        self.assertEqual(main.start(object())["state"], "started")

    def test_failed_stop_stays_started_and_retries(self):
        main, enablement, _, _ = make_main()
        main.start(object())
        enablement.uninstall_failures = 1
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            main.stop()
        self.assertEqual(
            ctx.exception.code, "acceptance_host_main_stop_failed")
        self.assertNotIn("secret", str(ctx.exception))
        self.assertEqual(main.status()["state"], "started")
        self.assertEqual(main.status()["failed_stops"], 1)
        self.assertEqual(main.stop()["state"], "stopped")

    def test_run_cli_any_state_never_mutates(self):
        main, enablement, out, _ = make_main()
        self.assertEqual(main.run_cli(["--json"]), 3)
        self.assertEqual(
            json.loads(out.getvalue())["verdict"], "not_enabled")
        main.start(object())
        out.truncate(0)
        out.seek(0)
        self.assertEqual(main.run_cli(["--json"]), 0)
        self.assertEqual(
            json.loads(out.getvalue())["verdict"],
            "ready_for_human_acceptance")
        self.assertEqual(main.status()["cli_runs"], 2)
        self.assertEqual(main.status()["cli_last_exit_code"], 0)
        self.assertNotIn("uninstall", enablement.calls)

    def test_check_handle_and_gate_delegate_to_same_enablement(self):
        main, enablement, _, _ = make_main()
        self.assertTrue(main.check()["ok"])
        self.assertFalse(main.handle()["ok"])
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            main.require_ready_for_rehearsal()
        self.assertEqual(
            ctx.exception.code, "acceptance_enablement_not_enabled")
        main.start(object())
        self.assertTrue(main.handle()["ok"])
        self.assertTrue(main.require_ready_for_rehearsal()["ok"])

    def test_running_context_stops_on_body_error(self):
        main, enablement, _, _ = make_main()
        with self.assertRaises(ValueError):
            with main.running(object()) as host:
                self.assertIs(host, main)
                raise ValueError("boom")
        self.assertEqual(main.status()["state"], "stopped")
        self.assertEqual(enablement.calls.count("uninstall"), 1)

    def test_build_real_chain_empty_config_start_refused_by_name(self):
        class Entrypoint:
            def install(self, app):
                raise AssertionError("must not install")

            def uninstall(self):
                raise AssertionError("must not uninstall")

            def status(self):
                return {}

        class Probe:
            def probe(self):
                raise AssertionError("must not probe")

        registered = []
        out, err = io.StringIO(), io.StringIO()
        main = build_acceptance_host_main(
            Entrypoint(), Probe(),
            lambda *a: registered.append(a),
            lambda: None, lambda: {},
            stdout=out, stderr=err)
        self.assertEqual(registered, [])
        self.assertEqual(main.run_cli(["--json"]), 2)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["verdict"], "config_incomplete")
        self.assertEqual(
            parsed["check"]["missing"], list(REQUIRED_SECTIONS))
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            main.start(object())
        self.assertEqual(
            ctx.exception.missing, tuple(REQUIRED_SECTIONS))
        self.assertEqual(main.status()["state"], "not_started")
        self.assertEqual(registered, [])
        self.assertIs(parsed["launch_authorised"], False)

    def test_build_rejects_unusable_primitives(self):
        with self.assertRaises(AcceptanceHostMainError) as ctx:
            build_acceptance_host_main(
                object(), object(), None, None, None)
        self.assertEqual(
            ctx.exception.code,
            "acceptance_host_main_not_configured")


if __name__ == "__main__":
    unittest.main()
