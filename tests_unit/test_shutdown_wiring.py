import unittest

from smartstock.shutdown_wiring import ShutdownBinding

CFG = {"smartstock_shutdown": {"enabled": True,
                               "drain_timeout_seconds": 5}}


def make_steps(order, fail=None):
    steps = {}
    for name in ("scheduler", "entrypoint", "health"):
        def step(name=name):
            order.append(name)
            if fail and name in fail:
                fail.discard(name)
                return {"ok": False, "error": "stop_failed"}
            return {"ok": True}
        steps[name] = step
    return steps


class ShutdownWiringTests(unittest.TestCase):
    def test_order_and_exactly_once(self):
        order = []
        binding = ShutdownBinding(CFG, make_steps(order))
        result = binding.shutdown()
        self.assertTrue(result["ok"])
        self.assertEqual(order, ["scheduler", "entrypoint", "health"])
        again = binding.shutdown()
        self.assertTrue(again["already_shutdown"])
        self.assertEqual(len(order), 3)

    def test_not_configured_stops_nothing(self):
        order = []
        for cfg in ({}, {"smartstock_shutdown": {"enabled": True}},
                    {"smartstock_shutdown": {
                        "enabled": True, "drain_timeout_seconds": 9999}},
                    {"smartstock_shutdown": {
                        "enabled": True, "drain_timeout_seconds": 5,
                        "on_drain_timeout": "force"}}):
            binding = ShutdownBinding(cfg, make_steps(order))
            self.assertFalse(binding.shutdown()["ok"])
        self.assertEqual(order, [])

    def test_invalid_steps_refused(self):
        binding = ShutdownBinding(CFG, {"database": lambda: None})
        self.assertEqual(binding.shutdown()["error"],
                         "shutdown_steps_invalid")
        binding = ShutdownBinding(CFG, {"scheduler": "stop"})
        self.assertFalse(binding.shutdown()["ok"])

    def test_drain_waits_for_in_flight(self):
        order = []
        pending = [2, 1, 0]
        binding = ShutdownBinding(
            CFG, make_steps(order),
            in_flight=lambda: pending.pop(0) if pending else 0,
            clock=lambda: 0.0, sleep=lambda s: None)
        result = binding.shutdown()
        self.assertTrue(result["ok"])
        self.assertTrue(result["drained"])

    def test_drain_timeout_aborts_and_retry_resumes(self):
        order = []
        state = {"pending": 1, "now": 0.0}
        binding = ShutdownBinding(
            CFG, make_steps(order),
            in_flight=lambda: state["pending"],
            clock=lambda: state["now"],
            sleep=lambda s: state.__setitem__("now", state["now"] + 10))
        result = binding.shutdown()
        self.assertEqual(result["error"], "shutdown_drain_timed_out")
        self.assertEqual(order, ["scheduler"])
        state["pending"] = 0
        retry = binding.shutdown()
        self.assertTrue(retry["ok"])
        self.assertEqual(order, ["scheduler", "entrypoint", "health"])

    def test_drain_timeout_proceed_policy_disclosed(self):
        cfg = {"smartstock_shutdown": {
            "enabled": True, "drain_timeout_seconds": 0,
            "on_drain_timeout": "proceed"}}
        order = []
        binding = ShutdownBinding(cfg, make_steps(order),
                                  in_flight=lambda: 3)
        result = binding.shutdown()
        self.assertTrue(result["ok"])
        self.assertTrue(result["drain_timed_out"])
        self.assertEqual(order, ["scheduler", "entrypoint", "health"])

    def test_failed_step_retried_only(self):
        order = []
        binding = ShutdownBinding(CFG, make_steps(order,
                                                  fail={"entrypoint"}))
        result = binding.shutdown()
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed_steps"], ["entrypoint"])
        self.assertEqual(order, ["scheduler", "entrypoint", "health"])
        retry = binding.shutdown()
        self.assertTrue(retry["ok"])
        self.assertEqual(order, ["scheduler", "entrypoint", "health",
                                 "entrypoint"])

    def test_register_exactly_once_and_failure_not_latched(self):
        binding = ShutdownBinding(CFG, {})
        calls = []

        def bad(fn):
            raise RuntimeError("nope")

        self.assertFalse(binding.register(bad)["ok"])
        self.assertTrue(binding.register(calls.append)["ok"])
        self.assertTrue(binding.register(calls.append)["already_registered"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]()["ok"])


if __name__ == "__main__":
    unittest.main()
