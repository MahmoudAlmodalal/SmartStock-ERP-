"""Integrity re-verification of a custodied acceptance archive (#35).

The custody slice records a receipt (digest, byte length,
outcome, approvals) when an exported archive is received, but
nothing yet proves the archive the host still holds is the
same bytes later, when a human reviewer comes to read it.
This slice is that re-verification boundary, fail-closed, and
still never authorises launch:

- Config section
  ``smartstock_acceptance_archive_custody_verification`` is
  read fresh from the host ``config_loader`` on every
  verification and must be exactly ``{"enabled": True}``;
  anything else refuses before the loader is called.
- ``verify(receipt)`` takes the custody receipt record
  exactly as the custody slice recorded it (exact keys, kind,
  version, hex digest, positive byte length, outcome,
  approvals, ``launch_authorised`` False,
  ``human_acceptance_required`` True) and loads the held
  archive through a host-injected ``loader`` callable that
  must return exactly ``{"text": ..., "manifest": ...}``.
- The loaded archive must pass ``import_acceptance_bundle``
  unchanged, its manifest must match the recomputed manifest
  field for field, and the recomputed digest, byte length,
  outcome and approvals must match the receipt field for
  field -- a swapped, truncated or edited archive is a coded
  integrity failure, never repaired or quietly accepted.
- The first verified receipt is pinned: verifying against a
  different receipt afterwards is a coded conflict, so the
  expected archive cannot be swapped under a passing check.
  A loader that raises or returns a malformed shape is a
  coded load failure and leaves state unchanged for retry;
  an integrity failure marks the state ``integrity_failed``
  until a later verification passes again.
- Even a verified approved archive reports
  ``launch_authorised: False`` and
  ``human_acceptance_required: True``: integrity of the
  evidence is not the human launch decision.  ``status`` is
  counts/state only; archive content and digests are never
  returned from it.
"""

from __future__ import annotations

import threading

from smartstock.acceptance_bundle_export_wiring import (
    AcceptanceBundleExportError,
    import_acceptance_bundle,
)

__all__ = [
    "AcceptanceArchiveCustodyVerificationError",
    "AcceptanceArchiveCustodyVerifier",
    "build_acceptance_archive_custody_verifier",
]

_RECEIPT_KEYS = {
    "kind", "version", "export_digest", "byte_length",
    "outcome", "approvals", "launch_authorised",
    "human_acceptance_required",
}
_HEX = set("0123456789abcdef")


