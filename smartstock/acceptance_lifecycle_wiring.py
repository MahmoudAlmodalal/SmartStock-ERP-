"""Acceptance startup tied to the deployed-host lifecycle (#35).

``acceptance_startup_wiring.AcceptanceStartup`` instantiates the
acceptance host at startup and ``lifecycle_wiring.HostLifecycle``
starts/stops the preview stack, but nothing ordered the two: a host
could serve traffic before the persisted human-acceptance record was
restored, or unregister acceptance while the stack was still
draining.  This coordinator is that ordering, fail-closed:

- Opt-in from host configuration only: the loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable) must return a mapping whose
  ``smartstock_acceptance_lifecycle`` section is exactly
  ``{"enabled": True}``.  The section is checked before either
  component is touched, so a misconfigured host starts nothing.
- ``start(...)`` forwards its arguments to the lifecycle exactly
  once and only then starts acceptance, so the record is restored
  and registered before ``start`` reports running.  A lifecycle
  refusal (``ok`` is not ``True``, or an exception) starts no
  acceptance and is retryable; an acceptance failure after the
  lifecycle started rolls the lifecycle back with ``stop()`` and is
  terminal for this coordinator -- the stack is never left serving
  without acceptance, and neither component is silently rebound.
- ``start`` again while running is an idempotent replay for the
  same app object; a different app is refused.  ``record`` /
  ``restore`` / ``refresh`` delegate to acceptance only while
  running.
- ``stop()`` stops the lifecycle first (drain serving) and only
  then unregisters acceptance.  A failed lifecycle stop keeps
  acceptance registered and ``stop`` may be retried; a completed
  stop is terminal and idempotent, with no in-process restart.
- ``status`` is counts/state only, and tying acceptance to the
  lifecycle still never authorises a launch.
"""

from __future__ import annotations

import threading
from typing import Mapping

__all__ = ["AcceptanceLifecycleError", "AcceptanceLifecycle"]

_SECTION = "smartstock_acceptance_lifecycle"


