import unittest

from smartstock.host_composition_wiring import HostComposition

CFG = {
    "smartstock_host_composition": {"enabled": True},
    "smartstock_host_entrypoint": {"enabled": True},
    "smartstock_scheduler": {"enabled": True, "interval_seconds": 3600},
    "smartstock_health": {"enabled": True},
}


class FakeEntrypoint:
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail

    def install(self, app, config, handlers, register_shutdown=None):
        self.calls += 1
        if self.fail:
            return {"ok": False, "error": "entrypoint_install_failed",
                    "status": 503}
        return {"ok": True}

    def status(self):
        return {"ok": True, "installed": True}


class FakeBinding:
    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs
        self.registered = None
        self.fail_next = False

    def register(self, host):
        if self.fail_next:
            self.fail_next = False
            return {"ok": False, "error": "registration_failed",
                    "status": 503}
        self.registered = host
        return {"ok": True}

    def health_status(self):
        return {"ok": True, "registered": True, "runs": 0}


def make(entrypoint=None):
    made = {}

    def scheduler_factory(*a, **k):
        made["scheduler"] = FakeBinding(*a, **k)
        return made["scheduler"]

    def health_factory(*a, **k):
        made["health"] = FakeBinding(*a, **k)
        return made["health"]

    comp = HostComposition(
        entrypoint=entrypoint or FakeEntrypoint(),
        scheduler_factory=scheduler_factory,
        health_factory=health_factory)
    return comp, made


def install(comp, app=None, router=None, scheduler=None, cfg=CFG):
    return comp.install(
        app if app is not None else object(), cfg, {},
        router=router if router is not None else object(),
        scheduler=scheduler if scheduler is not None else object(),
        scenarios_provider=lambda: [], dispatch=object())


class HostCompositionTests(unittest.TestCase):
    def test_full_install_order_and_health_providers(self):
        entry = FakeEntrypoint()
        comp, made = make(entry)
        r = install(comp)
        self.assertTrue(r["ok"])
        self.assertTrue(r["entrypoint_installed"])
        self.assertTrue(r["scheduler_registered"])
        self.assertTrue(r["health_registered"])
        providers = made["health"].args[1]
        self.assertIs(providers["entrypoint"], entry)
        self.assertIs(providers["scheduler"], made["scheduler"])
        # scheduler bound to the same entrypoint + resolved config
        self.assertIs(made["scheduler"].args[0], entry)
        self.assertIs(made["scheduler"].args[1], CFG)

    def test_preflight_installs_nothing_when_misconfigured(self):
        entry = FakeEntrypoint()
        comp, made = make(entry)
        bad = {**CFG, "smartstock_health": {"enabled": False}}
        r = install(comp, cfg=bad)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"],
                         "composition_health_not_configured")
        self.assertEqual(entry.calls, 0)
        self.assertNotIn("scheduler", made)

    def test_fail_closed_without_composition_config(self):
        comp, _ = make()
        for cfg in (None, {}, {"smartstock_host_composition":
                                {"enabled": 1}}):
            self.assertFalse(install(comp, cfg=cfg)["ok"])

    def test_invalid_opt_out_refused_and_explicit_opt_out_ok(self):
        comp, _ = make()
        bad = {**CFG, "smartstock_host_composition":
               {"enabled": True, "scheduler": "no"}}
        self.assertFalse(install(comp, cfg=bad)["ok"])
        comp2, made2 = make()
        opted = {**CFG, "smartstock_host_composition":
                 {"enabled": True, "scheduler": False,
                  "health": False}}
        r = comp2.install(object(), opted, {})
        self.assertTrue(r["ok"])
        self.assertFalse(r["scheduler_registered"])
        self.assertNotIn("health", made2)

    def test_exactly_once_same_host_and_conflict_other(self):
        comp, _ = make()
        app, router, scheduler = object(), object(), object()
        self.assertTrue(install(comp, app, router, scheduler)["ok"])
        again = install(comp, app, router, scheduler)
        self.assertTrue(again["ok"])
        self.assertTrue(again["already_installed"])
        conflict = install(comp, object(), router, scheduler)
        self.assertEqual(conflict["status"], 409)

    def test_partial_failure_resumes_same_host_only(self):
        comp, made = make()
        app, router, scheduler = object(), object(), object()
        # health registration fails first time via factory hook
        orig = comp._health_factory

        def flaky(*a, **k):
            binding = orig(*a, **k)
            binding.fail_next = True
            return binding

        comp._health_factory = flaky
        r = install(comp, app, router, scheduler)
        self.assertFalse(r["ok"])
        self.assertEqual(r["failed_step"], "health")
        self.assertTrue(r["entrypoint_installed"])
        self.assertTrue(r["scheduler_registered"])
        self.assertFalse(r["installed"])
        # different router after partial success is refused
        self.assertEqual(
            install(comp, app, object(), scheduler)["status"], 409)
        # same host resumes and completes
        r2 = install(comp, app, router, scheduler)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["installed"])

    def test_entrypoint_failure_not_latched(self):
        entry = FakeEntrypoint(fail=True)
        comp, _ = make(entry)
        app, router, scheduler = object(), object(), object()
        self.assertFalse(install(comp, app, router, scheduler)["ok"])
        entry.fail = False
        self.assertTrue(install(comp, app, router, scheduler)["ok"])

    def test_status_counts_only(self):
        comp, _ = make()
        install(comp)
        s = comp.status()
        self.assertTrue(s["installed"])
        self.assertNotIn("hunter2", str(s))
        for value in s.values():
            self.assertIsInstance(value, (bool, int, type(None)))


if __name__ == "__main__":
    unittest.main()
