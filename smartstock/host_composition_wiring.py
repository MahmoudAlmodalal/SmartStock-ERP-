"""Deployed-host composition glue: entrypoint + scheduler + health (#35).

The preview stack's last three host bindings each had to be wired by
hand in deployed startup, in the right order, against the same
resolved config -- and nothing stopped a host from registering the
health route before the entrypoint installed (reporting degraded
forever), scheduling rehearsals against an uninstalled entrypoint, or
feeding each layer a different config dict.

* one explicit host config -- ``smartstock_host_composition`` with
  ``enabled`` exactly ``True`` -- on top of every lower layer;
  scheduler and health are required unless the host config opts out
  with exactly ``False`` (any other value is refused, fail closed);
* preflight before any side effect: the same resolved config must
  enable the entrypoint, carry a valid scheduler interval (when
  required) and enable health (when required), and the host objects
  each layer needs must be present -- a misconfigured host installs
  nothing at all instead of half a stack;
* install order is entrypoint, then scheduler, then health, with
  health providers bound to the very entrypoint/scheduler objects
  this composition installed, never payload-supplied providers;
* a mid-sequence failure is reported honestly with per-component
  booleans and is not latched as complete: retrying with the same
  app/router/scheduler resumes through each layer's own
  already-registered no-op, while a different host object after any
  component succeeded is refused (409) instead of splitting the
  stack across two hosts;
* status is counts/booleans only -- never paths, config values,
  handlers or secrets.

Preview-only: read-only health, scheduled rehearsals persist
evidence bundles through the already-guarded store, human
acceptance always required.
"""

from __future__ import annotations

import threading
from typing import Any

_CONFIG_KEY = "smartstock_host_composition"
_MIN_INTERVAL = 60
_MAX_INTERVAL = 86400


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


def _section_enabled(config: dict, key: str) -> bool:
    section = config.get(key)
    return isinstance(section, dict) and section.get("enabled") is True


def _scheduler_interval(config: dict) -> int | None:
    section = config.get("smartstock_scheduler")
    if not isinstance(section, dict) or section.get("enabled") is not True:
        return None
    interval = section.get("interval_seconds")
    if isinstance(interval, bool) or not isinstance(interval, int):
        return None
    if not _MIN_INTERVAL <= interval <= _MAX_INTERVAL:
        return None
    return interval


def _required(config: dict, name: str) -> bool | None:
    """True/False requirement, or None for an invalid opt-out value."""
    section = config.get(_CONFIG_KEY)
    value = section.get(name, True) if isinstance(section, dict) else True
    if value is True:
        return True
    if value is False:
        return False
    return None


