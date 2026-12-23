"""One-call deployed-host bootstrap for acceptance (#35).

``acceptance_install_wiring.AcceptanceHostInstall`` installs the
acceptance hooks and health route as one unit, but a deployed host
still had to construct three objects by hand -- ``AcceptanceHooks``,
``AcceptanceHealthRoute`` and the install itself -- and could pass
each a *different* config loader, so one layer could see an enabled
section another layer never saw, or build the route against a
different probe than the hooks' entrypoint.  This bootstrap is that
single construction, fail-closed:

- One loader for every layer: the host supplies the entrypoint,
  probe, hook registrar and app provider plus a single
  ``config_loader`` (``ConfigFileLoader``-shaped ``load()`` or a
  plain zero-argument callable); the same loader object is handed
  to hooks, route and install, so divergent configuration is
  impossible by construction.
- Preflight before anything is built or registered: the loader
  must return a mapping whose ``smartstock_acceptance_bootstrap``
  section is exactly ``{"enabled": True}`` and whose install,
  hooks, health-route, acceptance-health and health sections are
  each exactly ``{"enabled": True}`` too.  A missing or malformed
  section refuses before the registrar or router are touched,
  instead of half-building layers that then disagree.
- ``bootstrap(router)`` builds fresh layers and installs them in
  one call.  It is exactly-once: replaying with the same router
  builds and registers nothing again, a different router is
  refused.  A failed bootstrap (preflight, construction or
  install) latches nothing and may be retried after the host fixes
  the cause; the install layer's own rollback keeps a failed
  attempt from leaving hooks registered.
- ``uninstall()`` delegates to the install (terminal in-process,
  refused while the coordinator is installed) and is likewise
  terminal here.  ``handle``/``require_ready_for_rehearsal``
  delegate only while bootstrapped and fail closed otherwise,
  without touching the route.
- ``status`` is counts/state only; candidate revision and decision
  are never copied.  Bootstrapping still never authorises a
  launch; human acceptance is always required, and the real
  deployed-host call, rehearsal and acceptance remain human work.
"""

from __future__ import annotations

import threading
from typing import Mapping

from smartstock.acceptance_health_route_wiring import (
    AcceptanceHealthRoute,
)
from smartstock.acceptance_hooks_wiring import AcceptanceHooks
from smartstock.acceptance_install_wiring import AcceptanceHostInstall

__all__ = ["AcceptanceBootstrapError", "AcceptanceBootstrap"]

_REQUIRED_SECTIONS = (
    "smartstock_acceptance_bootstrap",
    "smartstock_acceptance_install",
    "smartstock_acceptance_hooks",
    "smartstock_acceptance_health_route",
    "smartstock_acceptance_health",
    "smartstock_health",
)


