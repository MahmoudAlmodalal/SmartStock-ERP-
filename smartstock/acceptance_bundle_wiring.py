"""Sealed evidence bundle over rehearsal + sign-off (#35).

The rehearsal records one evidence record and the sign-off
packet records one decision bound to that evidence by digest,
but the two records live apart: nothing proved later that a
decision and an evidence record belonged to the same run, or
that neither was altered after the fact.  This slice seals
them into one bundle, fail-closed, and still never authorises
launch:

- Config section ``smartstock_acceptance_bundle`` is read
  fresh from the host ``config_loader`` on every seal and must
  be exactly ``{"enabled": True}``; anything else refuses
  before any state changes.
- ``seal(evidence, decision)`` accepts only the exact shapes
  the rehearsal and sign-off record -- passed evidence with
  ``launch_authorised`` false, and a decision whose
  ``evidence_digest`` is the SHA-256 of the canonical
  evidence.  An approved decision must carry at least two
  approvals (the sign-off packet's minimum approver count);
  a rejected one may carry any bounded count.  The bundle
  handed to the host ``record_bundle`` callable carries both
  records plus a ``bundle_digest`` over their canonical pair,
  so any later edit to either record breaks verification.
- Sealing is exactly-once: re-sealing the identical pair is
  a replay that records nothing new, a different pair after
  sealing is a coded conflict, and if recording fails the
  seal raises a coded refusal and may be retried -- an
  unrecorded bundle must not read as sealed.
- ``verify(bundle)`` is a read-only integrity check that
  needs no config: exact bundle shape, both record shapes,
  evidence/decision digest binding and bundle digest all
  recomputed.  It returns outcome/state only.
- Even a sealed approved bundle reports
  ``launch_authorised: False`` and
  ``human_acceptance_required: True``: it is archived
  evidence for a separate human launch decision, not the
  decision itself.  ``status`` is counts/state only; record
  content and digests are never returned.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading

__all__ = [
    "AcceptanceBundleError",
    "AcceptanceBundle",
    "build_acceptance_bundle",
    "verify_acceptance_bundle",
]

_EVIDENCE_KEYS = {
    "kind", "outcome", "failed_phase", "failure_code",
    "duration_ms", "launch_authorised",
    "human_acceptance_required",
}
_DECISION_KEYS = {
    "kind", "outcome", "evidence_digest", "approvals",
    "launch_authorised", "human_acceptance_required",
}
_BUNDLE_KEYS = {
    "kind", "version", "evidence", "decision",
    "bundle_digest", "launch_authorised",
    "human_acceptance_required",
}
_MAX_DURATION_MS = 3_600_000
_MAX_APPROVALS = 100
_HEX = set("0123456789abcdef")


class AcceptanceBundleError(Exception):
    """Coded, generic bundle refusal (names only, no values)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _digest(value) -> str:
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _is_digest(value) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and set(value) <= _HEX
    )


def _valid_evidence(evidence) -> bool:
    if not isinstance(evidence, dict):
        return False
    if set(evidence) != _EVIDENCE_KEYS:
        return False
    duration = evidence["duration_ms"]
    return (
        evidence["kind"] == "acceptance_rehearsal"
        and evidence["outcome"] == "passed"
        and evidence["failed_phase"] is None
        and evidence["failure_code"] is None
        and isinstance(duration, int)
        and not isinstance(duration, bool)
        and 0 <= duration <= _MAX_DURATION_MS
        and evidence["launch_authorised"] is False
        and evidence["human_acceptance_required"] is True
    )


def _valid_decision(decision, evidence) -> bool:
    if not isinstance(decision, dict):
        return False
    if set(decision) != _DECISION_KEYS:
        return False
    approvals = decision["approvals"]
    if (
        not isinstance(approvals, int)
        or isinstance(approvals, bool)
        or not 0 <= approvals <= _MAX_APPROVALS
    ):
        return False
    if decision["outcome"] == "approved" and approvals < 2:
        return False
    return (
        decision["kind"] == "acceptance_signoff"
        and decision["outcome"] in ("approved", "rejected")
        and _is_digest(decision["evidence_digest"])
        and decision["evidence_digest"] == _digest(evidence)
        and decision["launch_authorised"] is False
        and decision["human_acceptance_required"] is True
    )


