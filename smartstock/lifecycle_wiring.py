"""Deployed-host lifecycle binding: composition + shutdown (#35).

HostComposition installs entrypoint + scheduler + health and
ShutdownBinding tears that stack down, but nothing tied the two
together: a host could install the stack and forget to register the
shutdown hook, register shutdown against a different config than the
one installed, or try to restart a stack that was already drained.

* one explicit host config -- ``smartstock_lifecycle`` with
  ``enabled`` exactly ``True`` -- on top of every lower layer;
  shutdown registration is required unless the host config opts out
  with exactly ``False`` (any other value is refused, fail closed);
* preflight before any side effect: the same resolved config must
  enable the composition and, when shutdown is required, carry a
  valid ``smartstock_shutdown`` section (bounded drain timeout,
  known drain policy), host stop steps and a callable shutdown
  registry -- a misconfigured host installs nothing at all;
* start order is composition first, then shutdown registration
  against that same resolved config, so the hook can never be
  registered for a stack that failed to install;
* a mid-sequence failure is reported honestly and is not latched as
  running: retrying with the same host objects resumes through each
  layer's own already-installed / already-registered no-op, while a
  different host object after any component succeeded is refused
  (409) instead of splitting the lifecycle across two hosts;
* stop delegates to the shutdown binding exactly once; a failed
  stop stays in ``stopping`` and may be retried, a completed stop
  is terminal -- starting again in the same process object is
  refused (409) rather than reviving a drained stack;
* status is counts/booleans plus a state enum only -- never paths,
  config values, callables or secrets.

Preview-only: the lifecycle only starts/stops the preview stack,
never touches retailer data, and human acceptance is always
required.
"""

from __future__ import annotations

import threading
from typing import Any

_CONFIG_KEY = "smartstock_lifecycle"
_STEP_NAMES = ("scheduler", "entrypoint", "health")
_MAX_DRAIN_SECONDS = 300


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


def _shutdown_required(config: dict) -> bool | None:
    """True/False requirement, or None for an invalid opt-out value."""
    section = config.get(_CONFIG_KEY)
    value = section.get("shutdown", True) if isinstance(section, dict) \
        else True
    if value is True:
        return True
    if value is False:
        return False
    return None


