"""Scheduler/cron binding for scheduled rehearsals (#35).

The deployed host's scheduler (cron, RQ/APScheduler-style job runner,
or a plain timer) should not call the entrypoint delegate directly:
nothing stopped overlapping ticks from running two rehearsals at
once, a misconfigured interval from hammering the preview stack, or
a payload from supplying the scenarios.

* the binding needs its own explicit host config --
  ``smartstock_scheduler`` with ``enabled`` exactly ``True`` and an
  integer ``interval_seconds`` between 60 and 86400 -- on top of
  every lower-layer config; anything else fails closed;
* scenarios come only from a host-supplied zero-arg provider, never
  from a scheduler payload, and provider failures surface as a
  generic error, never the exception text;
* ``tick`` is the scheduler-facing entry: overlapping ticks are
  skipped (counted, never queued), ticks arriving before the
  configured interval has elapsed since the last *started* run are
  skipped as not due, and a run that raises is counted as a generic
  failure instead of crashing the scheduler;
* ``register`` binds ``tick`` onto a host scheduler exactly once,
  accepting the common ``add_job``/``schedule`` shapes; a failed
  registration is not latched, a second registration on a different
  scheduler object is refused;
* ``health_status`` is the health-endpoint view: counts/booleans
  only, combining entrypoint installation with scheduler counters,
  never paths, config values, scenarios or secrets.

Preview-only: the delegate it drives persists evidence bundles
through the already-guarded store and nothing else.
"""

from __future__ import annotations

import threading
import time
from typing import Any

_CONFIG_KEY = "smartstock_scheduler"
_JOB_ID = "smartstock-scheduled-rehearsal"
_MIN_INTERVAL = 60
_MAX_INTERVAL = 86400


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True,
            "human_acceptance_required": True}


def _interval(site_config: Any) -> int | None:
    """Configured interval, or None when not explicitly enabled."""
    if not isinstance(site_config, dict):
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None
    interval = config.get("interval_seconds")
    if isinstance(interval, bool) or not isinstance(interval, int):
        return None
    if not _MIN_INTERVAL <= interval <= _MAX_INTERVAL:
        return None
    return interval


class SchedulerBinding:
    """Exactly-once scheduler registration + guarded rehearsal ticks."""

    def __init__(self, entrypoint: Any, site_config: Any, *,
                 scenarios_provider: Any = None,
                 dispatch: Any = None,
                 clock: Any = None) -> None:
        self._entrypoint = entrypoint
        self._site_config = site_config
        self._scenarios_provider = scenarios_provider
        self._dispatch = dispatch
        self._clock = clock if callable(clock) else time.monotonic
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._registered_with: Any = None
        self._last_started: float | None = None
        self._runs = 0
        self._failures = 0
        self._skipped_overlap = 0
        self._skipped_not_due = 0
        self._last_error: str | None = None

    def register(self, scheduler: Any) -> dict[str, Any]:
        """Bind ``tick`` onto the host scheduler exactly once."""
        with self._lock:
            if self._registered_with is not None:
                if scheduler is self._registered_with:
                    return {"ok": True, "preview_only": True,
                            "already_registered": True,
                            "human_acceptance_required": True,
                            **self._counts()}
                return self._fail("scheduler_already_registered", 409)
            interval = _interval(self._site_config)
            if interval is None:
                return self._fail("scheduler_not_configured")
            if scheduler is None:
                return self._fail("scheduler_unavailable")
            add_job = getattr(scheduler, "add_job", None)
            schedule = getattr(scheduler, "schedule", None)
            try:
                if callable(add_job):
                    add_job(self.tick, interval_seconds=interval,
                            id=_JOB_ID)
                elif callable(schedule):
                    schedule(_JOB_ID, interval, self.tick)
                else:
                    return self._fail("scheduler_unavailable")
            except Exception:
                return self._fail("scheduler_registration_failed")
            self._registered_with = scheduler
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_registered": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    def tick(self) -> dict[str, Any]:
        """One scheduler tick: due-check, overlap guard, delegate."""
        interval = _interval(self._site_config)
        if interval is None:
            with self._lock:
                self._last_error = "scheduler_not_configured"
            return _error("scheduler_not_configured")
        if not self._run_lock.acquire(blocking=False):
            with self._lock:
                self._skipped_overlap += 1
            return {"ok": True, "preview_only": True,
                    "skipped": "overlap",
                    "human_acceptance_required": True,
                    **self._counts()}
        try:
            now = self._clock()
            with self._lock:
                last = self._last_started
                if last is not None and now - last < interval:
                    self._skipped_not_due += 1
                    return {"ok": True, "preview_only": True,
                            "skipped": "not_due",
                            "human_acceptance_required": True,
                            **self._counts()}
                self._last_started = now
            return self._run_once()
        finally:
            self._run_lock.release()

    def _run_once(self) -> dict[str, Any]:
        delegate = getattr(self._entrypoint,
                           "run_scheduled_rehearsal", None)
        if not callable(delegate) \
                or not callable(self._scenarios_provider) \
                or self._dispatch is None:
            return self._record_failure("scheduler_delegate_unavailable")
        try:
            scenarios = self._scenarios_provider()
        except Exception:
            return self._record_failure(
                "scheduler_scenarios_unavailable")
        try:
            result = delegate(scenarios, self._dispatch)
        except Exception:
            return self._record_failure("scheduler_rehearsal_failed")
        if not isinstance(result, dict) \
                or result.get("ok") is not True:
            code = result.get("error") if isinstance(result, dict) \
                else None
            return self._record_failure(
                code if isinstance(code, str)
                else "scheduler_rehearsal_failed")
        with self._lock:
            self._runs += 1
            self._last_error = None
        return {"ok": True, "preview_only": True, "skipped": None,
                "human_acceptance_required": True, **self._counts()}

    def _record_failure(self, code: str) -> dict[str, Any]:
        with self._lock:
            self._failures += 1
            self._last_error = code
        return _error(code)

    def _fail(self, code: str, status: int = 503) -> dict[str, Any]:
        self._last_error = code
        return _error(code, status)

    def _counts(self) -> dict[str, Any]:
        return {
            "registered": self._registered_with is not None,
            "interval_seconds": _interval(self._site_config) or 0,
            "runs": self._runs,
            "failures": self._failures,
            "skipped_overlap": self._skipped_overlap,
            "skipped_not_due": self._skipped_not_due,
        }

    def health_status(self) -> dict[str, Any]:
        """Counts/booleans only health view for a host endpoint."""
        entry_status = getattr(self._entrypoint, "status", None)
        installed = False
        if callable(entry_status):
            try:
                status = entry_status()
            except Exception:
                status = None
            if isinstance(status, dict):
                installed = status.get("installed") is True
        with self._lock:
            counts = self._counts()
            last_error = self._last_error
        configured = counts["interval_seconds"] > 0
        healthy = configured and installed and last_error is None
        return {"ok": True, "preview_only": True,
                "human_acceptance_required": True,
                "healthy": healthy,
                "configured": configured,
                "entrypoint_installed": installed,
                "last_error": last_error, **counts}
