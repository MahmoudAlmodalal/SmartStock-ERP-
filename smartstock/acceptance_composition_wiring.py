"""Composition binding for durable human acceptance (#35).

``acceptance_wiring.AcceptanceLedger`` records the exactly-once human
decision, ``acceptance_store_wiring.AcceptanceStore`` seals it, and
``acceptance_file_store_wiring.AcceptanceFileStore`` persists it in a
host-owned directory -- but until now a deployed host had to wire the
three together by hand and could bind them to different candidate
revisions.  This module composes them from one host configuration:
every section must be present and enabled, the ledger and store
revisions must match exactly, a decision is recorded through the
ledger and persisted through the store in one call, an identical
replay after a host restart returns the stored record, and a
different decision for the same revision is a conflict, never an
overwrite.  Errors stay coded and generic (component codes pass
through unchanged), status carries counts/state only, and recording
or restoring acceptance still never authorises a launch.
"""

from __future__ import annotations

from typing import Mapping

try:  # Package import on a deployed host.
    from smartstock.acceptance_file_store_wiring import AcceptanceFileStore
    from smartstock.acceptance_store_wiring import AcceptanceStore
    from smartstock.acceptance_wiring import AcceptanceLedger
except ImportError:  # Flat import in isolated unit runs.
    from acceptance_file_store_wiring import AcceptanceFileStore  # type: ignore
    from acceptance_store_wiring import AcceptanceStore  # type: ignore
    from acceptance_wiring import AcceptanceLedger  # type: ignore

__all__ = ["AcceptanceCompositionError", "AcceptanceComposition"]

_SECTIONS = (
    "smartstock_acceptance",
    "smartstock_acceptance_store",
    "smartstock_acceptance_file_store",
)


class AcceptanceCompositionError(Exception):
    """Coded, generic composition refusal (no config detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AcceptanceComposition:
    """Ledger + sealed store + file store, bound to one revision."""

    def __init__(self, config: Mapping | None) -> None:
        if not isinstance(config, Mapping):
            raise AcceptanceCompositionError("acceptance_composition_not_configured")
        for key in _SECTIONS:
            section = config.get(key)
            if not isinstance(section, Mapping) or section.get("enabled") is not True:
                raise AcceptanceCompositionError(
                    "acceptance_composition_not_configured"
                )
        ledger_revision = config["smartstock_acceptance"].get("candidate_revision")
        store_revision = config["smartstock_acceptance_store"].get(
            "candidate_revision"
        )
        if (
            not isinstance(ledger_revision, str)
            or ledger_revision != store_revision
        ):
            # Refuse before constructing anything: a decision must
            # never be recorded for one revision and sealed for another.
            raise AcceptanceCompositionError("acceptance_composition_revision_mismatch")
        # Component constructors validate their own sections and raise
        # their own coded errors, which pass through unchanged.
        self._ledger = AcceptanceLedger(config)
        self._file_store = AcceptanceFileStore(config)
        read_bytes, write_bytes = self._file_store.acceptance_store_callables()
        self._store = AcceptanceStore(config, read_bytes, write_bytes)
        self._revision = ledger_revision
        self._records = 0
        self._replays = 0

    def record(self, submission: Mapping | None) -> dict:
        """Record one decision and persist it exactly once.

        After a restart the ledger is empty but the store is not: an
        identical submission replays from disk, a different one
        conflicts in the store and is never written over.
        """
        record = self._ledger.record(submission)
        stored = self._store.save(record)
        if stored.get("replayed"):
            self._replays += 1
        else:
            self._records += 1
        return stored

    def restore(self) -> dict | None:
        """The persisted record after a restart, or ``None``."""
        return self._store.load()

    def status(self) -> dict:
        """Counts/state only; names, paths and content never returned."""
        stored = self._store.load()
        return {
            "candidate_revision": self._revision,
            "recorded": stored is not None,
            "decision": stored["decision"] if stored else None,
            "records": self._records,
            "replays": self._replays,
            "file_store": self._file_store.status(),
            "launch_authorised": False,
            "human_acceptance_required": stored is None,
        }