def _shutdown_settings_valid(config: dict) -> bool:
    section = config.get("smartstock_shutdown")
    if not isinstance(section, dict) or section.get("enabled") is not True:
        return False
    timeout = section.get("drain_timeout_seconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        return False
    if not 0 <= timeout <= _MAX_DRAIN_SECONDS:
        return False
    return section.get("on_drain_timeout", "abort") in ("abort", "proceed")


def _steps_valid(steps: Any) -> bool:
    if not isinstance(steps, dict) or not steps:
        return False
    return all(name in _STEP_NAMES and callable(fn)
               for name, fn in steps.items())


class HostLifecycle:
    """Exactly-once start/stop lifecycle for the preview stack."""

    def __init__(self, *, composition: Any = None,
                 shutdown_factory: Any = None) -> None:
        self._composition = composition
        self._shutdown_factory = shutdown_factory
        self._lock = threading.Lock()
        self._state = "new"
        self._attempts = 0
        self._stop_attempts = 0
        self._app: Any = None
        self._router: Any = None
        self._scheduler: Any = None
        self._composition_installed = False
        self._shutdown_binding: Any = None
        self._shutdown_registered = False
        self._shutdown_required = True
        self._last_error: str | None = None

    # -- lazy real factories (injectable for tests/hosts) ----------
    def _get_composition(self) -> Any:
        if self._composition is None:
            from smartstock.host_composition_wiring import HostComposition
            self._composition = HostComposition()
        return self._composition

    def _make_shutdown(self, config: dict, steps: Any,
                       in_flight: Any) -> Any:
        if self._shutdown_binding is not None:
            return self._shutdown_binding
        factory = self._shutdown_factory
        if factory is None:
            from smartstock.shutdown_wiring import ShutdownBinding
            factory = ShutdownBinding
        self._shutdown_binding = factory(
            config, steps, in_flight=in_flight)
        return self._shutdown_binding

    # -- start ------------------------------------------------------
    def start(self, app: Any, site_config: Any, handlers: Any, *,
              router: Any = None, scheduler: Any = None,
              scenarios_provider: Any = None, dispatch: Any = None,
              register_shutdown: Any = None, stop_steps: Any = None,
              in_flight: Any = None) -> dict[str, Any]:
        with self._lock:
            if self._state == "running":
                if app is self._app and router is self._router \
                        and scheduler is self._scheduler:
                    return {"ok": True, "preview_only": True,
                            "already_started": True,
                            "human_acceptance_required": True,
                            **self._counts()}
                return self._fail("lifecycle_already_started", 409)
            if self._state in ("stopping", "stopped"):
                return self._fail("lifecycle_already_stopped", 409)
            if self._app is not None and (
                    app is not self._app
                    or (self._router is not None
                        and router is not self._router)
                    or (self._scheduler is not None
                        and scheduler is not self._scheduler)):
                return self._fail("lifecycle_host_changed", 409)
            self._attempts += 1
            config = _resolve_config(site_config)
            if config is None:
                return self._fail("lifecycle_config_unavailable")
            if not _section_enabled(config, _CONFIG_KEY):
                return self._fail("lifecycle_not_configured")
            want_shutdown = _shutdown_required(config)
            if want_shutdown is None:
                return self._fail("lifecycle_not_configured")
            # Preflight: no side effect until every required layer
            # is configured against this same resolved config.
            if app is None or not _section_enabled(
                    config, "smartstock_host_composition"):
                return self._fail("lifecycle_composition_not_configured")
            if want_shutdown and (
                    not _shutdown_settings_valid(config)
                    or not _steps_valid(stop_steps)
                    or not callable(register_shutdown)
                    or (in_flight is not None
                        and not callable(in_flight))):
                return self._fail("lifecycle_shutdown_not_configured")

            self._app = app
            self._router = router
            self._scheduler = scheduler
            self._shutdown_required = want_shutdown
            if not self._composition_installed:
                composition = self._get_composition()
                result = self._call(lambda: composition.install(
                    app, config, handlers, router=router,
                    scheduler=scheduler,
                    scenarios_provider=scenarios_provider,
                    dispatch=dispatch))
                if result.get("ok") is not True:
                    return self._partial(result, "composition")
                self._composition_installed = True
            if want_shutdown and not self._shutdown_registered:
                binding = self._make_shutdown(
                    config, stop_steps, in_flight)
                result = self._call(
                    lambda: binding.register(register_shutdown))
                if result.get("ok") is not True:
                    return self._partial(result, "shutdown")
                self._shutdown_registered = True
            self._state = "running"
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_started": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    # -- stop -------------------------------------------------------
    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._state == "stopped":
                return {"ok": True, "preview_only": True,
                        "already_stopped": True,
                        "human_acceptance_required": True,
                        **self._counts()}
            if self._state == "new" or not self._composition_installed:
                return self._fail("lifecycle_not_started", 409)
            self._stop_attempts += 1
            self._state = "stopping"
            if self._shutdown_binding is None:
                # Shutdown was explicitly opted out at start: nothing
                # was registered, so stopping is a disclosed no-op.
                self._state = "stopped"
                self._last_error = None
                return {"ok": True, "preview_only": True,
                        "already_stopped": False,
                        "shutdown_opted_out": True,
                        "human_acceptance_required": True,
                        **self._counts()}
            result = self._call(self._shutdown_binding.shutdown)
            if result.get("ok") is not True:
                code = result.get("error")
                code = code if isinstance(code, str) \
                    else "lifecycle_stop_failed"
                return self._fail(code, result.get("status", 503))
            self._state = "stopped"
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_stopped": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    @staticmethod
    def _call(fn: Any) -> dict[str, Any]:
        try:
            result = fn()
        except Exception:
            return {"ok": False, "error": "lifecycle_step_failed",
                    "status": 503}
        return result if isinstance(result, dict) else {
            "ok": False, "error": "lifecycle_step_failed",
            "status": 503}

    def _partial(self, result: dict, step: str) -> dict[str, Any]:
        code = result.get("error")
        code = code if isinstance(code, str) else "lifecycle_failed"
        self._last_error = code
        return {**_error(code, result.get("status", 503)),
                "failed_step": step, **self._counts()}

    def _fail(self, code: str, status: int = 503) -> dict[str, Any]:
        self._last_error = code
        return {**_error(code, status), **self._counts()}

    def _counts(self) -> dict[str, Any]:
        return {"state": self._state,
                "composition_installed": self._composition_installed,
                "shutdown_required": self._shutdown_required,
                "shutdown_registered": self._shutdown_registered,
                "attempts": self._attempts,
                "stop_attempts": self._stop_attempts}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"ok": True, "preview_only": True,
                    "human_acceptance_required": True,
                    "last_error": self._last_error,
                    **self._counts()}