class HostComposition:
    """Exactly-once entrypoint + scheduler + health installation."""

    def __init__(self, *, entrypoint: Any = None,
                 scheduler_factory: Any = None,
                 health_factory: Any = None) -> None:
        self._entrypoint = entrypoint
        self._scheduler_factory = scheduler_factory
        self._health_factory = health_factory
        self._lock = threading.Lock()
        self._attempts = 0
        self._complete = False
        self._app: Any = None
        self._router: Any = None
        self._scheduler: Any = None
        self._scheduler_binding: Any = None
        self._health_binding: Any = None
        self._done = {"entrypoint": False, "scheduler": False,
                      "health": False}
        self._last_error: str | None = None

    # -- lazy real factories (injectable for tests/hosts) ----------
    def _get_entrypoint(self) -> Any:
        if self._entrypoint is None:
            from smartstock.host_entrypoint_wiring import HostEntrypoint
            self._entrypoint = HostEntrypoint()
        return self._entrypoint

    def _make_scheduler(self, entrypoint: Any, config: dict,
                        scenarios_provider: Any, dispatch: Any) -> Any:
        if self._scheduler_binding is not None:
            return self._scheduler_binding
        factory = self._scheduler_factory
        if factory is None:
            from smartstock.scheduler_wiring import SchedulerBinding
            factory = SchedulerBinding
        self._scheduler_binding = factory(
            entrypoint, config,
            scenarios_provider=scenarios_provider, dispatch=dispatch)
        return self._scheduler_binding

    def _make_health(self, config: dict, providers: dict) -> Any:
        if self._health_binding is not None:
            return self._health_binding
        factory = self._health_factory
        if factory is None:
            from smartstock.health_wiring import HealthBinding
            factory = HealthBinding
        self._health_binding = factory(config, providers)
        return self._health_binding

    # -- install ----------------------------------------------------
    def install(self, app: Any, site_config: Any, handlers: Any, *,
                router: Any = None, scheduler: Any = None,
                scenarios_provider: Any = None, dispatch: Any = None,
                register_shutdown: Any = None) -> dict[str, Any]:
        with self._lock:
            if self._complete:
                if app is self._app and router is self._router \
                        and scheduler is self._scheduler:
                    return {"ok": True, "preview_only": True,
                            "already_installed": True,
                            "human_acceptance_required": True,
                            **self._counts()}
                return self._fail("composition_already_installed", 409)
            if (any(self._done.values()) or self._app is not None) and (
                    (self._app is not None and app is not self._app)
                    or (self._router is not None
                        and router is not self._router)
                    or (self._scheduler is not None
                        and scheduler is not self._scheduler)):
                return self._fail("composition_host_changed", 409)
            self._attempts += 1
            config = _resolve_config(site_config)
            if config is None:
                return self._fail("composition_config_unavailable")
            if not _section_enabled(config, _CONFIG_KEY):
                return self._fail("composition_not_configured")
            want_scheduler = _required(config, "scheduler")
            want_health = _required(config, "health")
            if want_scheduler is None or want_health is None:
                return self._fail("composition_not_configured")
            # Preflight: no side effect until every required layer
            # is configured against this same resolved config.
            if app is None or not _section_enabled(
                    config, "smartstock_host_entrypoint"):
                return self._fail("composition_entrypoint_not_configured")
            if want_scheduler and (
                    _scheduler_interval(config) is None
                    or scheduler is None
                    or not callable(scenarios_provider)
                    or dispatch is None):
                return self._fail("composition_scheduler_not_configured")
            if want_health and (
                    not _section_enabled(config, "smartstock_health")
                    or router is None):
                return self._fail("composition_health_not_configured")

            entrypoint = self._get_entrypoint()
            self._app = app
            if not self._done["entrypoint"]:
                result = self._call(
                    lambda: entrypoint.install(
                        app, config, handlers,
                        register_shutdown=register_shutdown))
                if result.get("ok") is not True:
                    return self._partial(result, "entrypoint")
                self._done["entrypoint"] = True
            if want_scheduler and not self._done["scheduler"]:
                self._scheduler = scheduler
                binding = self._make_scheduler(
                    entrypoint, config, scenarios_provider, dispatch)
                result = self._call(lambda: binding.register(scheduler))
                if result.get("ok") is not True:
                    return self._partial(result, "scheduler")
                self._done["scheduler"] = True
            if want_health and not self._done["health"]:
                self._router = router
                providers: dict[str, Any] = {"entrypoint": entrypoint}
                if self._scheduler_binding is not None:
                    providers["scheduler"] = self._scheduler_binding
                binding = self._make_health(config, providers)
                result = self._call(lambda: binding.register(router))
                if result.get("ok") is not True:
                    return self._partial(result, "health")
                self._done["health"] = True
            self._complete = True
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_installed": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    @staticmethod
    def _call(fn: Any) -> dict[str, Any]:
        try:
            result = fn()
        except Exception:
            return {"ok": False, "error": "composition_step_failed",
                    "status": 503}
        return result if isinstance(result, dict) else {
            "ok": False, "error": "composition_step_failed",
            "status": 503}

    def _partial(self, result: dict, step: str) -> dict[str, Any]:
        code = result.get("error")
        code = code if isinstance(code, str) else "composition_failed"
        self._last_error = code
        return {**_error(code, result.get("status", 503)),
                "failed_step": step, **self._counts()}

    def _fail(self, code: str, status: int = 503) -> dict[str, Any]:
        self._last_error = code
        return {**_error(code, status), **self._counts()}

    def _counts(self) -> dict[str, Any]:
        return {"installed": self._complete,
                "entrypoint_installed": self._done["entrypoint"],
                "scheduler_registered": self._done["scheduler"],
                "health_registered": self._done["health"],
                "attempts": self._attempts}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"ok": True, "preview_only": True,
                    "human_acceptance_required": True,
                    "last_error": self._last_error,
                    **self._counts()}
