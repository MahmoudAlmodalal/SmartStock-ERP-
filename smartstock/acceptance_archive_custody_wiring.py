"""Custody receipt for an exported acceptance archive (#35).

The bundle export slice produces one canonical archive text plus
its manifest, but nothing yet proves the archive was received
intact by whoever keeps it for the human launch review.  This
slice is that receipt boundary, fail-closed, and still never
authorises launch:

- Config section ``smartstock_acceptance_archive_custody`` is
  read fresh from the host ``config_loader`` on every receipt
  and must be exactly ``{"enabled": True}``; anything else
  refuses before any state changes.
- ``receive(text, manifest)`` accepts only an archive that
  passes ``import_acceptance_bundle`` unchanged, and only when
  the supplied manifest matches the recomputed manifest field
  for field -- a manifest describing different bytes, outcome
  or approvals is refused, never trusted.
- Receipt is recorded through a host-injected ``recorder``
  callable, exactly once: it receives only the manifest facts
  (digest, byte length, outcome, approvals), never the archive
  text or bundle content, and must return exactly ``True``.
  A recorder that raises or returns anything else leaves the
  custodian awaiting, so the same archive can be retried; the
  receipt is never half-recorded here.
- Re-receiving the identical archive is a replay that does
  not call the recorder again; a different archive after a
  receipt is a coded conflict, so one custodian can never
  quietly swap the archive it holds.
- Even a received approved archive reports
  ``launch_authorised: False`` and
  ``human_acceptance_required: True``: custody is evidence
  handling for a separate human launch decision, not the
  decision itself.  ``status`` is counts/state only; archive
  content and digests are never returned from it.
"""

from __future__ import annotations

import copy
import threading

from smartstock.acceptance_bundle_export_wiring import (
    AcceptanceBundleExportError,
    import_acceptance_bundle,
)

__all__ = [
    "AcceptanceArchiveCustodyError",
    "AcceptanceArchiveCustodian",
    "build_acceptance_archive_custodian",
]


class AcceptanceArchiveCustodyError(Exception):
    """Coded, generic custody refusal (names only, no values)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AcceptanceArchiveCustodian:
    """Receive one exported archive into recorded custody."""

    def __init__(self, config_loader, recorder) -> None:
        if not callable(config_loader) or not callable(recorder):
            raise AcceptanceArchiveCustodyError(
                "acceptance_archive_custody_not_configured"
            )
        self._config_loader = config_loader
        self._recorder = recorder
        self._lock = threading.Lock()
        # awaiting_archive|received
        self._state = "awaiting_archive"
        self._export_digest = None
        self._outcome = None
        self._receipts = 0
        self._replays = 0
        self._rejected_actions = 0

    def _require_enabled(self) -> None:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceArchiveCustodyError(
                "acceptance_archive_custody_not_configured"
            ) from None
        section = (
            config.get("smartstock_acceptance_archive_custody")
            if isinstance(config, dict) else None
        )
        if section != {"enabled": True}:
            raise AcceptanceArchiveCustodyError(
                "acceptance_archive_custody_not_enabled"
            )

    def receive(self, text, manifest) -> dict:
        """Record custody exactly once; identical is a replay."""
        with self._lock:
            self._require_enabled()
            try:
                imported = import_acceptance_bundle(text)
            except AcceptanceBundleExportError:
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyError(
                    "acceptance_archive_custody_archive_invalid"
                ) from None
            recomputed = imported["manifest"]
            if not isinstance(manifest, dict) or (
                manifest != recomputed
            ):
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyError(
                    "acceptance_archive_custody_manifest_mismatch"
                )
            if self._state == "received":
                if recomputed["export_digest"] != (
                    self._export_digest
                ):
                    self._rejected_actions += 1
                    raise AcceptanceArchiveCustodyError(
                        "acceptance_archive_custody_already_received"
                    )
                self._replays += 1
                return self._receipt(recomputed, replay=True)
            record = {
                "kind": "acceptance_archive_custody_receipt",
                "version": 1,
                "export_digest": recomputed["export_digest"],
                "byte_length": recomputed["byte_length"],
                "outcome": recomputed["outcome"],
                "approvals": recomputed["approvals"],
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
            try:
                recorded = self._recorder(copy.deepcopy(record))
            except Exception:
                recorded = None
            if recorded is not True:
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyError(
                    "acceptance_archive_custody_record_failed"
                )
            self._state = "received"
            self._export_digest = recomputed["export_digest"]
            self._outcome = recomputed["outcome"]
            self._receipts += 1
            return self._receipt(recomputed, replay=False)

    @staticmethod
    def _receipt(manifest, replay) -> dict:
        return {
            "received": True,
            "replay": replay,
            "outcome": manifest["outcome"],
            "approvals": manifest["approvals"],
            "byte_length": manifest["byte_length"],
            "launch_authorised": False,
            "human_acceptance_required": True,
        }

    def status(self) -> dict:
        """Counts/state only; content/digests never returned."""
        with self._lock:
            return {
                "state": self._state,
                "outcome": self._outcome,
                "receipts": self._receipts,
                "replays": self._replays,
                "rejected_actions": self._rejected_actions,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }


def build_acceptance_archive_custodian(
        config_loader, recorder) -> AcceptanceArchiveCustodian:
    """Build one custodian; construction receives nothing."""
    try:
        return AcceptanceArchiveCustodian(config_loader, recorder)
    except AcceptanceArchiveCustodyError:
        raise
    except Exception:
        raise AcceptanceArchiveCustodyError(
            "acceptance_archive_custody_not_configured"
        ) from None
