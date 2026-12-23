"""One-call deployed-host install for acceptance (#35).

``acceptance_hooks_wiring.AcceptanceHooks`` binds acceptance to the
host startup/shutdown events and
``acceptance_health_route_wiring.AcceptanceHealthRoute`` serves its
readiness on the health route, but nothing installed the two
together: a host wiring them by hand could register the health
route without the hooks (serving readiness for a coordinator that
never starts), register the hooks without the route (acceptance
running with no visible health), or register them in an order
where a half-failed install left one side live.  This binding is
that single install, fail-closed:

- Opt-in from host configuration only: the loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable) must return a mapping whose
  ``smartstock_acceptance_install`` section is exactly
  ``{"enabled": True}``.  It is checked at install time, before
  the hooks or the router are touched, on top of every opt-in the
  two composed bindings already enforce themselves.
- Install order is hooks first, then the health route, because
  hooks can be unregistered and a registered route cannot: if
  route registration fails (refused result or raised error), the
  hooks are rolled back, so a failed install leaves nothing net
  registered and may be retried.  If that rollback itself fails,
  the install is ``partial`` and refuses further installs until
  ``uninstall()`` cleans the hooks up -- it never pretends the
  host is clean when it is not.
- ``install(router)`` is exactly-once: replaying it with the same
  router registers nothing again, and a different router is
  refused.  The router shape (callable ``add_route``) is checked
  before the hooks are touched.
- ``uninstall()`` unregisters the hooks (which themselves refuse
  while the coordinator is installed, so a running acceptance can
  never be orphaned) and is terminal in-process, matching the
  hooks' own lifecycle.  The health route stays bound to the
  router -- it has no unregister -- but with the hooks gone its
  probe reports not-ready, so it serves 503 degraded, never a
  stale healthy.
- ``handle``/``require_ready_for_rehearsal`` delegate to the
  health route only while installed; before install (or after
  uninstall) they fail closed without touching the route, so
  route health and the rehearsal gate still cannot disagree.
- ``status`` is counts/state only: the hooks status carries
  candidate revision and decision, and neither is ever copied
  here.  Installing still never authorises a launch; human
  acceptance is always required.
"""

from __future__ import annotations

import threading
from typing import Mapping

__all__ = ["AcceptanceInstallError", "AcceptanceHostInstall"]

_SECTION = "smartstock_acceptance_install"
_HOOK_STATES = frozenset(
    {"not_registered", "registered", "installed", "shut_down",
     "unregistered"}
)