class AcceptanceArchiveCustodyVerificationError(Exception):
    """Coded, generic verification refusal (names only)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _valid_receipt(receipt) -> bool:
    if not isinstance(receipt, dict):
        return False
    if set(receipt) != _RECEIPT_KEYS:
        return False
    digest = receipt["export_digest"]
    return (
        receipt["kind"] == "acceptance_archive_custody_receipt"
        and receipt["version"] == 1
        and type(receipt["version"]) is int
        and isinstance(digest, str)
        and len(digest) == 64
        and set(digest) <= _HEX
        and isinstance(receipt["byte_length"], int)
        and not isinstance(receipt["byte_length"], bool)
        and receipt["byte_length"] > 0
        and receipt["outcome"] in ("approved", "rejected")
        and isinstance(receipt["approvals"], int)
        and not isinstance(receipt["approvals"], bool)
        and receipt["approvals"] >= 0
        and receipt["launch_authorised"] is False
        and receipt["human_acceptance_required"] is True
    )


class AcceptanceArchiveCustodyVerifier:
    """Re-verify one custodied archive against its receipt."""

    def __init__(self, config_loader, loader) -> None:
        if not callable(config_loader) or not callable(loader):
            raise AcceptanceArchiveCustodyVerificationError(
                "acceptance_archive_custody_verification"
                "_not_configured"
            )
        self._config_loader = config_loader
        self._loader = loader
        self._lock = threading.Lock()
        # unverified|verified|integrity_failed
        self._state = "unverified"
        self._pinned_receipt = None
        self._outcome = None
        self._verifications = 0
        self._integrity_failures = 0
        self._rejected_actions = 0

    def _require_enabled(self) -> None:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceArchiveCustodyVerificationError(
                "acceptance_archive_custody_verification"
                "_not_configured"
            ) from None
        section = (
            config.get(
                "smartstock_acceptance_archive_custody"
                "_verification"
            )
            if isinstance(config, dict) else None
        )
        if not (
            isinstance(section, dict)
            and set(section) == {"enabled"}
            and section["enabled"] is True
        ):
            raise AcceptanceArchiveCustodyVerificationError(
                "acceptance_archive_custody_verification"
                "_not_enabled"
            )

    def _fail_integrity(self):
        self._state = "integrity_failed"
        self._integrity_failures += 1
        self._rejected_actions += 1
        raise AcceptanceArchiveCustodyVerificationError(
            "acceptance_archive_custody_verification"
            "_integrity_failed"
        )

    def verify(self, receipt) -> dict:
        """Verify the held archive against its custody receipt."""
        with self._lock:
            # Both callbacks are host code. Snapshot before either can change
            # the caller's record. All validated receipt fields are scalars.
            if isinstance(receipt, dict):
                receipt = dict(receipt)
            self._require_enabled()
            if not _valid_receipt(receipt):
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyVerificationError(
                    "acceptance_archive_custody_verification"
                    "_receipt_invalid"
                )
            if self._pinned_receipt is not None and receipt != self._pinned_receipt:
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyVerificationError(
                    "acceptance_archive_custody_verification"
                    "_receipt_conflict"
                )
            try:
                loaded = self._loader()
            except Exception:
                loaded = None
            if not isinstance(loaded, dict) or (
                set(loaded) != {"text", "manifest"}
            ):
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyVerificationError(
                    "acceptance_archive_custody_verification"
                    "_load_failed"
                )
            try:
                imported = import_acceptance_bundle(loaded["text"])
            except AcceptanceBundleExportError:
                self._fail_integrity()
            recomputed = imported["manifest"]
            manifest = loaded["manifest"]
            if not isinstance(manifest, dict) or manifest.keys() != recomputed.keys():
                self._fail_integrity()
            if any(
                type(manifest[key]) is not type(value) or manifest[key] != value
                for key, value in recomputed.items()
            ) or (
                recomputed["export_digest"]
                != receipt["export_digest"]
                or recomputed["byte_length"]
                != receipt["byte_length"]
                or recomputed["outcome"] != receipt["outcome"]
                or recomputed["approvals"] != receipt["approvals"]
            ):
                self._fail_integrity()
            self._pinned_receipt = receipt
            self._outcome = receipt["outcome"]
            self._state = "verified"
            self._verifications += 1
            return {
                "verified": True,
                "outcome": receipt["outcome"],
                "approvals": receipt["approvals"],
                "byte_length": receipt["byte_length"],
                "launch_authorised": False,
                "human_acceptance_required": True,
            }

    def status(self) -> dict:
        """Counts/state only; content/digests never returned."""
        with self._lock:
            return {
                "state": self._state,
                "outcome": self._outcome,
                "verifications": self._verifications,
                "integrity_failures": self._integrity_failures,
                "rejected_actions": self._rejected_actions,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }


def build_acceptance_archive_custody_verifier(
        config_loader, loader) -> AcceptanceArchiveCustodyVerifier:
    """Build one verifier; construction loads nothing."""
    try:
        return AcceptanceArchiveCustodyVerifier(
            config_loader, loader
        )
    except AcceptanceArchiveCustodyVerificationError:
        raise
    except Exception:
        raise AcceptanceArchiveCustodyVerificationError(
            "acceptance_archive_custody_verification"
            "_not_configured"
        ) from None
