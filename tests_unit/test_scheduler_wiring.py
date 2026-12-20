"""Tests for smartstock.scheduler_wiring (#35)."""

import threading

from smartstock.scheduler_wiring import SchedulerBinding

SCENARIOS = [{"id": "E2E-001", "steps": [
    {"endpoint": "catalog_preview", "payload": {}}]}]


def config(**scheduler):
    base = {"enabled": True, "interval_seconds": 600}
    base.update(scheduler)
    return {"smartstock_scheduler": base}


class FakeEntrypoint:
    def __init__(self, installed=True, result=None):
        self.installed = installed
        self.result = result if result is not None else {"ok": True}
        self.calls = []

    def run_scheduled_rehearsal(self, scenarios, dispatch):
        self.calls.append((scenarios, dispatch))
        return self.result

    def status(self):
        return {"installed": self.installed}


class FakeScheduler:
    def __init__(self):
        self.jobs = []

    def add_job(self, func, interval_seconds=None, id=None):
        self.jobs.append((func, interval_seconds, id))


_DEFAULT = object()


def binding(entry=None, cfg=_DEFAULT, clock=None, provider=None):
    return SchedulerBinding(
        entry if entry is not None else FakeEntrypoint(),
        config() if cfg is _DEFAULT else cfg,
        scenarios_provider=provider or (lambda: SCENARIOS),
        dispatch=lambda *args: {"ok": True},
        clock=clock)


def test_unconfigured_fail_closed():
    for cfg in ({}, config(enabled=1), config(interval_seconds=30),
                config(interval_seconds=90000),
                config(interval_seconds=True),
                config(interval_seconds="600"), None):
        bound = binding(cfg=cfg)
        assert bound.register(FakeScheduler())["error"] == \
            "scheduler_not_configured"
        assert bound.tick()["error"] == "scheduler_not_configured"
        assert bound.health_status()["healthy"] is False


def test_register_exactly_once():
    bound = binding()
    scheduler = FakeScheduler()
    result = bound.register(scheduler)
    assert result["ok"] is True
    assert result["already_registered"] is False
    assert scheduler.jobs[0][1:] == \
        (600, "smartstock-scheduled-rehearsal")
    again = bound.register(scheduler)
    assert again["already_registered"] is True
    assert len(scheduler.jobs) == 1
    other = bound.register(FakeScheduler())
    assert other["error"] == "scheduler_already_registered"
    assert other["status"] == 409


def test_register_schedule_shape_and_failure_not_latched():
    class ScheduleOnly:
        def __init__(self):
            self.calls = []

        def schedule(self, job_id, interval, func):
            self.calls.append((job_id, interval))

    class Broken:
        def add_job(self, *args, **kwargs):
            raise RuntimeError("secret scheduler path")

    bound = binding()
    failed = bound.register(Broken())
    assert failed["error"] == "scheduler_registration_failed"
    assert "secret" not in str(failed)
    assert bound.register(None)["error"] == "scheduler_unavailable"
    assert bound.register(object())["error"] == \
        "scheduler_unavailable"
    scheduler = ScheduleOnly()
    assert bound.register(scheduler)["ok"] is True
    assert scheduler.calls == [("smartstock-scheduled-rehearsal", 600)]


def test_tick_runs_and_interval_gate():
    now = [1000.0]
    entry = FakeEntrypoint()
    bound = binding(entry=entry, clock=lambda: now[0])
    first = bound.tick()
    assert first["ok"] is True and first["runs"] == 1
    assert entry.calls[0][0] is SCENARIOS
    now[0] += 599
    early = bound.tick()
    assert early["skipped"] == "not_due"
    assert early["skipped_not_due"] == 1
    assert len(entry.calls) == 1
    now[0] += 1
    assert bound.tick()["runs"] == 2
    assert len(entry.calls) == 2


def test_tick_overlap_skipped_not_queued():
    started = threading.Event()
    release = threading.Event()

    class SlowEntrypoint(FakeEntrypoint):
        def run_scheduled_rehearsal(self, scenarios, dispatch):
            started.set()
            release.wait(5)
            return {"ok": True}

    bound = binding(entry=SlowEntrypoint())
    worker = threading.Thread(target=bound.tick)
    worker.start()
    assert started.wait(5)
    overlap = bound.tick()
    assert overlap["skipped"] == "overlap"
    assert overlap["skipped_overlap"] == 1
    release.set()
    worker.join(5)
    assert bound.health_status()["runs"] == 1


def test_failures_are_generic_and_counted():
    def boom():
        raise RuntimeError("secret scenario path")

    now = [0.0]
    bound = binding(clock=lambda: now[0], provider=boom)
    result = bound.tick()
    assert result["error"] == "scheduler_scenarios_unavailable"
    assert "secret" not in str(result)

    entry = FakeEntrypoint(
        result={"ok": False, "error": "entrypoint_not_installed"})
    bound = binding(entry=entry, clock=lambda: now[0])
    assert bound.tick()["error"] == "entrypoint_not_installed"
    health = bound.health_status()
    assert health["failures"] == 1
    assert health["healthy"] is False
    assert health["last_error"] == "entrypoint_not_installed"

    class Raising(FakeEntrypoint):
        def run_scheduled_rehearsal(self, scenarios, dispatch):
            raise RuntimeError("secret delegate detail")

    bound = binding(entry=Raising(), clock=lambda: now[0])
    result = bound.tick()
    assert result["error"] == "scheduler_rehearsal_failed"
    assert "secret" not in str(result)


def test_health_status_counts_only():
    bound = binding()
    health = bound.health_status()
    assert health["healthy"] is True
    assert health["configured"] is True
    assert health["entrypoint_installed"] is True
    assert health["interval_seconds"] == 600
    assert health["registered"] is False

    uninstalled = binding(entry=FakeEntrypoint(installed=False))
    assert uninstalled.health_status()["healthy"] is False
    no_entry = binding(entry=object())
    health = no_entry.health_status()
    assert health["entrypoint_installed"] is False
    assert no_entry.tick()["error"] == \
        "scheduler_delegate_unavailable"
