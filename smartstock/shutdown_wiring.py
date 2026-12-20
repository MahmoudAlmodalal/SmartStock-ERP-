"""Graceful shutdown / drain binding for the preview stack (#35).

HostComposition installs entrypoint + scheduler + health, but nothing
coordinated taking that stack down: a host exiting in arbitrary order
could stop the entrypoint while a scheduled rehearsal was mid-run, or
keep scheduling new rehearsals against a half-stopped stack.

* one explicit host config -- ``smartstock_shutdown`` with ``enabled``
  exactly ``True`` and a bounded ``drain_timeout_seconds`` (0..300);
  anything else is refused, fail closed, and stops nothing;
* stop steps are host-supplied callables keyed by component name
  (``scheduler`` / ``entrypoint`` / ``health`` only -- unknown or
  non-callable steps are refused before anything runs), never
  payload-supplied;
* order is fixed: scheduler first (no new rehearsals), then drain
  in-flight work reported by a host-only provider until it reaches
  zero or the timeout expires, then entrypoint, then health last so
  the host keeps reporting state through the teardown;
* drain timeout aborts by default (entrypoint/health stay up and a
  retry resumes); only an explicit ``on_drain_timeout: "proceed"``
  continues past a timed-out drain, and the timeout is disclosed;
* a failed step is reported honestly, remaining steps still run, and
  completion is not latched: a retry re-runs only the steps that have
  not succeeded yet. A completed shutdown is exactly-once -- repeats
  return ``already_shutdown`` without re-running any step;
* ``register`` hooks ``shutdown`` into a host shutdown registry
  (atexit-shaped) exactly once; a failed registration is not latched;
* status is counts/booleans only -- never paths, config values,
  callables or secrets.

Preview-only: stopping the preview stack never touches retailer
data, and human acceptance is always required.
"""

from __future__ import annotations

import threading
import time
from typing import Any

_CONFIG_KEY = "smartstock_shutdown"
_ORDER = ("scheduler", "entrypoint", "health")
_MAX_DRAIN_SECONDS = 300
_POLL_SECONDS = 0.05


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True,
            "human_acceptance_required": True}


def _resolve_config(value: Any) -> dict | None:
    if callable(value):
        try:
            value = value()
        except Exception:
            return None
    return value if isinstance(value, dict) else None


def _settings(config: dict) -> tuple[int, bool] | None:
    """(drain_timeout_seconds, proceed_on_timeout) or None if invalid."""
    section = config.get(_CONFIG_KEY)
    if not isinstance(section, dict) or section.get("enabled") is not True:
        return None
    timeout = section.get("drain_timeout_seconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        return None
    if not 0 <= timeout <= _MAX_DRAIN_SECONDS:
        return None
    policy = section.get("on_drain_timeout", "abort")
    if policy not in ("abort", "proceed"):
        return None
    return timeout, policy == "proceed"


class ShutdownBinding:
    """Exactly-once, drain-aware teardown of the preview stack."""

    def __init__(self, site_config: Any, steps: Any = None, *,
                 in_flight: Any = None, clock: Any = None,
                 sleep: Any = None) -> None:
        self._config_source = site_config
        self._steps_source = steps
        self._in_flight = in_flight
        self._clock = clock if callable(clock) else time.monotonic
        self._sleep = sleep if callable(sleep) else time.sleep
        self._lock = threading.Lock()
        self._registered = False
        self._complete = False
        self._attempts = 0
        self._done = {name: False for name in _ORDER}
        self._drained = False
        self._drain_timed_out = False
        self._last_error: str | None = None

    # -- host shutdown registry ------------------------------------
    def register(self, register_shutdown: Any) -> dict[str, Any]:
        with self._lock:
            if self._registered:
                return {"ok": True, "preview_only": True,
                        "already_registered": True,
                        "human_acceptance_required": True,
                        **self._counts()}
            if not callable(register_shutdown):
                return self._fail("shutdown_registry_unavailable")
            try:
                register_shutdown(self.shutdown)
            except Exception:
                return self._fail("shutdown_registration_failed")
            self._registered = True
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_registered": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    # -- shutdown ---------------------------------------------------
    def shutdown(self) -> dict[str, Any]:
        with self._lock:
            if self._complete:
                return {"ok": True, "preview_only": True,
                        "already_shutdown": True,
                        "human_acceptance_required": True,
                        **self._counts()}
            self._attempts += 1
            config = _resolve_config(self._config_source)
            settings = _settings(config) if config is not None else None
            if settings is None:
                return self._fail("shutdown_not_configured")
            steps = self._valid_steps()
            if steps is None:
                return self._fail("shutdown_steps_invalid")
            timeout, proceed = settings

            failed: list[str] = []
            # 1. Scheduler first: no new rehearsals start.
            if not self._run_step(steps, "scheduler"):
                failed.append("scheduler")
            # 2. Drain in-flight work before stopping the entrypoint.
            if not self._drained:
                drained = self._drain(timeout)
                if drained is None:
                    return self._fail("shutdown_drain_unavailable",
                                      failed=failed)
                if not drained:
                    self._drain_timed_out = True
                    if not proceed:
                        return self._fail("shutdown_drain_timed_out",
                                          failed=failed)
                else:
                    self._drained = True
                    self._drain_timed_out = False
            # 3. Entrypoint, then health last.
            for name in ("entrypoint", "health"):
                if not self._run_step(steps, name):
                    failed.append(name)
            if failed:
                return self._fail("shutdown_step_failed", failed=failed)
            self._complete = True
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_shutdown": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    def _valid_steps(self) -> dict[str, Any] | None:
        steps = self._steps_source
        if steps is None:
            return {}
        if not isinstance(steps, dict):
            return None
        for name, fn in steps.items():
            if name not in _ORDER or not callable(fn):
                return None
        return steps

    def _run_step(self, steps: dict, name: str) -> bool:
        if self._done[name]:
            return True
        fn = steps.get(name)
        if fn is None:
            # Component not installed / nothing to stop: counts as done.
            self._done[name] = True
            return True
        try:
            result = fn()
        except Exception:
            return False
        if isinstance(result, dict) and result.get("ok") is not True:
            return False
        self._done[name] = True
        return True

    def _drain(self, timeout: int) -> bool | None:
        """True drained, False timed out, None provider unusable."""
        if self._in_flight is None:
            return True
        if not callable(self._in_flight):
            return None
        deadline = self._clock() + timeout
        while True:
            try:
                pending = self._in_flight()
            except Exception:
                return None
            if isinstance(pending, bool) or not isinstance(pending, int) \
                    or pending < 0:
                return None
            if pending == 0:
                return True
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False
            self._sleep(min(_POLL_SECONDS, remaining))

    def _fail(self, code: str, status: int = 503,
              failed: list[str] | None = None) -> dict[str, Any]:
        self._last_error = code
        result = {**_error(code, status), **self._counts()}
        if failed:
            result["failed_steps"] = list(failed)
        return result

    def _counts(self) -> dict[str, Any]:
        return {"registered": self._registered,
                "shutdown_complete": self._complete,
                "scheduler_stopped": self._done["scheduler"],
                "entrypoint_stopped": self._done["entrypoint"],
                "health_stopped": self._done["health"],
                "drained": self._drained,
                "drain_timed_out": self._drain_timed_out,
                "attempts": self._attempts}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"ok": True, "preview_only": True,
                    "human_acceptance_required": True,
                    "last_error": self._last_error,
                    **self._counts()}
