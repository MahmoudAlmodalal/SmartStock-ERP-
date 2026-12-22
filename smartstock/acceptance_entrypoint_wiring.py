"""One-call deployed-host entrypoint for acceptance lifecycle (#35).

``acceptance_lifecycle_wiring.AcceptanceLifecycle`` orders the host
lifecycle and the acceptance startup, but the deployed host still had
to construct both components, build the coordinator and remember to
start/stop it exactly once.  This entrypoint is that single call,
fail-closed:

- Opt-in from host configuration only: the loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable) must return a mapping whose
  ``smartstock_acceptance_entrypoint`` section is exactly
  ``{"enabled": True}``.  It is checked before either factory runs,
  so a misconfigured host constructs nothing.
- ``install(app)`` builds the lifecycle and acceptance components
  through host-supplied zero-argument factories (exactly once each,
  never from request data), builds one ``AcceptanceLifecycle`` over
  them, starts it with ``app`` and only then registers the
  coordinator in the host-owned registry under a fixed key.  An
  occupied key is a conflict and is never replaced.
- Installing again with the same app is an idempotent replay; a
  different app is refused.  A failed install registers nothing and
  is not latched: a retry reuses the same coordinator (so a
  retryable lifecycle refusal cannot double-construct components)
  and re-checks the opt-in section first.
- ``uninstall()`` stops the coordinator (drain, then unregister
  acceptance) and removes only its own registry entry.  A failed
  stop keeps the entry and may be retried; a completed uninstall is
  terminal and idempotent, with no in-process reinstall.
- ``record`` / ``restore`` / ``refresh`` delegate only while
  installed.  ``status`` is counts/state only, and installing the
  entrypoint still never authorises a launch.
"""

from __future__ import annotations

import threading
from typing import Mapping, MutableMapping

from .acceptance_lifecycle_wiring import (
    AcceptanceLifecycle,
    AcceptanceLifecycleError,
)

__all__ = [
    "AcceptanceEntrypointError",
    "AcceptanceEntrypoint",
    "REGISTRY_KEY",
]

REGISTRY_KEY = "smartstock_acceptance_lifecycle_entrypoint"
_SECTION = "smartstock_acceptance_entrypoint"


