"""Deployed-host startup/shutdown hook binding for acceptance (#35).

``acceptance_entrypoint_wiring.AcceptanceEntrypoint`` is the one call
the deployed host makes, but nothing yet bound that call to the
host's own startup and shutdown events, so a host could register the
entrypoint and still forget to install it (or install it and never
drain it on shutdown).  This binding is that registration, fail-closed:

- Opt-in from host configuration only: the loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable) must return a mapping whose
  ``smartstock_acceptance_hooks`` section is exactly
  ``{"enabled": True}``.  It is checked before anything is
  registered, so a misconfigured host registers no hooks at all.
- The host supplies ``register_hook(event, handler)`` returning an
  unregister callable; event names are fixed (``"startup"`` then
  ``"shutdown"``) and never come from request data.  A registrar
  that returns no unregister callable, or fails on the second hook,
  rolls the first registration back and registers nothing net.
- ``register()`` is exactly-once; replaying it registers nothing
  again.  A failed registration is not latched and may be retried.
- The startup handler resolves the app through the host-supplied
  zero-argument ``app_provider`` at startup time (never at
  registration time) and calls ``entrypoint.install(app)``; a
  startup failure propagates as a coded, generic error so the host
  fails its own startup rather than serving without acceptance.
  Replaying startup delegates to the entrypoint, whose same-app
  replay / different-app refusal rules apply unchanged.
- The shutdown handler calls ``entrypoint.uninstall()``; a failed
  shutdown propagates coded and may be retried by the host.  Once
  shutdown completes, startup is terminally refused in-process.
- ``unregister()`` removes both hooks in reverse order, but only
  while not installed, so hooks can never be dropped out from under
  a running coordinator and orphan it.  ``status`` is counts/state
  only, and binding the hooks still never authorises a launch.
"""

from __future__ import annotations

import threading
from typing import Mapping

__all__ = [
    "AcceptanceHooksError",
    "AcceptanceHooks",
    "STARTUP_EVENT",
    "SHUTDOWN_EVENT",
]

STARTUP_EVENT = "startup"
SHUTDOWN_EVENT = "shutdown"
_SECTION = "smartstock_acceptance_hooks"


