"""Deployed-host signal binding for the SmartStock preview stack (#35).

One-call bridge from process termination signals to the already-merged
HostLifecycle: the deployed host constructs SignalBinding with its
lifecycle object and calls install() from its main thread at startup.
SIGTERM/SIGINT then delegate to lifecycle.stop() exactly once.

Fail-closed by construction:
- ``smartstock_signal_handling`` site config must be a mapping with
  ``enabled`` exactly True; anything else refuses before any handler
  is registered.
- ``signals`` defaults to SIGTERM+SIGINT and, when configured, must be
  a non-empty list drawn only from that allow-list, without duplicates.
- Unknown config keys are refused rather than silently ignored.
- Handlers are registered through an injectable registrar (the real
  ``signal.signal`` by default); a registrar failure mid-install rolls
  back every handler already registered in that attempt, and the
  failed install is not latched, so the host may retry.
- install() is exactly-once per lifecycle: re-installing the same
  lifecycle is a no-op resume, a different lifecycle after a
  successful install is refused (409), and no install is accepted
  after uninstall().
- The signal handler itself never raises, never chains to the
  previous handler, and never exposes config or paths: repeat signals
  while stopping are counted and ignored, a failing stop() is counted
  generically, and status() returns counts/state only.
- uninstall() restores the previous handlers exactly once.

This module registers nothing at import time and performs no I/O.
Real signal delivery, drain behaviour and human acceptance remain
with the deployed host and issue #35.
"""

from __future__ import annotations

import signal
import threading
from typing import Any, Callable, Mapping, Optional

ALLOWED_SIGNALS = ("SIGTERM", "SIGINT")
_CONFIG_KEYS = {"enabled", "signals"}


class SignalWiringError(RuntimeError):
    """Refusal with an HTTP-style status for host adapters."""

    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _resolve_config(config_provider: Callable[[], Any]) -> tuple:
    try:
        config = config_provider()
    except Exception:
        raise SignalWiringError("signal_config_unavailable", 503) from None
    if not isinstance(config, Mapping):
        raise SignalWiringError("signal_handling_not_configured", 503)
    section = config.get("smartstock_signal_handling")
    if not isinstance(section, Mapping) or section.get("enabled") is not True:
        raise SignalWiringError("signal_handling_not_configured", 503)
    if set(section) - _CONFIG_KEYS:
        raise SignalWiringError("signal_config_invalid", 400)
    names = section.get("signals", list(ALLOWED_SIGNALS))
    if (
        not isinstance(names, list)
        or not names
        or any(not isinstance(n, str) or n not in ALLOWED_SIGNALS for n in names)
        or len(set(names)) != len(names)
    ):
        raise SignalWiringError("signal_config_invalid", 400)
    return tuple(names)


class SignalBinding:
    """Bind termination signals to one HostLifecycle-like object.

    ``lifecycle`` must expose a zero-argument ``stop()`` (the merged
    HostLifecycle does). ``registrar(signum, handler)`` must return
    the previous handler, mirroring ``signal.signal``; it is
    injectable so hosts/tests can register without touching the real
    process signal table. The default registrar is ``signal.signal``,
    which Python only permits from the main thread -- a ValueError
    from it is surfaced as a generic 503 refusal, never latched.
    """

    def __init__(
        self,
        config_provider: Callable[[], Any],
        lifecycle: Any,
        registrar: Optional[Callable[[int, Any], Any]] = None,
    ) -> None:
        if not callable(config_provider):
            raise SignalWiringError("signal_config_unavailable", 503)
        if lifecycle is None or not callable(getattr(lifecycle, "stop", None)):
            raise SignalWiringError("signal_lifecycle_invalid", 400)
        self._config_provider = config_provider
        self._lifecycle = lifecycle
        self._registrar = registrar if registrar is not None else signal.signal
        self._lock = threading.Lock()
        self._state = "not_installed"  # installed | stopping | stopped | uninstalled
        self._previous: dict = {}
        self._signals: tuple = ()
        self._counts = {
            "installs": 0,
            "signals_received": 0,
            "signals_ignored": 0,
            "stop_calls": 0,
            "stop_failures": 0,
            "rollbacks": 0,
            "uninstalls": 0,
        }

    # -- handler -----------------------------------------------------
    def _handle(self, signum: int, _frame: Any = None) -> None:
        with self._lock:
            self._counts["signals_received"] += 1
            if self._state != "installed":
                self._counts["signals_ignored"] += 1
                return
            self._state = "stopping"
            self._counts["stop_calls"] += 1
        try:
            self._lifecycle.stop()
        except Exception:
            with self._lock:
                self._counts["stop_failures"] += 1
                self._state = "installed"  # allow a later signal to retry
            return
        with self._lock:
            self._state = "stopped"

    # -- lifecycle ---------------------------------------------------
    def install(self, lifecycle: Any = None) -> dict:
        """Register handlers exactly once; same-lifecycle resume is a no-op."""
        with self._lock:
            if self._state == "uninstalled":
                raise SignalWiringError("signal_binding_uninstalled", 409)
            if lifecycle is not None and lifecycle is not self._lifecycle:
                raise SignalWiringError("signal_lifecycle_conflict", 409)
            if self._state in ("installed", "stopping", "stopped"):
                return self._status_locked()
            names = _resolve_config(self._config_provider)
            previous: dict = {}
            try:
                for name in names:
                    signum = getattr(signal, name)
                    previous[name] = self._registrar(signum, self._handle)
            except Exception:
                # Roll back this attempt only; never leave a half-install.
                for name, handler in previous.items():
                    try:
                        self._registrar(getattr(signal, name), handler)
                    except Exception:
                        pass
                self._counts["rollbacks"] += 1
                raise SignalWiringError("signal_registration_failed", 503) from None
            self._previous = previous
            self._signals = names
            self._state = "installed"
            self._counts["installs"] += 1
            return self._status_locked()

    def uninstall(self) -> dict:
        """Restore previous handlers exactly once."""
        with self._lock:
            if self._state == "uninstalled":
                return self._status_locked()
            if self._state == "not_installed":
                raise SignalWiringError("signal_binding_not_installed", 409)
            failures = 0
            for name in self._signals:
                try:
                    self._registrar(getattr(signal, name), self._previous.get(name))
                except Exception:
                    failures += 1
            if failures:
                raise SignalWiringError("signal_restore_failed", 503)
            self._previous = {}
            self._state = "uninstalled"
            self._counts["uninstalls"] += 1
            return self._status_locked()

    def status(self) -> dict:
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        return {
            "state": self._state,
            "signals": list(self._signals),
            "counts": dict(self._counts),
            "human_acceptance_required": True,
        }
