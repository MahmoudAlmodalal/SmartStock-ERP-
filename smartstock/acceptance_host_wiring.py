"""Deployed-host binding for durable human acceptance (#35).

``acceptance_composition_wiring.AcceptanceComposition`` composes the
ledger, sealed store and file store from one host configuration, and
``config_file_wiring.ConfigFileLoader`` loads that configuration from
one host-owned file -- but a deployed host still had to glue them
together and could accidentally rebuild the composition from a
changed config, silently rebinding acceptance to another candidate
revision or directory.  This module is that glue, fail-closed:

- The configuration comes only from a host-supplied loader (a
  ``ConfigFileLoader``-shaped object with ``load()``, or a plain
  zero-argument callable returning the site-config mapping).  It is
  never taken from argv, requests or submission payloads.
- The config is loaded and the composition constructed exactly once,
  at construction; a loader that is missing, raises, or returns a
  non-mapping refuses with a coded, generic error (component codes
  from the loader/composition pass through unchanged).
- ``refresh()`` re-loads through the same loader and compares a
  fingerprint of the three acceptance sections: unchanged config is
  a no-op, changed config is a conflict -- the bound composition is
  never silently rebound, and the operator must restart the host to
  adopt new acceptance settings deliberately.
- ``record``/``restore`` delegate to the bound composition;
  ``status`` is counts/state only (no names, paths or config values)
  and recording or restoring acceptance still never authorises a
  launch.
"""

from __future__ import annotations

import hashlib
import json
import threading
from typing import Mapping

try:  # Package import on a deployed host.
    from smartstock.acceptance_composition_wiring import AcceptanceComposition
except ImportError:  # Flat import in isolated unit runs.
    from acceptance_composition_wiring import AcceptanceComposition  # type: ignore

__all__ = ["AcceptanceHostError", "AcceptanceHost"]

_SECTIONS = (
    "smartstock_acceptance",
    "smartstock_acceptance_store",
    "smartstock_acceptance_file_store",
)


class AcceptanceHostError(Exception):
    """Coded, generic host-binding refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _fingerprint(config: Mapping) -> str:
    """Stable fingerprint of the acceptance sections only."""
    relevant = {key: config.get(key) for key in _SECTIONS}
    try:
        canonical = json.dumps(
            relevant, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )
    except (TypeError, ValueError, RecursionError):
        raise AcceptanceHostError("acceptance_host_config_invalid") from None
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AcceptanceHost:
    """AcceptanceComposition bound to one host config loader."""

    def __init__(self, config_loader) -> None:
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceHostError("acceptance_host_not_configured")
        self._load = load
        self._lock = threading.Lock()
        self._refreshes = 0
        self._conflicts = 0
        config = self._load_config()
        self._fingerprint = _fingerprint(config)
        # Component constructors validate their own sections and raise
        # their own coded errors, which pass through unchanged.
        self._composition = AcceptanceComposition(config)

    def _load_config(self) -> Mapping:
        try:
            config = self._load()
        except Exception as exc:
            code = getattr(exc, "code", None)
            if isinstance(code, str) and code:
                raise
            raise AcceptanceHostError(
                "acceptance_host_config_unavailable"
            ) from None
        if not isinstance(config, Mapping):
            raise AcceptanceHostError("acceptance_host_config_invalid")
        return config

    def refresh(self) -> dict:
        """Re-load host config; refuse any change to acceptance binding."""
        with self._lock:
            config = self._load_config()
            if _fingerprint(config) != self._fingerprint:
                self._conflicts += 1
                raise AcceptanceHostError("acceptance_host_config_changed")
            self._refreshes += 1
            return self._status_locked()

    def record(self, submission: Mapping | None) -> dict:
        """Record one human decision through the bound composition."""
        with self._lock:
            return self._composition.record(submission)

    def restore(self) -> dict | None:
        """The persisted record after a restart, or ``None``."""
        with self._lock:
            return self._composition.restore()

    def status(self) -> dict:
        """Counts/state only; names, paths and config never returned."""
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> dict:
        inner = self._composition.status()
        return {
            "bound": True,
            "candidate_revision": inner["candidate_revision"],
            "recorded": inner["recorded"],
            "decision": inner["decision"],
            "records": inner["records"],
            "replays": inner["replays"],
            "refreshes": self._refreshes,
            "conflicts": self._conflicts,
            "launch_authorised": False,
            "human_acceptance_required": inner["human_acceptance_required"],
        }