class AcceptanceBootstrapError(Exception):
    """Coded, generic bootstrap refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceBootstrapError(fallback)


class AcceptanceBootstrap:
    """Build and install acceptance layers from host primitives."""

    def __init__(
        self, entrypoint, probe, register_hook, app_provider,
        config_loader,
    ) -> None:
        for name in ("install", "uninstall", "status"):
            if not callable(getattr(entrypoint, name, None)):
                raise AcceptanceBootstrapError(
                    "acceptance_bootstrap_not_configured"
                )
        if not callable(getattr(probe, "probe", None)):
            raise AcceptanceBootstrapError(
                "acceptance_bootstrap_not_configured"
            )
        if not callable(register_hook) or not callable(app_provider):
            raise AcceptanceBootstrapError(
                "acceptance_bootstrap_not_configured"
            )
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceBootstrapError(
                "acceptance_bootstrap_not_configured"
            )
        self._entrypoint = entrypoint
        self._probe = probe
        self._register_hook = register_hook
        self._app_provider = app_provider
        self._config_loader = config_loader
        self._load = load
        self._lock = threading.Lock()
        self._state = "not_bootstrapped"
        # not_bootstrapped | bootstrapped | uninstalled
        self._router = None
        self._install = None
        self._bootstraps = 0
        self._bootstrap_replays = 0
        self._failed_bootstraps = 0
        self._uninstalls = 0
        self._failed_uninstalls = 0

    def _preflight(self) -> None:
        try:
            config = self._load()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_bootstrap_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceBootstrapError(
                "acceptance_bootstrap_config_invalid"
            )
        for section in _REQUIRED_SECTIONS:
            value = config.get(section)
            if (
                not isinstance(value, Mapping)
                or set(value) != {"enabled"}
                or value["enabled"] is not True
            ):
                raise AcceptanceBootstrapError(
                    "acceptance_bootstrap_not_enabled"
                )

    def bootstrap(self, router) -> dict:
        """Preflight, build all layers on one loader, install once."""
        with self._lock:
            if self._state == "bootstrapped":
                if router is not self._router:
                    raise AcceptanceBootstrapError(
                        "acceptance_bootstrap_router_conflict"
                    )
                self._bootstrap_replays += 1
                return self._status_locked()
            if self._state == "uninstalled":
                raise AcceptanceBootstrapError(
                    "acceptance_bootstrap_uninstalled"
                )
            if not callable(getattr(router, "add_route", None)):
                raise AcceptanceBootstrapError(
                    "acceptance_bootstrap_router_unavailable"
                )
            try:
                self._preflight()
                hooks = AcceptanceHooks(
                    self._entrypoint, self._config_loader,
                    self._register_hook, self._app_provider,
                )
                route = AcceptanceHealthRoute(
                    self._probe, self._config_loader
                )
                install = AcceptanceHostInstall(
                    hooks, route, self._config_loader
                )
                install.install(router)
            except Exception as exc:
                self._failed_bootstraps += 1
                raise _coded(
                    exc, "acceptance_bootstrap_failed"
                ) from None
            self._install = install
            self._router = router
            self._bootstraps += 1
            self._state = "bootstrapped"
            return self._status_locked()

    def uninstall(self) -> dict:
        """Uninstall via the composed install; terminal here too."""
        with self._lock:
            if self._state != "bootstrapped":
                return self._status_locked()
            try:
                self._install.uninstall()
            except Exception as exc:
                self._failed_uninstalls += 1
                raise _coded(
                    exc, "acceptance_bootstrap_uninstall_failed"
                ) from None
            self._uninstalls += 1
            self._router = None
            self._state = "uninstalled"
            return self._status_locked()

    def handle(self, method="GET", actor=None) -> dict:
        """Serve health only while bootstrapped; never raises."""
        with self._lock:
            install = self._install \
                if self._state == "bootstrapped" else None
        if install is None:
            return {
                "ok": False,
                "status": 503,
                "health": "degraded",
                "error": "acceptance_bootstrap_not_bootstrapped",
                "headers": {
                    "Cache-Control": "no-store",
                    "Content-Type": "application/json",
                    "X-Content-Type-Options": "nosniff",
                },
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
        return install.handle(method=method, actor=actor)

    def require_ready_for_rehearsal(self) -> dict:
        """Same readiness gate the route reports; coded refusal."""
        with self._lock:
            install = self._install \
                if self._state == "bootstrapped" else None
        if install is None:
            raise AcceptanceBootstrapError(
                "acceptance_bootstrap_not_bootstrapped"
            )
        return install.require_ready_for_rehearsal()

    def status(self) -> dict:
        """Counts/state only; revision/decision never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        install_state = None
        if self._install is not None:
            try:
                inner = self._install.status()
            except Exception:
                inner = {}
            if isinstance(inner, Mapping) \
                    and isinstance(inner.get("state"), str):
                install_state = inner["state"]
        return {
            "state": self._state,
            "install_state": install_state,
            "bootstraps": self._bootstraps,
            "bootstrap_replays": self._bootstrap_replays,
            "failed_bootstraps": self._failed_bootstraps,
            "uninstalls": self._uninstalls,
            "failed_uninstalls": self._failed_uninstalls,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