def _bundle(evidence, decision) -> dict:
    return {
        "kind": "acceptance_evidence_bundle",
        "version": 1,
        "evidence": copy.deepcopy(evidence),
        "decision": copy.deepcopy(decision),
        "bundle_digest": _digest(
            {"evidence": evidence, "decision": decision}
        ),
        "launch_authorised": False,
        "human_acceptance_required": True,
    }


def verify_acceptance_bundle(bundle) -> dict:
    """Recompute every binding; outcome/state only returned."""
    if (
        not isinstance(bundle, dict)
        or set(bundle) != _BUNDLE_KEYS
        or bundle["kind"] != "acceptance_evidence_bundle"
        or type(bundle["version"]) is not int
        or bundle["version"] != 1
        or bundle["launch_authorised"] is not False
        or bundle["human_acceptance_required"] is not True
        or not _valid_evidence(bundle["evidence"])
        or not _valid_decision(
            bundle["decision"], bundle["evidence"]
        )
        or not _is_digest(bundle["bundle_digest"])
        or bundle["bundle_digest"] != _digest({
            "evidence": bundle["evidence"],
            "decision": bundle["decision"],
        })
    ):
        raise AcceptanceBundleError(
            "acceptance_bundle_invalid"
        )
    return {
        "valid": True,
        "outcome": bundle["decision"]["outcome"],
        "approvals": bundle["decision"]["approvals"],
        "launch_authorised": False,
        "human_acceptance_required": True,
    }


class AcceptanceBundle:
    """Seal one evidence+decision pair into one bundle."""

    def __init__(self, record_bundle, config_loader) -> None:
        if not callable(record_bundle) or not callable(
            config_loader
        ):
            raise AcceptanceBundleError(
                "acceptance_bundle_not_configured"
            )
        self._record = record_bundle
        self._config_loader = config_loader
        self._lock = threading.Lock()
        # awaiting_pair|sealed
        self._state = "awaiting_pair"
        self._bundle_digest = None
        self._outcome = None
        self._bundles_recorded = 0
        self._record_failures = 0
        self._rejected_actions = 0
        self._pending_bundle = None

    def _require_enabled(self) -> None:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceBundleError(
                "acceptance_bundle_not_configured"
            ) from None
        section = (
            config.get("smartstock_acceptance_bundle")
            if isinstance(config, dict) else None
        )
        if section != {"enabled": True}:
            raise AcceptanceBundleError(
                "acceptance_bundle_not_enabled"
            )

    def _flush_record_locked(self) -> None:
        if self._pending_bundle is None:
            return
        try:
            self._record(copy.deepcopy(self._pending_bundle))
        except Exception:
            self._record_failures += 1
            raise AcceptanceBundleError(
                "acceptance_bundle_record_failed"
            ) from None
        self._pending_bundle = None
        self._bundles_recorded += 1

    def seal(self, evidence, decision) -> dict:
        """Seal the pair exactly once; identical replay is free."""
        with self._lock:
            self._require_enabled()
            if not _valid_evidence(evidence) or not (
                _valid_decision(decision, evidence)
            ):
                self._rejected_actions += 1
                raise AcceptanceBundleError(
                    "acceptance_bundle_pair_invalid"
                )
            bundle = _bundle(evidence, decision)
            if self._state == "sealed":
                if bundle["bundle_digest"] != (
                    self._bundle_digest
                ):
                    self._rejected_actions += 1
                    raise AcceptanceBundleError(
                        "acceptance_bundle_already_sealed"
                    )
                # Replay: retry only an unrecorded bundle.
                self._flush_record_locked()
                return self._status_locked()
            self._state = "sealed"
            self._bundle_digest = bundle["bundle_digest"]
            self._outcome = decision["outcome"]
            self._pending_bundle = bundle
            self._flush_record_locked()
            return self._status_locked()

    def _status_locked(self) -> dict:
        return {
            "state": self._state,
            "outcome": self._outcome,
            "bundles_recorded": self._bundles_recorded,
            "record_pending": self._pending_bundle is not None,
            "record_failures": self._record_failures,
            "rejected_actions": self._rejected_actions,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }

    def status(self) -> dict:
        """Counts/state only; content/digests never returned."""
        with self._lock:
            return self._status_locked()


def build_acceptance_bundle(record_bundle, config_loader
                            ) -> AcceptanceBundle:
    """Build one bundle sealer; construction records nothing."""
    try:
        return AcceptanceBundle(record_bundle, config_loader)
    except AcceptanceBundleError:
        raise
    except Exception:
        raise AcceptanceBundleError(
            "acceptance_bundle_not_configured"
        ) from None
