"""Deployed-host health-route registration for acceptance (#35).

``acceptance_health_wiring.AcceptanceHealth`` is a health-shaped
component and ``health_wiring.HealthBinding`` serves sanitised
components on the host health route, but nothing composed the two:
a host wiring them by hand could register acceptance under a
misleading name, serve it while one of the three opt-ins was off,
or rebuild the binding per request so exactly-once registration
meant nothing.  This binding is that composition, fail-closed:

- Opt-in from host configuration only, loaded once at
  construction: ``smartstock_acceptance_health_route``,
  ``smartstock_acceptance_health`` and ``smartstock_health`` must
  each be exactly ``{"enabled": True}``.  Anything else is refused
  with a coded error before the probe or a router is touched, so
  a partially configured host never serves a healthy-looking
  acceptance component.  The loaded mapping is copied, so later
  mutation of the host's dict cannot widen the opt-in; the
  acceptance component still re-checks its own section through
  the loader on every probe.
- The component is registered under the fixed name ``acceptance``
  and is the route's only provider, so overall health is exactly
  acceptance readiness: ready probe -> 200, anything else -> 503
  degraded.  ``handle``/``register`` delegate to the one
  ``HealthBinding`` built at construction, preserving its
  GET/HEAD-only, non-Guest, sanitised, no-store and exactly-once
  registration semantics (same router replays, a different router
  is refused, failed registration is not latched).
- ``require_ready_for_rehearsal`` delegates to the acceptance
  component's gate, so route health and the rehearsal gate can
  never disagree about readiness.  Even a ready gate never
  authorises a launch; human acceptance is always required.
"""

from __future__ import annotations

import threading
from typing import Mapping

from smartstock.acceptance_health_wiring import AcceptanceHealth
from smartstock.health_wiring import HealthBinding

__all__ = ["AcceptanceHealthRouteError", "AcceptanceHealthRoute"]

_SECTIONS = (
    "smartstock_acceptance_health_route",
    "smartstock_acceptance_health",
    "smartstock_health",
)
_COMPONENT = "acceptance"


class AcceptanceHealthRouteError(Exception):
    """Coded, generic route refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _exactly_enabled(config, section: str) -> bool:
    value = config.get(section)
    return (
        isinstance(value, Mapping)
        and set(value) == {"enabled"}
        and value["enabled"] is True
    )


class AcceptanceHealthRoute:
    """Acceptance component served on the host health route."""

    def __init__(self, probe, config_loader) -> None:
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None or not callable(getattr(probe, "probe", None)):
            raise AcceptanceHealthRouteError(
                "acceptance_health_route_not_configured"
            )
        try:
            config = load()
        except Exception:
            config = None
        if not isinstance(config, Mapping) or not all(
            _exactly_enabled(config, section) for section in _SECTIONS
        ):
            raise AcceptanceHealthRouteError(
                "acceptance_health_route_not_configured"
            )
        # Snapshot only the three opt-in sections, copied, so the
        # binding cannot be widened by later host-dict mutation
        # and no other config value is retained.
        snapshot = {
            section: {"enabled": True} for section in _SECTIONS
        }
        self._acceptance = AcceptanceHealth(probe, config_loader)
        self._binding = HealthBinding(
            snapshot, {_COMPONENT: self._acceptance}
        )
        self._lock = threading.Lock()
        self._handles = 0
        self._registrations = 0

    def handle(self, method="GET", actor=None) -> dict:
        """Serve one health probe; sanitised, never raises."""
        with self._lock:
            self._handles += 1
        result = self._binding.handle(method=method, actor=actor)
        result["launch_authorised"] = False
        return result

    def register(self, router) -> dict:
        """Register on the host router exactly once."""
        result = self._binding.register(router)
        if result.get("ok") and not result.get("already_registered"):
            with self._lock:
                self._registrations += 1
        result["launch_authorised"] = False
        return result

    def require_ready_for_rehearsal(self) -> dict:
        """Same readiness gate the route reports; coded refusal."""
        return self._acceptance.require_ready_for_rehearsal()

    def status(self) -> dict:
        """Counts only; config and probe detail never returned."""
        with self._lock:
            handles = self._handles
            registrations = self._registrations
        acceptance = self._acceptance.status()
        return {
            "handles": handles,
            "registrations": registrations,
            "checks": acceptance["checks"],
            "healthy_checks": acceptance["healthy_checks"],
            "degraded_checks": acceptance["degraded_checks"],
            "gate_refusals": acceptance["gate_refusals"],
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
