"""Read-only readiness probe over acceptance hooks (#35).

``acceptance_hooks_wiring.AcceptanceHooks`` binds acceptance to the
deployed host's startup/shutdown events, but an operator rehearsing
a deployment had no single fail-closed answer to "is acceptance
actually installed right now?" -- only a status dict to eyeball,
whose candidate revision and decision fields should not leak into
health output.  This probe is that answer, read-only:

- Opt-in from host configuration only: the loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable) must return a mapping whose
  ``smartstock_acceptance_probe`` section has ``enabled`` exactly
  ``True`` and only the optional strict booleans
  ``require_installed`` / ``require_restored`` (both default
  ``True``).  Anything else is refused before the hooks are read.
- ``probe()`` only calls ``hooks.status()``; it never registers,
  installs, records or otherwise mutates.  A status that is not a
  mapping, has an unknown state, non-integer/negative counters,
  non-boolean flags, ``launch_authorised`` not exactly ``False`` or
  ``human_acceptance_required`` not exactly ``True`` is reported
  not-ready with a coded reason instead of being trusted.
- Readiness requires: no failed registrations/startups/shutdowns
  outstanding in the counters, both hooks registered, and -- when
  required -- state ``installed``, the entrypoint registered, and
  the record restored at start.  ``shut_down``/``unregistered``
  are never ready.
- The result is state/reasons/counts only: candidate revision,
  decision and config values are never returned, and a ready probe
  still never authorises a launch.
"""

from __future__ import annotations

import threading
from typing import Mapping

__all__ = ["AcceptanceProbeError", "AcceptanceProbe"]

_SECTION = "smartstock_acceptance_probe"
_STATES = frozenset(
    {"not_registered", "registered", "installed", "shut_down",
     "unregistered"}
)
_COUNTERS = (
    "registrations", "registration_replays", "failed_registrations",
    "startups", "failed_startups", "shutdowns", "failed_shutdowns",
    "unregistrations", "hooks_registered",
)
_FLAGS = ("registered", "restored_at_start", "recorded")
_UNAVAILABLE = object()


class AcceptanceProbeError(Exception):
    """Coded, generic probe refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceProbeError(fallback)


class AcceptanceProbe:
    """Fail-closed, read-only readiness over one AcceptanceHooks."""

    def __init__(self, hooks, config_loader) -> None:
        if not callable(getattr(hooks, "status", None)):
            raise AcceptanceProbeError(
                "acceptance_probe_not_configured"
            )
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceProbeError(
                "acceptance_probe_not_configured"
            )
        self._hooks = hooks
        self._load = load
        self._lock = threading.Lock()
        self._probes = 0
        self._ready_probes = 0
        self._not_ready_probes = 0

    def _requirements(self) -> tuple:
        try:
            config = self._load()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_probe_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceProbeError(
                "acceptance_probe_config_invalid"
            )
        section = config.get(_SECTION)
        if not isinstance(section, Mapping) or not (
            {"enabled"} <= set(section)
            <= {"enabled", "require_installed", "require_restored"}
        ) or section["enabled"] is not True:
            raise AcceptanceProbeError(
                "acceptance_probe_not_enabled"
            )
        requirements = []
        for key in ("require_installed", "require_restored"):
            value = section.get(key, True)
            if value is not True and value is not False:
                raise AcceptanceProbeError(
                    "acceptance_probe_config_invalid"
                )
            requirements.append(value)
        return tuple(requirements)

    def probe(self) -> dict:
        """Return ready/not-ready with coded reasons; never mutates."""
        with self._lock:
            require_installed, require_restored = self._requirements()
            reasons = []
            status = _UNAVAILABLE
            try:
                status = self._hooks.status()
            except Exception:
                reasons.append("status_unavailable")
            state = None
            counters = {}
            flags = {}
            if status is not _UNAVAILABLE:
                if not isinstance(status, Mapping):
                    reasons.append("status_invalid")
                else:
                    state = status.get("state")
                    if state not in _STATES:
                        reasons.append("status_invalid")
                        state = None
                    for name in _COUNTERS:
                        value = status.get(name)
                        if (
                            isinstance(value, bool)
                            or not isinstance(value, int)
                            or value < 0
                        ):
                            reasons.append("status_invalid")
                            break
                        counters[name] = value
                    for name in _FLAGS:
                        value = status.get(name)
                        if value is not True and value is not False:
                            reasons.append("status_invalid")
                            break
                        flags[name] = value
                    if status.get("launch_authorised") is not False:
                        reasons.append("status_invalid")
                    if (
                        status.get("human_acceptance_required")
                        is not True
                    ):
                        reasons.append("status_invalid")
            if not reasons:
                if state in ("shut_down", "unregistered"):
                    reasons.append("hooks_" + state)
                if counters["hooks_registered"] != 2:
                    reasons.append("hooks_not_registered")
                if counters["failed_registrations"]:
                    reasons.append("registration_failed")
                if counters["failed_startups"]:
                    reasons.append("startup_failed")
                if counters["failed_shutdowns"]:
                    reasons.append("shutdown_failed")
                if require_installed:
                    if state != "installed":
                        reasons.append("not_installed")
                    if not flags["registered"]:
                        reasons.append("entrypoint_not_registered")
                if require_restored and not flags["restored_at_start"]:
                    reasons.append("not_restored_at_start")
            reasons = sorted(set(reasons))
            ready = not reasons
            self._probes += 1
            if ready:
                self._ready_probes += 1
            else:
                self._not_ready_probes += 1
            return {
                "ready": ready,
                "state": state,
                "reasons": reasons,
                "hooks_registered": counters.get("hooks_registered"),
                "recorded": flags.get("recorded"),
                "probes": self._probes,
                "ready_probes": self._ready_probes,
                "not_ready_probes": self._not_ready_probes,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }

    def status(self) -> dict:
        """Counts only; config and hook detail never returned."""
        with self._lock:
            return {
                "probes": self._probes,
                "ready_probes": self._ready_probes,
                "not_ready_probes": self._not_ready_probes,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
