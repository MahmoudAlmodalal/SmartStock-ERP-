"""Durable store wiring for the human acceptance record (#35).

Persists the exactly-once acceptance record produced by
``acceptance_wiring.AcceptanceLedger`` through host-injected byte
callables, so a decision survives a host restart instead of living only
in process memory.  The host supplies ``read_bytes()`` (``bytes`` or
``None`` when nothing is stored) and ``write_bytes_if_absent(data)``
(``True`` only when this call created the record).  Stored bytes are a
canonical-JSON envelope sealed with a SHA-256 checksum and bound to one
configured candidate revision; anything malformed, tampered with, or
bound to another revision is refused, never repaired or overwritten.
An identical replay returns the stored record; a different decision
for the same revision is a conflict.  Results carry codes and counts
only, and persisting acceptance still never authorises a launch.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Callable, Mapping

__all__ = ["AcceptanceStoreError", "AcceptanceStore"]

_CONFIG_KEY = "smartstock_acceptance_store"
_REVISION_RE = re.compile(r"^[0-9a-f]{7,64}$")
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
_DECISIONS = ("accepted", "rejected")
_MAX_BYTES = 16384
_RECORD_KEYS = {
    "candidate_revision",
    "decision",
    "reason_code",
    "sections_passed",
    "sections_required",
    "fingerprint",
    "replayed",
    "launch_authorised",
    "human_acceptance_recorded",
}


class AcceptanceStoreError(Exception):
    """Coded, generic store refusal (no stored content leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _canonical(value: Mapping) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


class AcceptanceStore:
    """Exactly-once durable persistence for one acceptance record."""

    def __init__(
        self,
        config: Mapping | None,
        read_bytes: Callable[[], bytes | None] | None,
        write_bytes_if_absent: Callable[[bytes], bool] | None,
    ) -> None:
        cfg = config.get(_CONFIG_KEY) if isinstance(config, Mapping) else None
        if not isinstance(cfg, Mapping) or cfg.get("enabled") is not True:
            raise AcceptanceStoreError("acceptance_store_not_configured")
        if set(cfg) - {"enabled", "candidate_revision"}:
            raise AcceptanceStoreError("acceptance_store_config_invalid")
        revision = cfg.get("candidate_revision")
        if not isinstance(revision, str) or not _REVISION_RE.match(revision):
            raise AcceptanceStoreError("acceptance_store_config_invalid")
        if not callable(read_bytes) or not callable(write_bytes_if_absent):
            raise AcceptanceStoreError("acceptance_store_config_invalid")
        self._revision = revision
        self._read = read_bytes
        self._write = write_bytes_if_absent

    def _validate_record(self, record: object) -> dict:
        if not isinstance(record, Mapping) or set(record) != _RECORD_KEYS:
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        if record.get("candidate_revision") != self._revision:
            raise AcceptanceStoreError("acceptance_store_revision_mismatch")
        if record.get("decision") not in _DECISIONS:
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        reason = record.get("reason_code")
        if not isinstance(reason, str) or not _CODE_RE.match(reason):
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        passed = record.get("sections_passed")
        required = record.get("sections_required")
        if (
            not isinstance(passed, int)
            or isinstance(passed, bool)
            or not isinstance(required, int)
            or isinstance(required, bool)
            or required < 1
            or passed < 0
            or passed > required
        ):
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        if record["decision"] == "accepted" and passed != required:
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        fingerprint = record.get("fingerprint")
        if not isinstance(fingerprint, str) or not _FINGERPRINT_RE.match(fingerprint):
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        if record.get("launch_authorised") is not False:
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        if record.get("human_acceptance_recorded") is not True:
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        if not isinstance(record.get("replayed"), bool):
            raise AcceptanceStoreError("acceptance_store_record_invalid")
        # The replay flag describes one call, not the decision; the
        # stored form always carries it as False.
        return dict(record, replayed=False)

    def _envelope(self, record: Mapping) -> bytes:
        body = {
            "version": 1,
            "candidate_revision": self._revision,
            "record": dict(record),
        }
        sealed = dict(body, checksum=hashlib.sha256(_canonical(body)).hexdigest())
        return _canonical(sealed)

    def load(self) -> dict | None:
        """Return the stored record, or ``None`` when nothing is stored."""
        try:
            raw = self._read()
        except Exception:
            raise AcceptanceStoreError("acceptance_store_read_failed") from None
        if raw is None:
            return None
        if not isinstance(raw, (bytes, bytearray)) or not raw or len(raw) > _MAX_BYTES:
            raise AcceptanceStoreError("acceptance_store_corrupt")
        try:
            envelope = json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise AcceptanceStoreError("acceptance_store_corrupt") from None
        if not isinstance(envelope, Mapping) or set(envelope) != {
            "version",
            "candidate_revision",
            "record",
            "checksum",
        }:
            raise AcceptanceStoreError("acceptance_store_corrupt")
        if envelope.get("version") != 1:
            raise AcceptanceStoreError("acceptance_store_corrupt")
        if envelope.get("candidate_revision") != self._revision:
            raise AcceptanceStoreError("acceptance_store_revision_mismatch")
        body = {k: envelope[k] for k in ("version", "candidate_revision", "record")}
        checksum = envelope.get("checksum")
        if checksum != hashlib.sha256(_canonical(body)).hexdigest():
            raise AcceptanceStoreError("acceptance_store_corrupt")
        return self._validate_record(envelope.get("record"))

    def save(self, record: Mapping | None) -> dict:
        """Persist one record exactly once; identical replay is returned."""
        validated = self._validate_record(record)
        existing = self.load()
        if existing is not None:
            if existing["fingerprint"] == validated["fingerprint"]:
                return dict(existing, replayed=True)
            raise AcceptanceStoreError("acceptance_store_conflict")
        try:
            created = self._write(self._envelope(validated))
        except Exception:
            raise AcceptanceStoreError("acceptance_store_write_failed") from None
        if created is True:
            return dict(validated)
        if created is not False:
            raise AcceptanceStoreError("acceptance_store_write_failed")
        # Another writer won the race between load and write; the stored
        # record decides replay versus conflict, never an overwrite.
        raced = self.load()
        if raced is not None and raced["fingerprint"] == validated["fingerprint"]:
            return dict(raced, replayed=True)
        raise AcceptanceStoreError("acceptance_store_conflict")

    def status(self) -> dict:
        """Counts/state only; stored content is never echoed back."""
        record = self.load()
        return {
            "candidate_revision": self._revision,
            "stored": record is not None,
            "decision": record["decision"] if record else None,
            "launch_authorised": False,
            "human_acceptance_required": record is None,
        }
