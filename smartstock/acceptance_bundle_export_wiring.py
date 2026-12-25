"""Canonical archive export/import for the sealed bundle (#35).

The acceptance bundle seals rehearsal evidence with its sign-off
decision, but the sealed record still lives inside the host that
recorded it.  A human launch review needs the bundle outside
that host -- archived, handed over, re-checked later -- without
any chance that the copy was edited, reordered or truncated on
the way.  This slice is that archive boundary, fail-closed, and
still never authorises launch:

- Config section ``smartstock_acceptance_bundle_export`` is read
  fresh from the host ``config_loader`` on every export and must
  be exactly ``{"enabled": True}``; anything else refuses before
  any state changes.  Import is read-only verification and needs
  no config, like bundle verification itself.
- ``export(bundle)`` accepts only a bundle that passes
  ``verify_acceptance_bundle`` unchanged, and emits exactly one
  canonical text form: sorted keys, compact separators, one
  trailing newline.  The manifest beside it carries the SHA-256
  of that exact text, its byte length, the decision outcome and
  approval count -- enough to check an archived copy without
  opening it.
- Exporting is exactly-once per exporter: re-exporting the
  identical bundle is a replay returning the identical text, a
  different bundle after exporting is a coded conflict, so one
  exporter can never quietly produce two different archives.
- ``import_bundle(text)`` is strict: text only, bounded size,
  no duplicate JSON keys at any level, the text must already be
  the canonical form byte for byte (pretty-printed, reordered
  or newline-variant copies are refused, not normalised), and
  the parsed bundle must pass full bundle verification.  Any
  tampering with evidence, decision or digests is refused.
- Even an exported approved bundle reports
  ``launch_authorised: False`` and
  ``human_acceptance_required: True``: the archive is evidence
  for a separate human launch decision, not the decision
  itself.  ``status`` is counts/state only; bundle content and
  digests are never returned from it.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading

from smartstock.acceptance_bundle_wiring import (
    AcceptanceBundleError,
    verify_acceptance_bundle,
)

__all__ = [
    "AcceptanceBundleExportError",
    "AcceptanceBundleExporter",
    "build_acceptance_bundle_exporter",
    "import_acceptance_bundle",
]

_MAX_EXPORT_BYTES = 65_536


class AcceptanceBundleExportError(Exception):
    """Coded, generic export refusal (names only, no values)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _canonical_text(bundle) -> str:
    return json.dumps(
        bundle, sort_keys=True, separators=(",", ":"),
    ) + "\n"


def _manifest(text: str, verified: dict) -> dict:
    encoded = text.encode("utf-8")
    return {
        "kind": "acceptance_evidence_bundle_export",
        "version": 1,
        "export_digest": hashlib.sha256(encoded).hexdigest(),
        "byte_length": len(encoded),
        "outcome": verified["outcome"],
        "approvals": verified["approvals"],
        "launch_authorised": False,
        "human_acceptance_required": True,
    }


def _no_duplicate_keys(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise AcceptanceBundleExportError(
                "acceptance_bundle_export_invalid"
            )
        record[key] = value
    return record


def import_acceptance_bundle(text) -> dict:
    """Parse one canonical archive text back to a verified bundle."""
    if not isinstance(text, str):
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_invalid"
        )
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError:
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_invalid"
        ) from None
    if not encoded or len(encoded) > _MAX_EXPORT_BYTES:
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_invalid"
        )
    try:
        bundle = json.loads(
            text, object_pairs_hook=_no_duplicate_keys,
        )
    except AcceptanceBundleExportError:
        raise
    except Exception:
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_invalid"
        ) from None
    if not isinstance(bundle, dict):
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_invalid"
        )
    # Byte-for-byte canonical form only; never normalise a copy.
    if _canonical_text(bundle) != text:
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_not_canonical"
        )
    try:
        verified = verify_acceptance_bundle(bundle)
    except AcceptanceBundleError:
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_invalid"
        ) from None
    return {
        "bundle": copy.deepcopy(bundle),
        "manifest": _manifest(text, verified),
        "valid": True,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }


class AcceptanceBundleExporter:
    """Export one sealed bundle to its canonical archive text."""

    def __init__(self, config_loader) -> None:
        if not callable(config_loader):
            raise AcceptanceBundleExportError(
                "acceptance_bundle_export_not_configured"
            )
        self._config_loader = config_loader
        self._lock = threading.Lock()
        # awaiting_bundle|exported
        self._state = "awaiting_bundle"
        self._export_digest = None
        self._outcome = None
        self._exports = 0
        self._replays = 0
        self._rejected_actions = 0

    def _require_enabled(self) -> None:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceBundleExportError(
                "acceptance_bundle_export_not_configured"
            ) from None
        section = (
            config.get("smartstock_acceptance_bundle_export")
            if isinstance(config, dict) else None
        )
        if section != {"enabled": True}:
            raise AcceptanceBundleExportError(
                "acceptance_bundle_export_not_enabled"
            )

    def export(self, bundle) -> dict:
        """Export exactly once; identical re-export is a replay."""
        with self._lock:
            self._require_enabled()
            try:
                verified = verify_acceptance_bundle(bundle)
            except AcceptanceBundleError:
                self._rejected_actions += 1
                raise AcceptanceBundleExportError(
                    "acceptance_bundle_export_bundle_invalid"
                ) from None
            text = _canonical_text(bundle)
            manifest = _manifest(text, verified)
            if self._state == "exported":
                if manifest["export_digest"] != (
                    self._export_digest
                ):
                    self._rejected_actions += 1
                    raise AcceptanceBundleExportError(
                        "acceptance_bundle_export_already_exported"
                    )
                self._replays += 1
            else:
                self._state = "exported"
                self._export_digest = manifest["export_digest"]
                self._outcome = verified["outcome"]
                self._exports += 1
            return {
                "text": text,
                "manifest": manifest,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }

    def status(self) -> dict:
        """Counts/state only; content/digests never returned."""
        with self._lock:
            return {
                "state": self._state,
                "outcome": self._outcome,
                "exports": self._exports,
                "replays": self._replays,
                "rejected_actions": self._rejected_actions,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }


def build_acceptance_bundle_exporter(
        config_loader) -> AcceptanceBundleExporter:
    """Build one exporter; construction exports nothing."""
    try:
        return AcceptanceBundleExporter(config_loader)
    except AcceptanceBundleExportError:
        raise
    except Exception:
        raise AcceptanceBundleExportError(
            "acceptance_bundle_export_not_configured"
        ) from None