class AcceptanceHooksError(Exception):
    """Coded, generic hook-binding refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceHooksError(fallback)


class AcceptanceHooks:
    """Bind one acceptance entrypoint to host startup/shutdown."""

    def __init__(
        self, entrypoint, config_loader, register_hook, app_provider,
    ) -> None:
        for name in ("install", "uninstall", "status"):
            if not callable(getattr(entrypoint, name, None)):
                raise AcceptanceHooksError(
                    "acceptance_hooks_not_configured"
                )
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None or not callable(register_hook) \
                or not callable(app_provider):
            raise AcceptanceHooksError(
                "acceptance_hooks_not_configured"
            )
        self._entrypoint = entrypoint
        self._load = load
        self._register_hook = register_hook
        self._app_provider = app_provider
        self._lock = threading.Lock()
        self._state = "not_registered"
        # not_registered | registered | installed | shut_down
        # | unregistered
        self._unregisters = []
        self._registrations = 0
        self._registration_replays = 0
        self._failed_registrations = 0
        self._startups = 0
        self._failed_startups = 0
        self._shutdowns = 0
        self._failed_shutdowns = 0
        self._unregistrations = 0

    def _check_enabled(self) -> None:
        try:
            config = self._load()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_hooks_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceHooksError(
                "acceptance_hooks_config_invalid"
            )
        section = config.get(_SECTION)
        if (
            not isinstance(section, Mapping)
            or set(section) != {"enabled"}
            or section["enabled"] is not True
        ):
            raise AcceptanceHooksError(
                "acceptance_hooks_not_enabled"
            )

    def register(self) -> dict:
        """Register startup then shutdown hooks, exactly once."""
        with self._lock:
            if self._state in ("registered", "installed"):
                self._registration_replays += 1
                return self._status_locked()
            if self._state in ("shut_down", "unregistered"):
                raise AcceptanceHooksError(
                    "acceptance_hooks_unregistered"
                )
            unregisters = []
            try:
                self._check_enabled()
                for event, handler in (
                    (STARTUP_EVENT, self._on_startup),
                    (SHUTDOWN_EVENT, self._on_shutdown),
                ):
                    unregister = self._register_hook(event, handler)
                    if not callable(unregister):
                        raise AcceptanceHooksError(
                            "acceptance_hooks_register_failed"
                        )
                    unregisters.append(unregister)
            except Exception as exc:
                for unregister in reversed(unregisters):
                    try:
                        unregister()
                    except Exception:
                        pass
                self._failed_registrations += 1
                raise _coded(
                    exc, "acceptance_hooks_register_failed"
                ) from None
            self._unregisters = unregisters
            self._registrations += 1
            self._state = "registered"
            return self._status_locked()

    def unregister(self) -> dict:
        """Remove both hooks (reverse order) while not installed."""
        with self._lock:
            if self._state == "unregistered":
                return self._status_locked()
            if self._state == "installed":
                raise AcceptanceHooksError(
                    "acceptance_hooks_installed"
                )
            for unregister in reversed(self._unregisters):
                try:
                    unregister()
                except Exception as exc:
                    raise _coded(
                        exc, "acceptance_hooks_unregister_failed"
                    ) from None
            self._unregisters = []
            self._unregistrations += 1
            self._state = "unregistered"
            return self._status_locked()

    def _on_startup(self) -> dict:
        """Host startup: resolve the app now and install."""
        with self._lock:
            if self._state == "shut_down":
                raise AcceptanceHooksError(
                    "acceptance_hooks_shut_down"
                )
            if self._state not in ("registered", "installed"):
                raise AcceptanceHooksError(
                    "acceptance_hooks_not_registered"
                )
            try:
                app = self._app_provider()
                if app is None:
                    raise AcceptanceHooksError(
                        "acceptance_hooks_not_configured"
                    )
                result = self._entrypoint.install(app)
            except Exception as exc:
                self._failed_startups += 1
                raise _coded(
                    exc, "acceptance_hooks_startup_failed"
                ) from None
            self._startups += 1
            self._state = "installed"
            return result

    def _on_shutdown(self) -> dict:
        """Host shutdown: drain and unregister the coordinator."""
        with self._lock:
            if self._state == "shut_down":
                return self._status_locked()
            if self._state not in ("registered", "installed"):
                raise AcceptanceHooksError(
                    "acceptance_hooks_not_registered"
                )
            try:
                result = self._entrypoint.uninstall()
            except Exception as exc:
                self._failed_shutdowns += 1
                raise _coded(
                    exc, "acceptance_hooks_shutdown_failed"
                ) from None
            self._shutdowns += 1
            self._state = "shut_down"
            return result

    def status(self) -> dict:
        """Counts/state only; names, paths and config never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        inner = {}
        try:
            inner = self._entrypoint.status()
        except Exception:
            inner = {}
        if not isinstance(inner, Mapping):
            inner = {}
        return {
            "state": self._state,
            "registrations": self._registrations,
            "registration_replays": self._registration_replays,
            "failed_registrations": self._failed_registrations,
            "startups": self._startups,
            "failed_startups": self._failed_startups,
            "shutdowns": self._shutdowns,
            "failed_shutdowns": self._failed_shutdowns,
            "unregistrations": self._unregistrations,
            "hooks_registered": len(self._unregisters),
            "entrypoint_state": inner.get("state"),
            "registered": bool(inner.get("registered")),
            "restored_at_start": bool(inner.get("restored_at_start")),
            "candidate_revision": inner.get("candidate_revision"),
            "recorded": bool(inner.get("recorded")),
            "decision": inner.get("decision"),
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
