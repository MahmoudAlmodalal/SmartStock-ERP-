"""One acceptance runtime: host main plus signal binding (#35).

``AcceptanceHostMain`` owns start/stop/CLI and
``AcceptanceSignalBinding`` turns SIGTERM/SIGINT into that host's
``stop()``, but the deployed host still had to sequence the two
itself -- install handlers, start, stop, uninstall -- in an order
it could get wrong: start before handlers exist and a shutdown
signal kills the process mid-startup; uninstall before stopping
and the same signal arrives with nothing left to stop the host.
This slice is that one runtime object, fail-closed:

- ``build_acceptance_runtime(host_main, register_signal,
  config_loader)`` builds the signal binding around the exact
  host-main object the runtime starts, so handlers can never stop
  a different object than the one that was started.  Construction
  validates shapes only and registers/starts nothing.
- ``start(router)`` installs the signal handlers first, then
  starts the host, exactly once.  If signal install is refused
  (for example the fail-closed config section is not enabled)
  the host is never touched.  If the host start fails, the
  handlers stay installed (stopping a host that never started is
  a no-op, and the binding's uninstall is terminal, so rolling
  back would make a retry impossible); a failed start latches
  no runtime state and may be retried, reusing the handlers.  Replaying
  with the same router is a no-op, a different router is a coded
  conflict, and start after stop is refused (both layers are
  terminal; a restarted process builds a fresh runtime).
- ``stop()`` stops the host first and only then uninstalls the
  handlers, exactly once.  A failed host stop keeps the handlers
  installed so a later signal or explicit retry can stop it; a
  failed uninstall after the host stopped is retried by calling
  ``stop()`` again (the host stop replays as a no-op) and is
  never reported as fully stopped.  Stopping before any start is
  a no-op and does not block a later start.  A signal-triggered
  host stop followed by an explicit ``stop()`` therefore still
  uninstalls the handlers exactly once.
- ``run_cli``/``check``/``handle``/``require_ready_for_rehearsal``
  delegate to the same host main in any state, so the operator
  CLI, health route and rehearsal gate cannot disagree.
  ``running(router)`` is the context-manager form and stops even
  when the body raises, without suppressing it.
- ``status`` is counts/state only, with nested states whitelisted.
  Running still never authorises a launch; the real deployed-host
  call, rehearsal and human acceptance remain human work.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager

from smartstock.acceptance_signal_wiring import (
    AcceptanceSignalBinding,
    build_acceptance_signal_binding,
)

__all__ = [
    "AcceptanceRuntimeError",
    "AcceptanceRuntime",
    "build_acceptance_runtime",
]

_HOST_STATES = {"not_started", "started", "stopped"}
_SIGNAL_STATES = {"not_installed", "installed", "uninstalled"}


class AcceptanceRuntimeError(Exception):
    """Coded, generic runtime refusal (names only, no values)."""

    def __init__(self, code: str, missing=(), malformed=()) -> None:
        super().__init__(code)
        self.code = code
        self.missing = tuple(missing)
        self.malformed = tuple(malformed)


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return AcceptanceRuntimeError(
            code,
            missing=getattr(exc, "missing", ()) or (),
            malformed=getattr(exc, "malformed", ()) or (),
        )
    return AcceptanceRuntimeError(fallback)


class AcceptanceRuntime:
    """Start/stop over one host main and its signal binding."""

    def __init__(self, host_main, signal_binding) -> None:
        usable = (
            all(
                callable(getattr(host_main, name, None))
                for name in (
                    "start", "stop", "run_cli", "check", "handle",
                    "require_ready_for_rehearsal", "status",
                )
            )
            and all(
                callable(getattr(signal_binding, name, None))
                for name in ("install", "uninstall", "status")
            )
        )
        if not usable:
            raise AcceptanceRuntimeError(
                "acceptance_runtime_not_configured"
            )
        self._host_main = host_main
        self._signals = signal_binding
        # RLock: a signal handler may stop the host while start()
        # or stop() already holds the lock on the main thread.
        self._lock = threading.RLock()
        self._state = "not_started"  # not_started|started|stopped
        self._router = None
        self._host_stopped = False
        self._starts = 0
        self._start_replays = 0
        self._failed_starts = 0
        self._stops = 0
        self._stop_replays = 0
        self._failed_stops = 0

    @property
    def host_main(self):
        """The exact object start/stop/signals all act on."""
        return self._host_main

    def start(self, router) -> dict:
        """Install handlers, then start the host, exactly once."""
        with self._lock:
            if self._state == "started":
                if router is not self._router:
                    raise AcceptanceRuntimeError(
                        "acceptance_runtime_router_conflict"
                    )
                self._start_replays += 1
                return self._status_locked()
            if self._state == "stopped":
                raise AcceptanceRuntimeError(
                    "acceptance_runtime_stopped"
                )
            if router is None:
                self._failed_starts += 1
                raise AcceptanceRuntimeError(
                    "acceptance_runtime_router_required"
                )
            try:
                self._signals.install()
            except Exception as exc:
                self._failed_starts += 1
                raise _coded(
                    exc, "acceptance_runtime_start_failed"
                ) from None
            try:
                self._host_main.start(router)
            except Exception as exc:
                # Handlers stay installed for the retry: uninstall
                # is terminal on the binding, and stopping a host
                # that never started is a no-op.
                self._failed_starts += 1
                raise _coded(
                    exc, "acceptance_runtime_start_failed"
                ) from None
            self._router = router
            self._host_stopped = False
            self._starts += 1
            self._state = "started"
            return self._status_locked()

    def stop(self) -> dict:
        """Stop the host, then uninstall handlers, exactly once."""
        with self._lock:
            if self._state != "started":
                self._stop_replays += 1
                return self._status_locked()
            if not self._host_stopped:
                try:
                    self._host_main.stop()
                except Exception as exc:
                    # Handlers stay installed: a later signal or
                    # explicit retry must still be able to stop.
                    self._failed_stops += 1
                    raise _coded(
                        exc, "acceptance_runtime_stop_failed"
                    ) from None
                self._host_stopped = True
            try:
                self._signals.uninstall()
            except Exception as exc:
                self._failed_stops += 1
                raise _coded(
                    exc, "acceptance_runtime_stop_failed"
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
        return self._host_main.run_cli(argv)

    def check(self) -> dict:
        """Dry-run config check; nothing is installed."""
        try:
            return self._host_main.check()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_runtime_check_failed"
            ) from None

    def handle(self, method="GET", actor=None) -> dict:
        """Health route of the same host; never raises."""
        return self._host_main.handle(method=method, actor=actor)

    def require_ready_for_rehearsal(self) -> dict:
        """Same readiness gate the CLI reports; coded refusal."""
        try:
            return self._host_main.require_ready_for_rehearsal()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_runtime_not_ready"
            ) from None

    def status(self) -> dict:
        """Counts/state only; config content never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        try:
            host_state = self._host_main.status().get("state")
        except Exception:
            host_state = None
        try:
            signal_state = self._signals.status().get("state")
        except Exception:
            signal_state = None
        return {
            "state": self._state,
            "host_state": (
                host_state if host_state in _HOST_STATES else None
            ),
            "signal_state": (
                signal_state
                if signal_state in _SIGNAL_STATES else None
            ),
            "starts": self._starts,
            "start_replays": self._start_replays,
            "failed_starts": self._failed_starts,
            "stops": self._stops,
            "stop_replays": self._stop_replays,
            "failed_stops": self._failed_stops,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }


def build_acceptance_runtime(host_main, register_signal,
                             config_loader) -> AcceptanceRuntime:
    """Build binding + runtime around one host main, in one call.

    The signal binding is constructed here, around the exact
    ``host_main`` passed in, so handlers can never stop a
    different object than the runtime starts.  Construction
    registers and starts nothing.
    """
    try:
        binding = build_acceptance_signal_binding(
            host_main, register_signal, config_loader
        )
        if not isinstance(binding, AcceptanceSignalBinding):
            raise AcceptanceRuntimeError(
                "acceptance_runtime_not_configured"
            )
        return AcceptanceRuntime(host_main, binding)
    except AcceptanceRuntimeError:
        raise
    except Exception:
        raise AcceptanceRuntimeError(
            "acceptance_runtime_not_configured"
        ) from None
