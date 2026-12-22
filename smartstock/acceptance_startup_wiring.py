"""Deployed-host startup composition for human acceptance (#35).

``acceptance_host_wiring.AcceptanceHost`` binds the acceptance
composition to one host config loader, but a deployed host still had
to decide when to instantiate it, restore any persisted decision,
publish it where the rest of startup can find it, and make sure a
second startup path could not quietly replace it.  This module is
that startup step, fail-closed:

- Startup is opt-in from host configuration only: the loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable) must return a mapping whose
  ``smartstock_acceptance_startup`` section is exactly
  ``{"enabled": True}``.  Missing, disabled or malformed sections
  refuse before anything is constructed or registered; the section
  is never taken from argv, requests or submission payloads.
- ``start()`` constructs the ``AcceptanceHost`` exactly once,
  restores the persisted record once so a restart surfaces the prior
  decision immediately, and registers the host in a host-owned
  mutable registry under one fixed key.  A registry that already
  holds a different object under that key is a conflict -- the
  existing binding is never replaced.  A failed start (bad config,
  construction or restore failure) registers nothing and is not
  latched, so the operator can fix the cause and retry; coded
  component errors pass through unchanged, anything else becomes a
  generic coded error with no config detail.
- ``start()`` again while running is an idempotent replay: it
  returns status without reconstructing, re-restoring or
  re-registering.  ``record``/``restore``/``refresh`` delegate only
  while running; before start and after stop they refuse.
- ``stop()`` unregisters only this startup's own host object and is
  idempotent; a stopped startup cannot be restarted (a process
  restart builds a fresh one), so acceptance can never be rebound
  to new settings inside one process lifetime.
- ``status`` is counts/state only (no names, paths or config
  values), and startup, recording or restoring acceptance still
  never authorises a launch.
"""

from __future__ import annotations

import threading
from typing import Mapping, MutableMapping

try:  # Package import on a deployed host.
    from smartstock.acceptance_host_wiring import AcceptanceHost
except ImportError:  # Flat import in isolated unit runs.
    from acceptance_host_wiring import AcceptanceHost  # type: ignore

__all__ = ["AcceptanceStartupError", "AcceptanceStartup", "REGISTRY_KEY"]

REGISTRY_KEY = "smartstock_acceptance_host"
_SECTION = "smartstock_acceptance_startup"


class AcceptanceStartupError(Exception):
    """Coded, generic startup refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceStartupError(fallback)


class AcceptanceStartup:
    """One AcceptanceHost instantiated as part of host startup."""

    def __init__(self, registry, config_loader, host_factory=None) -> None:
        if not isinstance(registry, MutableMapping):
            raise AcceptanceStartupError("acceptance_startup_not_configured")
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceStartupError("acceptance_startup_not_configured")
        if host_factory is not None and not callable(host_factory):
            raise AcceptanceStartupError("acceptance_startup_not_configured")
        self._registry = registry
        self._loader = config_loader
        self._load = load
        self._factory = host_factory if host_factory is not None else AcceptanceHost
        self._lock = threading.Lock()
        self._host = None
        self._state = "not_started"  # not_started | running | stopped
        self._starts = 0
        self._start_replays = 0
        self._failed_starts = 0
        self._restored_at_start = False
        self._stops = 0

    def _check_enabled(self) -> None:
        try:
            config = self._load()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_startup_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceStartupError("acceptance_startup_config_invalid")
        section = config.get(_SECTION)
        if (
            not isinstance(section, Mapping)
            or set(section) != {"enabled"}
            or section["enabled"] is not True
        ):
            raise AcceptanceStartupError("acceptance_startup_not_enabled")

    def start(self) -> dict:
        """Instantiate, restore and register the host exactly once."""
        with self._lock:
            if self._state == "running":
                self._start_replays += 1
                return self._status_locked()
            if self._state == "stopped":
                raise AcceptanceStartupError("acceptance_startup_stopped")
            try:
                self._check_enabled()
                existing = self._registry.get(REGISTRY_KEY)
                if existing is not None:
                    raise AcceptanceStartupError(
                        "acceptance_startup_already_registered"
                    )
                host = self._factory(self._loader)
                restored = host.restore()
            except Exception as exc:
                self._failed_starts += 1
                raise _coded(exc, "acceptance_startup_failed") from None
            self._registry[REGISTRY_KEY] = host
            self._host = host
            self._restored_at_start = restored is not None
            self._starts += 1
            self._state = "running"
            return self._status_locked()

    def stop(self) -> dict:
        """Unregister this startup's host; idempotent, no restart."""
        with self._lock:
            if self._state == "running":
                if self._registry.get(REGISTRY_KEY) is self._host:
                    del self._registry[REGISTRY_KEY]
                self._host = None
                self._stops += 1
            self._state = "stopped"
            return self._status_locked()

    def _running_host(self):
        if self._state != "running" or self._host is None:
            raise AcceptanceStartupError("acceptance_startup_not_running")
        return self._host

    def record(self, submission: Mapping | None) -> dict:
        """Record one human decision through the started host."""
        with self._lock:
            return self._running_host().record(submission)

    def restore(self) -> dict | None:
        """The persisted record, through the started host."""
        with self._lock:
            return self._running_host().restore()

    def refresh(self) -> dict:
        """Refuse acceptance config changes since startup."""
        with self._lock:
            return self._running_host().refresh()

    def status(self) -> dict:
        """Counts/state only; names, paths and config never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        inner = self._host.status() if self._host is not None else {}
        return {
            "state": self._state,
            "registered": (
                self._host is not None
                and self._registry.get(REGISTRY_KEY) is self._host
            ),
            "starts": self._starts,
            "start_replays": self._start_replays,
            "failed_starts": self._failed_starts,
            "restored_at_start": self._restored_at_start,
            "stops": self._stops,
            "candidate_revision": inner.get("candidate_revision"),
            "recorded": bool(inner.get("recorded")),
            "decision": inner.get("decision"),
            "records": inner.get("records", 0),
            "replays": inner.get("replays", 0),
            "launch_authorised": False,
            "human_acceptance_required": inner.get(
                "human_acceptance_required", True
            ),
        }
