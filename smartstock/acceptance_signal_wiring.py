"""Process-signal shutdown binding for acceptance host main (#35).

``AcceptanceHostMain`` gives the deployed host one start/stop/CLI
object, but nothing yet connects an operating-system shutdown
request to that object's ``stop()``: a SIGTERM could kill the
process with the acceptance hooks and health route still
registered.  This slice is that binding, fail-closed:

- ``AcceptanceSignalBinding`` wraps one host-main object, one
  host ``register_signal(name, handler)`` primitive (returning an
  unregister callable, so tests and non-POSIX hosts inject their
  own) and one config loader.  Construction validates shapes
  only and calls none of them, so building it registers nothing.
- ``install()`` first requires the ``smartstock_acceptance_signals``
  config section to be exactly ``{"enabled": true}``; a missing,
  disabled or malformed section is a coded refusal before any
  handler is registered.  It then registers SIGTERM and SIGINT
  exactly once (replay is a no-op).  If the second registration
  fails or returns no unregister callable, the first is rolled
  back and nothing stays half-registered; a failed install
  latches nothing and may be retried.
- The first signal stops the host main exactly once.  Further
  signals are counted but never stop it again.  If ``stop()``
  fails, the handler counts the failure and the next signal
  retries the stop -- a failed shutdown is never reported as
  stopped.  Handlers never raise into signal context and ignore
  unknown signal names.
- ``uninstall()`` unregisters in reverse order, exactly once,
  and does not itself stop the host (lifecycle stays the host's
  explicit call).  A failed unregister stays installed so it can
  be retried.  After a successful uninstall, reinstalling is
  refused: a restarted process builds a fresh binding, matching
  the host main's terminal stop.
- ``status`` is counts/state only; the last signal is reported
  only as a whitelisted name.  Installing handlers still never
  authorises a launch; the real deployed-host call, rehearsal
  and human acceptance remain human work.
"""

from __future__ import annotations

import threading

__all__ = [
    "AcceptanceSignalError",
    "AcceptanceSignalBinding",
    "build_acceptance_signal_binding",
    "SIGNAL_NAMES",
]

SIGNAL_NAMES = ("SIGTERM", "SIGINT")
_SECTION = "smartstock_acceptance_signals"


class AcceptanceSignalError(Exception):
    """Coded, generic signal-binding refusal (no values)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AcceptanceSignalBinding:
    """SIGTERM/SIGINT -> host-main stop, exactly once."""

    def __init__(self, host_main, register_signal,
                 config_loader) -> None:
        usable = (
            callable(getattr(host_main, "stop", None))
            and callable(getattr(host_main, "status", None))
            and callable(register_signal)
            and callable(config_loader)
        )
        if not usable:
            raise AcceptanceSignalError(
                "acceptance_signals_not_configured"
            )
        self._host_main = host_main
        self._register_signal = register_signal
        self._config_loader = config_loader
        # RLock: a signal handler runs on the main thread and may
        # interrupt code already holding the lock.
        self._lock = threading.RLock()
        self._state = "not_installed"  # not_installed|installed|uninstalled
        self._unregisters = {}  # signal name -> unregister callable
        self._stopped = False
        self._installs = 0
        self._install_replays = 0
        self._failed_installs = 0
        self._uninstalls = 0
        self._uninstall_replays = 0
        self._failed_uninstalls = 0
        self._signals_received = 0
        self._unknown_signals = 0
        self._stops = 0
        self._failed_stops = 0
        self._last_signal = None

    def _require_enabled(self) -> None:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceSignalError(
                "acceptance_signals_not_enabled"
            ) from None
        section = (
            config.get(_SECTION)
            if isinstance(config, dict) else None
        )
        if not (
            isinstance(section, dict)
            and set(section) == {"enabled"}
            and section["enabled"] is True
        ):
            raise AcceptanceSignalError(
                "acceptance_signals_not_enabled"
            )

    def install(self) -> dict:
        """Register both handlers exactly once, fail-closed."""
        with self._lock:
            if self._state == "installed":
                self._install_replays += 1
                return self._status_locked()
            if self._state == "uninstalled":
                raise AcceptanceSignalError(
                    "acceptance_signals_uninstalled"
                )
            try:
                self._require_enabled()
            except AcceptanceSignalError:
                self._failed_installs += 1
                raise
            registered = {}
            try:
                for name in SIGNAL_NAMES:
                    unregister = self._register_signal(
                        name, self._make_handler(name)
                    )
                    if not callable(unregister):
                        raise AcceptanceSignalError(
                            "acceptance_signals_register_failed"
                        )
                    registered[name] = unregister
            except Exception:
                for unregister in reversed(
                        list(registered.values())):
                    try:
                        unregister()
                    except Exception:
                        pass
                self._failed_installs += 1
                raise AcceptanceSignalError(
                    "acceptance_signals_register_failed"
                ) from None
            self._unregisters = registered
            self._installs += 1
            self._state = "installed"
            return self._status_locked()

    def _make_handler(self, name):
        def handler(signum=None, frame=None):
            return self._on_signal(name)
        return handler

    def _on_signal(self, name) -> dict:
        """Signal entry point; never raises into signal context."""
        with self._lock:
            if name not in SIGNAL_NAMES:
                self._unknown_signals += 1
                return self._status_locked()
            if self._state != "installed":
                return self._status_locked()
            self._signals_received += 1
            self._last_signal = name
            if self._stopped:
                return self._status_locked()
            try:
                self._host_main.stop()
            except Exception:
                self._failed_stops += 1
                return self._status_locked()
            self._stopped = True
            self._stops += 1
            return self._status_locked()

    def handle_signal(self, name) -> dict:
        """Deliver a signal by name (host/test entry point)."""
        return self._on_signal(name)

    def uninstall(self) -> dict:
        """Unregister both handlers once; never stops the host."""
        with self._lock:
            if self._state != "installed":
                self._uninstall_replays += 1
                return self._status_locked()
            remaining = dict(self._unregisters)
            try:
                for name in reversed(SIGNAL_NAMES):
                    unregister = remaining.get(name)
                    if unregister is not None:
                        unregister()
                        del remaining[name]
            except Exception:
                self._unregisters = remaining
                self._failed_uninstalls += 1
                raise AcceptanceSignalError(
                    "acceptance_signals_unregister_failed"
                ) from None
            self._unregisters = {}
            self._uninstalls += 1
            self._state = "uninstalled"
            return self._status_locked()

    def status(self) -> dict:
        """Counts/state only; config content never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        return {
            "state": self._state,
            "registered_signals": sorted(self._unregisters),
            "installs": self._installs,
            "install_replays": self._install_replays,
            "failed_installs": self._failed_installs,
            "uninstalls": self._uninstalls,
            "uninstall_replays": self._uninstall_replays,
            "failed_uninstalls": self._failed_uninstalls,
            "signals_received": self._signals_received,
            "unknown_signals": self._unknown_signals,
            "stops": self._stops,
            "failed_stops": self._failed_stops,
            "last_signal": self._last_signal,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }


def build_acceptance_signal_binding(host_main, register_signal,
                                    config_loader
                                    ) -> AcceptanceSignalBinding:
    """Build the binding in one host call; registers nothing."""
    try:
        return AcceptanceSignalBinding(
            host_main, register_signal, config_loader
        )
    except Exception:
        raise AcceptanceSignalError(
            "acceptance_signals_not_configured"
        ) from None
