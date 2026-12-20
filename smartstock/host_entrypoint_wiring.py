"""Deployed-host entrypoint shim for SmartStock preview (#35).

The one call a deployed host makes from its own startup code::

    from smartstock.host_entrypoint_wiring import install
    install(app, site_config, handlers)

Until now the host had to construct ``HostStartup`` itself and keep
the instance around; nothing stopped two startup paths from building
two compositions against two app objects.

* the entrypoint needs its own explicit host config --
  ``smartstock_host_entrypoint`` with ``enabled`` exactly ``True`` --
  on top of every lower-layer config; a payload can never enable it,
  and the config is re-checked from the same resolved dict the
  composition will use, so entrypoint and composition cannot split;
* installation is exactly-once per entrypoint and serialised: a
  second call with the *same* app object is a no-op report, a call
  with a *different* app object is refused instead of silently
  booting a second preview stack;
* a failed install is not latched -- the host may fix its config and
  call again; only a successful install latches;
* ``wrap_app_factory`` covers hosts that build their app through a
  factory: the factory runs at most once, the built app is installed
  into, and the same app object is returned on every call; factory
  failures surface as a generic error, never the exception text;
* ``run_scheduled_rehearsal`` is the scheduler-facing delegate: it
  refuses until installation succeeded, then forwards to the composed
  rehearsal-and-persist path unchanged;
* status is counts/booleans only -- never paths, config values,
  handlers or secrets.

Preview-only: no business writes; evidence bundles remain the only
thing persisted, through the already-guarded store.
"""

from __future__ import annotations

import threading
from typing import Any

from smartstock.startup_composition_wiring import HostStartup

_CONFIG_KEY = "smartstock_host_entrypoint"


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True,
            "human_acceptance_required": True}


def _entrypoint_enabled(site_config: Any) -> bool:
    """Explicit host opt-in, else False (fail closed)."""
    if not isinstance(site_config, dict):
        return False
    config = site_config.get(_CONFIG_KEY)
    return isinstance(config, dict) and config.get("enabled") is True


def _resolve_config(value: Any) -> dict | None:
    """A host config dict, or a zero-arg host provider returning one."""
    if callable(value):
        try:
            value = value()
        except Exception:
            return None
    return value if isinstance(value, dict) else None


class HostEntrypoint:
    """Exactly-once deployed-host installation of the preview stack."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts = 0
        self._installed = False
        self._app: Any = None
        self._startup: HostStartup | None = None
        self._last_error: str | None = None

    def install(self, app: Any, site_config: Any, handlers: Any, *,
                register_shutdown: Any = None) -> dict[str, Any]:
        """Install the composed preview stack into ``app`` once."""
        with self._lock:
            if self._installed:
                if app is self._app:
                    return {"ok": True, "preview_only": True,
                            "already_installed": True,
                            "human_acceptance_required": True,
                            **self._counts()}
                return self._fail("entrypoint_already_installed", 409)
            self._attempts += 1
            if app is None:
                return self._fail("entrypoint_app_unavailable")
            resolved = _resolve_config(site_config)
            if resolved is None:
                return self._fail("entrypoint_config_unavailable")
            if not _entrypoint_enabled(resolved):
                return self._fail("entrypoint_not_configured")
            startup = HostStartup(
                resolved, handlers,
                register_shutdown=register_shutdown)
            result = startup.startup(app)
            if result.get("ok") is not True:
                code = result.get("error")
                return self._fail(
                    code if isinstance(code, str)
                    else "entrypoint_install_failed",
                    result.get("status", 503))
            self._app = app
            self._startup = startup
            self._installed = True
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_installed": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    def wrap_app_factory(self, factory: Any, site_config: Any,
                         handlers: Any, *,
                         register_shutdown: Any = None):
        """Wrap a host app factory: build once, install, reuse app."""
        state: dict[str, Any] = {"app": None, "error": None}

        def wrapped() -> Any:
            with self._lock:
                if state["app"] is not None:
                    return state["app"]
                if not callable(factory):
                    state["error"] = "entrypoint_factory_unavailable"
                    return None
                try:
                    app = factory()
                except Exception:
                    state["error"] = "entrypoint_factory_failed"
                    return None
                if app is None:
                    state["error"] = "entrypoint_factory_failed"
                    return None
            result = self.install(
                app, site_config, handlers,
                register_shutdown=register_shutdown)
            if result.get("ok") is not True:
                state["error"] = result.get("error")
                return None
            with self._lock:
                state["app"] = app
                state["error"] = None
            return app

        wrapped.status = lambda: {  # type: ignore[attr-defined]
            "ok": state["app"] is not None,
            "preview_only": True,
            "human_acceptance_required": True,
            "built": state["app"] is not None,
            "last_error": state["error"],
        }
        return wrapped

    def run_scheduled_rehearsal(self, scenarios: Any,
                                dispatch: Any) -> dict[str, Any]:
        """Scheduler delegate; refuses until installation succeeded."""
        with self._lock:
            startup = self._startup if self._installed else None
        if startup is None:
            return _error("entrypoint_not_installed")
        return startup.run_rehearsal_and_persist(scenarios, dispatch)

    def _counts(self) -> dict[str, Any]:
        status = self._startup.status() if self._startup else {}
        return {
            "booted": status.get("booted") is True,
            "route_count": status.get("route_count") or 0,
            "evidence_store_configured":
                status.get("evidence_store_configured") is True,
            "rehearsal_configured":
                status.get("rehearsal_configured") is True,
        }

    def _fail(self, code: str, status: int = 503) -> dict[str, Any]:
        self._last_error = code
        return _error(code, status)

    def status(self) -> dict[str, Any]:
        """Counts/booleans only; no paths or config values."""
        with self._lock:
            installed = self._installed
            attempts = self._attempts
            last_error = self._last_error
            counts = self._counts() if installed else {
                "booted": False, "route_count": 0,
                "evidence_store_configured": False,
                "rehearsal_configured": False}
        return {"ok": True, "preview_only": True,
                "human_acceptance_required": True,
                "installed": installed, "attempts": attempts,
                "last_error": last_error, **counts}


_ENTRYPOINT = HostEntrypoint()


def install(app: Any, site_config: Any, handlers: Any, *,
            register_shutdown: Any = None) -> dict[str, Any]:
    """Install into the deployed host app (module-level singleton)."""
    return _ENTRYPOINT.install(
        app, site_config, handlers,
        register_shutdown=register_shutdown)


def wrap_app_factory(factory: Any, site_config: Any, handlers: Any, *,
                     register_shutdown: Any = None):
    """Wrap the deployed host's app factory (module singleton)."""
    return _ENTRYPOINT.wrap_app_factory(
        factory, site_config, handlers,
        register_shutdown=register_shutdown)


def run_scheduled_rehearsal(scenarios: Any,
                            dispatch: Any) -> dict[str, Any]:
    """Run a scheduled rehearsal through the installed entrypoint."""
    return _ENTRYPOINT.run_scheduled_rehearsal(scenarios, dispatch)


def entrypoint_status() -> dict[str, Any]:
    """Counts/booleans only status of the module entrypoint."""
    return _ENTRYPOINT.status()
