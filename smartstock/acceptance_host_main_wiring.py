"""Single deployed-host object for acceptance start/stop/CLI (#35).

The CLI host binding (``acceptance_cli_host_wiring``) makes the
operator command report on the host's one enablement object, but
the deployed host still had to sequence that object's lifecycle
itself: enable it on startup, uninstall it on shutdown, and run
the read-only CLI against it -- three calls it could order wrong,
double-fire, or aim at different objects.  This slice is that
one host object, fail-closed:

- ``AcceptanceHostMain`` wraps one ``AcceptanceCliHost`` and so
  the exact enablement that host reports on.  Construction
  validates shapes only and calls nothing on either object, so
  building it can never enable, install or register anything.
- ``start(router)`` enables that enablement exactly once.
  Replaying with the same router enables nothing again; a
  different router is a coded conflict.  A failed start (for
  example config sections missing, by name only) latches
  nothing: fix the config and retry.  ``start`` after ``stop``
  is refused -- the enablement's uninstall is terminal, and a
  restarted process builds a fresh host object.
- ``stop()`` uninstalls only what this object started, exactly
  once; replaying it uninstalls nothing again.  Stopping before
  any start is a no-op (a shutdown hook may fire early) and does
  not block a later start.  A failed uninstall stays started so
  the host can retry it; it is never reported as stopped.
- ``run_cli(argv)`` delegates to the bound CLI in any state, so
  an operator can always ask why acceptance is not ready; the
  CLI stays read-only and never enables or uninstalls.
  ``check()``/``handle()``/``require_ready_for_rehearsal()``
  delegate to the same enablement, so the health route, the
  rehearsal gate and the CLI can never disagree about state.
- ``running(router)`` is the context-manager form: start, yield,
  and stop even when the body raises, without suppressing it.
- ``build_acceptance_host_main`` is the one-call form from the
  host primitives; a failed construction is one coded, generic
  refusal and touches neither registrar nor router.
- ``status`` is counts/state only.  Starting still never
  authorises a launch; the real deployed-host call, rehearsal
  and human acceptance remain human work.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager

from smartstock.acceptance_cli_host_wiring import (
    AcceptanceCliHost,
    build_acceptance_cli_host,
)

__all__ = [
    "AcceptanceHostMainError",
    "AcceptanceHostMain",
    "build_acceptance_host_main",
]


class AcceptanceHostMainError(Exception):
    """Coded, generic host-main refusal (names only, no values)."""

    def __init__(self, code: str, missing=(), malformed=()) -> None:
        super().__init__(code)
        self.code = code
        self.missing = tuple(missing)
        self.malformed = tuple(malformed)


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return AcceptanceHostMainError(
            code,
            missing=getattr(exc, "missing", ()) or (),
            malformed=getattr(exc, "malformed", ()) or (),
        )
    return AcceptanceHostMainError(fallback)


class AcceptanceHostMain:
    """Start/stop/CLI over the CLI host's one enablement."""

    def __init__(self, cli_host) -> None:
        enablement = getattr(cli_host, "enablement", None)
        usable = (
            callable(getattr(cli_host, "run", None))
            and callable(getattr(cli_host, "status", None))
            and enablement is not None
            and all(
                callable(getattr(enablement, name, None))
                for name in (
                    "check", "enable", "uninstall", "handle",
                    "require_ready_for_rehearsal", "status",
                )
            )
        )
        if not usable:
            raise AcceptanceHostMainError(
                "acceptance_host_main_not_configured"
            )
        self._cli_host = cli_host
        self._enablement = enablement
        self._lock = threading.Lock()
        self._state = "not_started"  # not_started|started|stopped
        self._router = None
        self._starts = 0
        self._start_replays = 0
        self._failed_starts = 0
        self._stops = 0
        self._stop_replays = 0
        self._failed_stops = 0
        self._cli_runs = 0

    @property
    def enablement(self):
        """The exact object start/stop/CLI all act on."""
        return self._enablement

    def check(self) -> dict:
        """Dry-run config check; nothing is installed."""
        try:
            return self._enablement.check()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_host_main_check_failed"
            ) from None

    def start(self, router) -> dict:
        """Enable the bound enablement exactly once."""
        with self._lock:
            if self._state == "started":
                if router is not self._router:
                    raise AcceptanceHostMainError(
                        "acceptance_host_main_router_conflict"
                    )
                self._start_replays += 1
                return self._status_locked()
            if self._state == "stopped":
                raise AcceptanceHostMainError(
                    "acceptance_host_main_stopped"
                )
            if router is None:
                self._failed_starts += 1
                raise AcceptanceHostMainError(
                    "acceptance_host_main_router_required"
                )
            try:
                self._enablement.enable(router)
            except Exception as exc:
                self._failed_starts += 1
                raise _coded(
                    exc, "acceptance_host_main_start_failed"
                ) from None
            self._router = router
            self._starts += 1
            self._state = "started"
            return self._status_locked()

    def stop(self) -> dict:
        """Uninstall only what this object started, once."""
        with self._lock:
            if self._state == "not_started":
                self._stop_replays += 1
                return self._status_locked()
            if self._state == "stopped":
                self._stop_replays += 1
                return self._status_locked()
            try:
                self._enablement.uninstall()
            except Exception as exc:
                self._failed_stops += 1
                raise _coded(
                    exc, "acceptance_host_main_stop_failed"
                ) from None
            self._router = None
            self._stops += 1
            self._state = "stopped"
            return self._status_locked()

    @contextmanager
    def running(self, router):
        """Start, yield self, stop even if the body raises."""
        self.start(router)
        try:
            yield self
        finally:
            self.stop()

    def run_cli(self, argv=None) -> int:
        """Read-only operator report, in any lifecycle state."""
        code = self._cli_host.run(argv)
        with self._lock:
            self._cli_runs += 1
        return code

    def handle(self, method="GET", actor=None) -> dict:
        """Health route of the same enablement; never raises."""
        return self._enablement.handle(method=method, actor=actor)

    def require_ready_for_rehearsal(self) -> dict:
        """Same readiness gate the CLI reports; coded refusal."""
        try:
            return self._enablement.require_ready_for_rehearsal()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_host_main_not_ready"
            ) from None

    def status(self) -> dict:
        """Counts/state only; config content never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        try:
            cli = self._cli_host.status()
        except Exception:
            cli = {}
        return {
            "state": self._state,
            "starts": self._starts,
            "start_replays": self._start_replays,
            "failed_starts": self._failed_starts,
            "stops": self._stops,
            "stop_replays": self._stop_replays,
            "failed_stops": self._failed_stops,
            "cli_runs": self._cli_runs,
            "cli_last_exit_code": cli.get("last_exit_code"),
            "launch_authorised": False,
            "human_acceptance_required": True,
        }


def build_acceptance_host_main(entrypoint, probe, register_hook,
                               app_provider, config_loader,
                               clock=None, stdout=None,
                               stderr=None) -> AcceptanceHostMain:
    """Build enablement + CLI + host-main in one host call.

    Construction touches neither registrar nor router; enabling
    stays the host's explicit ``host.start(router)``.
    """
    try:
        cli_host = build_acceptance_cli_host(
            entrypoint, probe, register_hook, app_provider,
            config_loader, clock=clock, stdout=stdout,
            stderr=stderr,
        )
    except Exception:
        raise AcceptanceHostMainError(
            "acceptance_host_main_not_configured"
        ) from None
    return AcceptanceHostMain(cli_host)
