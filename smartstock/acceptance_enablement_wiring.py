"""One-call deployed-host enablement for acceptance (#35).

The config check (``acceptance_config_wiring``) can say, by section
name only, why a host is not ready to bootstrap, and
``AcceptanceBootstrap`` can build and install every acceptance
layer -- but a deployed host still had to wire the two together
itself, and could check one loader then bootstrap from another,
or bootstrap without ever surfacing which section was missing.
This slice is that single enablement call, fail-closed:

- One loader for check and bootstrap: the same ``config_loader``
  object feeds ``AcceptanceConfigCheck`` and
  ``AcceptanceBootstrap``, so the config that was validated is the
  config every layer reads.
- ``check()`` is a dry run: name-only missing/malformed report,
  nothing built, registered or installed.
- ``enable(router)`` checks first.  If any required section is
  missing or malformed it refuses with those section names only
  (values never copied) before the registrar or router are
  touched, and the refusal latches nothing: fix the config and
  retry.  Only a clean check proceeds to ``bootstrap(router)``.
- Exactly-once: replaying ``enable`` with the same router checks
  and registers nothing again; a different router is refused.
  ``uninstall()`` delegates to the bootstrap and is terminal.
- ``handle``/``require_ready_for_rehearsal`` fail closed before
  enablement and delegate afterwards, so the health route and the
  rehearsal gate always agree with the enablement state.
- ``status`` is counts/state only.  Enabling still never
  authorises a launch; the real deployed-host call, rehearsal and
  human acceptance remain human work.
"""

from __future__ import annotations

import threading

from smartstock.acceptance_bootstrap_wiring import AcceptanceBootstrap
from smartstock.acceptance_config_wiring import AcceptanceConfigCheck

__all__ = ["AcceptanceEnablementError", "AcceptanceEnablement"]


class AcceptanceEnablementError(Exception):
    """Coded, generic enablement refusal (names only, no values)."""

    def __init__(self, code: str, missing=(), malformed=()) -> None:
        super().__init__(code)
        self.code = code
        self.missing = tuple(missing)
        self.malformed = tuple(malformed)


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceEnablementError(fallback)


class AcceptanceEnablement:
    """Check config, then bootstrap acceptance, on one loader."""

    def __init__(
        self, entrypoint, probe, register_hook, app_provider,
        config_loader,
    ) -> None:
        # Construction validates the primitives and the loader and
        # touches neither registrar nor router.
        try:
            self._check = AcceptanceConfigCheck(config_loader)
            self._bootstrap = AcceptanceBootstrap(
                entrypoint, probe, register_hook, app_provider,
                config_loader,
            )
        except Exception as exc:
            raise _coded(
                exc, "acceptance_enablement_not_configured"
            ) from None
        self._lock = threading.Lock()
        self._state = "not_enabled"
        # not_enabled | enabled | uninstalled
        self._router = None
        self._enables = 0
        self._enable_replays = 0
        self._failed_enables = 0
        self._uninstalls = 0
        self._failed_uninstalls = 0

    def check(self) -> dict:
        """Dry run: name-only report; nothing is installed."""
        try:
            return self._check.check()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_enablement_config_unavailable"
            ) from None

    def enable(self, router) -> dict:
        """Check first (names only), then bootstrap exactly once."""
        with self._lock:
            if self._state == "enabled":
                if router is not self._router:
                    raise AcceptanceEnablementError(
                        "acceptance_enablement_router_conflict"
                    )
                self._enable_replays += 1
                return self._status_locked()
            if self._state == "uninstalled":
                raise AcceptanceEnablementError(
                    "acceptance_enablement_uninstalled"
                )
            try:
                report = self._check.check()
                if not report["ok"]:
                    raise AcceptanceEnablementError(
                        "acceptance_enablement_not_enabled",
                        missing=report["missing"],
                        malformed=report["malformed"],
                    )
                self._bootstrap.bootstrap(router)
            except Exception as exc:
                self._failed_enables += 1
                raise _coded(
                    exc, "acceptance_enablement_failed"
                ) from None
            self._router = router
            self._enables += 1
            self._state = "enabled"
            return self._status_locked()

    def uninstall(self) -> dict:
        """Uninstall via the bootstrap; terminal here too."""
        with self._lock:
            if self._state != "enabled":
                return self._status_locked()
            try:
                self._bootstrap.uninstall()
            except Exception as exc:
                self._failed_uninstalls += 1
                raise _coded(
                    exc, "acceptance_enablement_uninstall_failed"
                ) from None
            self._uninstalls += 1
            self._router = None
            self._state = "uninstalled"
            return self._status_locked()

    def handle(self, method="GET", actor=None) -> dict:
        """Serve health only while enabled; never raises."""
        with self._lock:
            enabled = self._state == "enabled"
        if not enabled:
            return {
                "ok": False,
                "status": 503,
                "health": "degraded",
                "error": "acceptance_enablement_not_enabled",
                "headers": {
                    "Cache-Control": "no-store",
                    "Content-Type": "application/json",
                    "X-Content-Type-Options": "nosniff",
                },
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
        return self._bootstrap.handle(method=method, actor=actor)

    def require_ready_for_rehearsal(self) -> dict:
        """Same readiness gate the route reports; coded refusal."""
        with self._lock:
            enabled = self._state == "enabled"
        if not enabled:
            raise AcceptanceEnablementError(
                "acceptance_enablement_not_enabled"
            )
        return self._bootstrap.require_ready_for_rehearsal()

    def status(self) -> dict:
        """Counts/state only; config content never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        try:
            check = self._check.status()
        except Exception:
            check = {}
        try:
            bootstrap = self._bootstrap.status()
        except Exception:
            bootstrap = {}
        return {
            "state": self._state,
            "bootstrap_state": bootstrap.get("state"),
            "checks": check.get("checks"),
            "ok_checks": check.get("ok_checks"),
            "failed_checks": check.get("failed_checks"),
            "enables": self._enables,
            "enable_replays": self._enable_replays,
            "failed_enables": self._failed_enables,
            "uninstalls": self._uninstalls,
            "failed_uninstalls": self._failed_uninstalls,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
