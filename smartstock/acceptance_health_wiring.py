"""Health/rehearsal binding for the acceptance probe (#35).

``acceptance_probe_wiring.AcceptanceProbe`` answers "is acceptance
installed right now?", but its result shape (``ready``/``reasons``)
does not match the deployed host health binding
(``health_wiring.HealthBinding``), which only trusts a component
reporting ``ok``/``installed``/``registered`` -- so a ready probe
wired in by hand would still read degraded, and a hand-rolled
adapter could just as easily report healthy on a malformed or
not-ready probe.  This binding is that adapter, fail-closed:

- Opt-in from host configuration only: the loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable) must return a mapping whose
  ``smartstock_acceptance_health`` section is exactly
  ``{"enabled": True}``.  Anything else is refused before the
  probe is read, and ``health_status()`` then reports degraded
  instead of raising into the health route.
- ``health_status()`` only calls ``probe.probe()``; it never
  registers, installs, records or otherwise mutates.  A probe
  result that is not a mapping, has non-boolean ``ready`` (or a
  ``recorded`` that is neither boolean nor ``None``), a reason
  list that is not coded strings, negative
  or boolean counters, ``launch_authorised`` not exactly
  ``False`` or ``human_acceptance_required`` not exactly ``True``
  is reported degraded, never trusted.  ``ready`` with reasons,
  or not-ready without reasons, is likewise degraded: the two
  must agree.
- The component dict is health-shaped and leak-free: ``ok`` is
  exactly the probe's ``ready``, ``installed`` only when the
  probe state is ``installed``, ``registered`` only when both
  hooks are registered, reasons are reduced to a count, and
  candidate revision / decision / config values never appear.
- ``require_ready_for_rehearsal()`` is the same check as a gate:
  it returns the counts-only status when ready and raises a coded
  ``AcceptanceHealthError`` otherwise, so a rehearsal cannot
  start against acceptance that is not actually installed.  Even
  a ready gate never authorises a launch.
"""

from __future__ import annotations

import re
import threading
from typing import Mapping

__all__ = ["AcceptanceHealthError", "AcceptanceHealth"]

_SECTION = "smartstock_acceptance_health"
_STATES = frozenset(
    {"not_registered", "registered", "installed", "shut_down",
     "unregistered"}
)
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class AcceptanceHealthError(Exception):
    """Coded, generic health refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _is_count(value) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 0
    )


class AcceptanceHealth:
    """Fail-closed health component + rehearsal gate over a probe."""

    def __init__(self, probe, config_loader) -> None:
        if not callable(getattr(probe, "probe", None)):
            raise AcceptanceHealthError(
                "acceptance_health_not_configured"
            )
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceHealthError(
                "acceptance_health_not_configured"
            )
        self._probe = probe
        self._load = load
        self._lock = threading.Lock()
        self._checks = 0
        self._healthy_checks = 0
        self._degraded_checks = 0
        self._gate_refusals = 0

    def _enabled(self) -> bool:
        try:
            config = self._load()
        except Exception:
            return False
        if not isinstance(config, Mapping):
            return False
        section = config.get(_SECTION)
        return (
            isinstance(section, Mapping)
            and set(section) == {"enabled"}
            and section["enabled"] is True
        )

    def _component(self) -> dict:
        """Validated health component; degraded on any doubt."""
        degraded = {
            "ok": False,
            "installed": False,
            "registered": False,
            "ready": False,
            "state": "unknown",
            "status": "degraded",
            "reasons": 0,
            "recorded": False,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
        if not self._enabled():
            return degraded
        try:
            result = self._probe.probe()
        except Exception:
            return degraded
        if not isinstance(result, Mapping):
            return degraded
        ready = result.get("ready")
        recorded = result.get("recorded")
        reasons = result.get("reasons")
        state = result.get("state")
        hooks_registered = result.get("hooks_registered")
        if ready is not True and ready is not False:
            return degraded
        if recorded is not None and recorded is not True \
                and recorded is not False:
            return degraded
        if (
            not isinstance(reasons, list)
            or any(
                not isinstance(reason, str)
                or not _CODE.match(reason)
                for reason in reasons
            )
            or len(set(reasons)) != len(reasons)
        ):
            return degraded
        if ready and reasons:
            return degraded
        if not ready and not reasons:
            return degraded
        if state is not None and state not in _STATES:
            return degraded
        if hooks_registered is not None and not _is_count(
            hooks_registered
        ):
            return degraded
        for name in ("probes", "ready_probes", "not_ready_probes"):
            if not _is_count(result.get(name)):
                return degraded
        if result.get("launch_authorised") is not False:
            return degraded
        if result.get("human_acceptance_required") is not True:
            return degraded
        return {
            "ok": ready,
            "installed": state == "installed",
            "registered": hooks_registered == 2,
            "ready": ready,
            "state": state if state is not None else "unknown",
            "status": "ok" if ready else "degraded",
            "reasons": len(reasons),
            "recorded": recorded is True,
            "probes": result["probes"],
            "ready_probes": result["ready_probes"],
            "not_ready_probes": result["not_ready_probes"],
            "launch_authorised": False,
            "human_acceptance_required": True,
        }

    def health_status(self) -> dict:
        """HealthBinding-shaped component; never raises, never leaks."""
        with self._lock:
            component = self._component()
            self._checks += 1
            if component["ok"]:
                self._healthy_checks += 1
            else:
                self._degraded_checks += 1
            return component

    def require_ready_for_rehearsal(self) -> dict:
        """Gate a rehearsal on a ready probe; coded refusal otherwise."""
        with self._lock:
            component = self._component()
            self._checks += 1
            if not component["ok"]:
                self._degraded_checks += 1
                self._gate_refusals += 1
                raise AcceptanceHealthError(
                    "acceptance_not_ready_for_rehearsal"
                )
            self._healthy_checks += 1
            return {
                "ready": True,
                "state": component["state"],
                "checks": self._checks,
                "healthy_checks": self._healthy_checks,
                "degraded_checks": self._degraded_checks,
                "gate_refusals": self._gate_refusals,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }

    def status(self) -> dict:
        """Counts only; config and probe detail never returned."""
        with self._lock:
            return {
                "checks": self._checks,
                "healthy_checks": self._healthy_checks,
                "degraded_checks": self._degraded_checks,
                "gate_refusals": self._gate_refusals,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