class AcceptanceLifecycleError(Exception):
    """Coded, generic coordination refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceLifecycleError(fallback)


def _component_ok(component) -> bool:
    return all(
        callable(getattr(component, name, None))
        for name in ("start", "stop", "status")
    )


class AcceptanceLifecycle:
    """One lifecycle + one acceptance startup, started/stopped as one."""

    def __init__(self, lifecycle, acceptance, config_loader) -> None:
        if not _component_ok(lifecycle) or not _component_ok(acceptance):
            raise AcceptanceLifecycleError(
                "acceptance_lifecycle_not_configured"
            )
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceLifecycleError(
                "acceptance_lifecycle_not_configured"
            )
        self._lifecycle = lifecycle
        self._acceptance = acceptance
        self._load = load
        self._lock = threading.Lock()
        self._state = "not_started"
        # not_started | running | stopping | stopped | failed
        self._app = None
        self._starts = 0
        self._start_replays = 0
        self._failed_starts = 0
        self._rollbacks = 0
        self._rollback_failures = 0
        self._stops = 0
        self._failed_stops = 0

    def _check_enabled(self) -> None:
        try:
            config = self._load()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_lifecycle_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceLifecycleError(
                "acceptance_lifecycle_config_invalid"
            )
        section = config.get(_SECTION)
        if (
            not isinstance(section, Mapping)
            or set(section) != {"enabled"}
            or section["enabled"] is not True
        ):
            raise AcceptanceLifecycleError(
                "acceptance_lifecycle_not_enabled"
            )

    def start(self, *args, **kwargs) -> dict:
        """Start lifecycle, then acceptance; roll back on failure."""
        with self._lock:
            if self._state == "running":
                app = args[0] if args else kwargs.get("app")
                if app is not None and app is not self._app:
                    raise AcceptanceLifecycleError(
                        "acceptance_lifecycle_already_started"
                    )
                self._start_replays += 1
                return self._status_locked()
            if self._state in ("stopping", "stopped", "failed"):
                raise AcceptanceLifecycleError(
                    "acceptance_lifecycle_stopped"
                )
            try:
                self._check_enabled()
            except Exception:
                self._failed_starts += 1
                raise
            try:
                result = self._lifecycle.start(*args, **kwargs)
            except Exception as exc:
                self._failed_starts += 1
                raise _coded(
                    exc, "acceptance_lifecycle_start_failed"
                ) from None
            if not isinstance(result, Mapping) or result.get("ok") is not True:
                self._failed_starts += 1
                code = result.get("error") if isinstance(result, Mapping) else None
                raise AcceptanceLifecycleError(
                    code if isinstance(code, str) and code
                    else "acceptance_lifecycle_start_failed"
                )
            try:
                self._acceptance.start()
            except Exception as exc:
                self._failed_starts += 1
                self._rollbacks += 1
                try:
                    rolled = self._lifecycle.stop()
                    if not isinstance(rolled, Mapping) or \
                            rolled.get("ok") is not True:
                        self._rollback_failures += 1
                except Exception:
                    self._rollback_failures += 1
                self._state = "failed"
                raise _coded(
                    exc, "acceptance_lifecycle_acceptance_failed"
                ) from None
            self._app = args[0] if args else kwargs.get("app")
            self._starts += 1
            self._state = "running"
            return self._status_locked()

    def stop(self) -> dict:
        """Stop lifecycle (drain), then unregister acceptance."""
        with self._lock:
            if self._state == "stopped":
                return self._status_locked()
            if self._state in ("not_started", "failed"):
                self._state = "stopped"
                return self._status_locked()
            self._state = "stopping"
            try:
                result = self._lifecycle.stop()
            except Exception as exc:
                self._failed_stops += 1
                raise _coded(
                    exc, "acceptance_lifecycle_stop_failed"
                ) from None
            if not isinstance(result, Mapping) or result.get("ok") is not True:
                self._failed_stops += 1
                code = result.get("error") if isinstance(result, Mapping) else None
                raise AcceptanceLifecycleError(
                    code if isinstance(code, str) and code
                    else "acceptance_lifecycle_stop_failed"
                )
            try:
                self._acceptance.stop()
            except Exception as exc:
                self._failed_stops += 1
                raise _coded(
                    exc, "acceptance_lifecycle_stop_failed"
                ) from None
            self._stops += 1
            self._state = "stopped"
            return self._status_locked()

    def _running_acceptance(self):
        if self._state != "running":
            raise AcceptanceLifecycleError(
                "acceptance_lifecycle_not_running"
            )
        return self._acceptance

    def record(self, submission) -> dict:
        """Record one human decision while the stack is running."""
        with self._lock:
            return self._running_acceptance().record(submission)

    def restore(self):
        """The persisted record, while running."""
        with self._lock:
            return self._running_acceptance().restore()

    def refresh(self) -> dict:
        """Refuse acceptance config changes since startup."""
        with self._lock:
            return self._running_acceptance().refresh()

    def status(self) -> dict:
        """Counts/state only; names, paths and config never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        try:
            inner = self._acceptance.status()
        except Exception:
            inner = {}
        if not isinstance(inner, Mapping):
            inner = {}
        return {
            "state": self._state,
            "starts": self._starts,
            "start_replays": self._start_replays,
            "failed_starts": self._failed_starts,
            "rollbacks": self._rollbacks,
            "rollback_failures": self._rollback_failures,
            "stops": self._stops,
            "failed_stops": self._failed_stops,
            "acceptance_state": inner.get("state"),
            "registered": bool(inner.get("registered")),
            "restored_at_start": bool(inner.get("restored_at_start")),
            "candidate_revision": inner.get("candidate_revision"),
            "recorded": bool(inner.get("recorded")),
            "decision": inner.get("decision"),
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