class AcceptanceInstallError(Exception):
    """Coded, generic install refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceInstallError(fallback)


def _count(value) -> int:
    if isinstance(value, int) and not isinstance(value, bool) \
            and value >= 0:
        return value
    return 0


class AcceptanceHostInstall:
    """Install acceptance hooks + health route as one unit."""

    def __init__(self, hooks, health_route, config_loader) -> None:
        for name in ("register", "unregister", "status"):
            if not callable(getattr(hooks, name, None)):
                raise AcceptanceInstallError(
                    "acceptance_install_not_configured"
                )
        for name in ("register", "handle",
                     "require_ready_for_rehearsal", "status"):
            if not callable(getattr(health_route, name, None)):
                raise AcceptanceInstallError(
                    "acceptance_install_not_configured"
                )
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceInstallError(
                "acceptance_install_not_configured"
            )
        self._hooks = hooks
        self._health_route = health_route
        self._load = load
        self._lock = threading.Lock()
        self._state = "not_installed"
        # not_installed | installed | partial | uninstalled
        self._router = None
        self._installs = 0
        self._install_replays = 0
        self._failed_installs = 0
        self._rollbacks = 0
        self._failed_rollbacks = 0
        self._uninstalls = 0
        self._failed_uninstalls = 0

    def _check_enabled(self) -> None:
        try:
            config = self._load()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_install_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceInstallError(
                "acceptance_install_config_invalid"
            )
        section = config.get(_SECTION)
        if (
            not isinstance(section, Mapping)
            or set(section) != {"enabled"}
            or section["enabled"] is not True
        ):
            raise AcceptanceInstallError(
                "acceptance_install_not_enabled"
            )

    def install(self, router) -> dict:
        """Register hooks then health route, exactly once."""
        with self._lock:
            if self._state == "installed":
                if router is not self._router:
                    raise AcceptanceInstallError(
                        "acceptance_install_router_conflict"
                    )
                self._install_replays += 1
                return self._status_locked()
            if self._state == "partial":
                raise AcceptanceInstallError(
                    "acceptance_install_partial"
                )
            if self._state == "uninstalled":
                raise AcceptanceInstallError(
                    "acceptance_install_uninstalled"
                )
            if not callable(getattr(router, "add_route", None)):
                raise AcceptanceInstallError(
                    "acceptance_install_router_unavailable"
                )
            try:
                self._check_enabled()
                self._hooks.register()
            except Exception as exc:
                self._failed_installs += 1
                raise _coded(
                    exc, "acceptance_install_failed"
                ) from None
            try:
                result = self._health_route.register(router)
                if not isinstance(result, Mapping) \
                        or result.get("ok") is not True:
                    raise AcceptanceInstallError(
                        "acceptance_install_route_failed"
                    )
            except Exception as exc:
                self._failed_installs += 1
                try:
                    self._hooks.unregister()
                except Exception:
                    self._failed_rollbacks += 1
                    self._state = "partial"
                    raise AcceptanceInstallError(
                        "acceptance_install_rollback_failed"
                    ) from None
                self._rollbacks += 1
                raise _coded(
                    exc, "acceptance_install_route_failed"
                ) from None
            self._router = router
            self._installs += 1
            self._state = "installed"
            return self._status_locked()

    def uninstall(self) -> dict:
        """Unregister the hooks; terminal in-process."""
        with self._lock:
            if self._state == "uninstalled":
                return self._status_locked()
            if self._state == "not_installed":
                return self._status_locked()
            try:
                self._hooks.unregister()
            except Exception as exc:
                self._failed_uninstalls += 1
                raise _coded(
                    exc, "acceptance_install_uninstall_failed"
                ) from None
            self._uninstalls += 1
            self._router = None
            self._state = "uninstalled"
            return self._status_locked()

    def handle(self, method="GET", actor=None) -> dict:
        """Serve health only while installed; never raises."""
        with self._lock:
            installed = self._state == "installed"
        if not installed:
            return {
                "ok": False,
                "status": 503,
                "health": "degraded",
                "error": "acceptance_install_not_installed",
                "headers": {
                    "Cache-Control": "no-store",
                    "Content-Type": "application/json",
                    "X-Content-Type-Options": "nosniff",
                },
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
        return self._health_route.handle(method=method, actor=actor)

    def require_ready_for_rehearsal(self) -> dict:
        """Same readiness gate the route reports; coded refusal."""
        with self._lock:
            installed = self._state == "installed"
        if not installed:
            raise AcceptanceInstallError(
                "acceptance_install_not_installed"
            )
        return self._health_route.require_ready_for_rehearsal()

    def status(self) -> dict:
        """Counts/state only; revision/decision never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        try:
            hooks = self._hooks.status()
        except Exception:
            hooks = {}
        if not isinstance(hooks, Mapping):
            hooks = {}
        try:
            route = self._health_route.status()
        except Exception:
            route = {}
        if not isinstance(route, Mapping):
            route = {}
        hook_state = hooks.get("state")
        return {
            "state": self._state,
            "installs": self._installs,
            "install_replays": self._install_replays,
            "failed_installs": self._failed_installs,
            "rollbacks": self._rollbacks,
            "failed_rollbacks": self._failed_rollbacks,
            "uninstalls": self._uninstalls,
            "failed_uninstalls": self._failed_uninstalls,
            "hook_state": hook_state if hook_state in _HOOK_STATES
            else "unknown",
            "hooks_registered": _count(hooks.get("hooks_registered")),
            "startups": _count(hooks.get("startups")),
            "shutdowns": _count(hooks.get("shutdowns")),
            "route_registrations": _count(route.get("registrations")),
            "route_handles": _count(route.get("handles")),
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