class AcceptanceEntrypointError(Exception):
    """Coded, generic entrypoint refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _coded(exc: Exception, fallback: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return exc
    return AcceptanceEntrypointError(fallback)


class AcceptanceEntrypoint:
    """Build, start, register and stop one acceptance coordinator."""

    def __init__(
        self, registry, config_loader, lifecycle_factory,
        acceptance_factory,
    ) -> None:
        if not isinstance(registry, MutableMapping):
            raise AcceptanceEntrypointError(
                "acceptance_entrypoint_not_configured"
            )
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None or not callable(lifecycle_factory) \
                or not callable(acceptance_factory):
            raise AcceptanceEntrypointError(
                "acceptance_entrypoint_not_configured"
            )
        self._registry = registry
        self._config_loader = config_loader
        self._load = load
        self._lifecycle_factory = lifecycle_factory
        self._acceptance_factory = acceptance_factory
        self._lock = threading.Lock()
        self._state = "not_installed"
        # not_installed | installed | uninstalling | uninstalled
        self._coordinator = None
        self._app = None
        self._installs = 0
        self._install_replays = 0
        self._failed_installs = 0
        self._uninstalls = 0
        self._failed_uninstalls = 0

    def _check_enabled(self) -> None:
        try:
            config = self._load()
        except Exception as exc:
            raise _coded(
                exc, "acceptance_entrypoint_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceEntrypointError(
                "acceptance_entrypoint_config_invalid"
            )
        section = config.get(_SECTION)
        if (
            not isinstance(section, Mapping)
            or set(section) != {"enabled"}
            or section["enabled"] is not True
        ):
            raise AcceptanceEntrypointError(
                "acceptance_entrypoint_not_enabled"
            )

    def _build_coordinator(self) -> AcceptanceLifecycle:
        try:
            lifecycle = self._lifecycle_factory()
            acceptance = self._acceptance_factory()
            return AcceptanceLifecycle(
                lifecycle, acceptance, self._config_loader
            )
        except AcceptanceLifecycleError:
            raise
        except Exception as exc:
            raise _coded(
                exc, "acceptance_entrypoint_build_failed"
            ) from None

    def install(self, app) -> dict:
        """Build (once), start and register the coordinator."""
        with self._lock:
            if self._state == "installed":
                if app is not self._app:
                    raise AcceptanceEntrypointError(
                        "acceptance_entrypoint_already_installed"
                    )
                self._install_replays += 1
                return self._status_locked()
            if self._state in ("uninstalling", "uninstalled"):
                raise AcceptanceEntrypointError(
                    "acceptance_entrypoint_uninstalled"
                )
            if app is None:
                raise AcceptanceEntrypointError(
                    "acceptance_entrypoint_not_configured"
                )
            try:
                self._check_enabled()
                existing = self._registry.get(REGISTRY_KEY)
                if existing is not None \
                        and existing is not self._coordinator:
                    raise AcceptanceEntrypointError(
                        "acceptance_entrypoint_registry_conflict"
                    )
                if self._coordinator is None:
                    self._coordinator = self._build_coordinator()
                self._coordinator.start(app)
            except Exception:
                self._failed_installs += 1
                raise
            self._registry[REGISTRY_KEY] = self._coordinator
            self._app = app
            self._installs += 1
            self._state = "installed"
            return self._status_locked()

    def uninstall(self) -> dict:
        """Stop the coordinator, then remove only its registry entry."""
        with self._lock:
            if self._state == "uninstalled":
                return self._status_locked()
            if self._state == "not_installed" \
                    and self._coordinator is None:
                self._state = "uninstalled"
                return self._status_locked()
            self._state = "uninstalling"
            try:
                self._coordinator.stop()
            except Exception as exc:
                self._failed_uninstalls += 1
                self._state = "installed" if self._installs \
                    else "not_installed"
                raise _coded(
                    exc, "acceptance_entrypoint_uninstall_failed"
                ) from None
            if self._registry.get(REGISTRY_KEY) is self._coordinator:
                del self._registry[REGISTRY_KEY]
            self._uninstalls += 1
            self._state = "uninstalled"
            return self._status_locked()

    def _installed_coordinator(self):
        if self._state != "installed" or self._coordinator is None:
            raise AcceptanceEntrypointError(
                "acceptance_entrypoint_not_installed"
            )
        return self._coordinator

    def record(self, submission) -> dict:
        """Record one human decision while installed."""
        with self._lock:
            return self._installed_coordinator().record(submission)

    def restore(self):
        """The persisted record, while installed."""
        with self._lock:
            return self._installed_coordinator().restore()

    def refresh(self) -> dict:
        """Refuse acceptance config changes since startup."""
        with self._lock:
            return self._installed_coordinator().refresh()

    def status(self) -> dict:
        """Counts/state only; names, paths and config never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        inner = {}
        if self._coordinator is not None:
            try:
                inner = self._coordinator.status()
            except Exception:
                inner = {}
        if not isinstance(inner, Mapping):
            inner = {}
        return {
            "state": self._state,
            "installs": self._installs,
            "install_replays": self._install_replays,
            "failed_installs": self._failed_installs,
            "uninstalls": self._uninstalls,
            "failed_uninstalls": self._failed_uninstalls,
            "registered": self._coordinator is not None
            and self._registry.get(REGISTRY_KEY) is self._coordinator,
            "coordinator_state": inner.get("state"),
            "acceptance_state": inner.get("acceptance_state"),
            "restored_at_start": bool(inner.get("restored_at_start")),
            "candidate_revision": inner.get("candidate_revision"),
            "recorded": bool(inner.get("recorded")),
            "decision": inner.get("decision"),
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
