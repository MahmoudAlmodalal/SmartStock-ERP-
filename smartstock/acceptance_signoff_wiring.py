"""Human sign-off packet over rehearsal evidence (#35).

``AcceptanceRehearsal`` records exactly one evidence record and
always leaves ``human_acceptance_required`` true, but nothing
validated that record's shape or collected the human decisions
against it, so sign-off could be improvised over a failed,
tampered or incomplete record.  This slice is that packet,
fail-closed, and it still never authorises launch:

- Config section ``smartstock_acceptance_signoff`` is read fresh
  from the host ``config_loader`` on every action and must be
  exactly ``{"enabled": True, "approvers": [...]}`` with at
  least two distinct non-empty approver ids; anything else
  refuses before any state changes.
- ``review(evidence)`` is exactly-once: only the exact evidence
  shape the rehearsal records is accepted -- kind, a passed
  outcome, no failed phase/code, a bounded integer duration,
  ``launch_authorised`` false and ``human_acceptance_required``
  true.  The packet binds decisions to a SHA-256 digest of the
  canonical evidence, so approvals cannot drift to another run.
- ``approve(approver)`` accepts each configured approver once;
  when every configured approver has approved, exactly one
  decision record is handed to the host ``record_decision``
  callable.  ``reject(approver)`` from any configured approver
  is terminal and records a rejection the same way.  If
  recording fails, the action raises a coded refusal and may be
  retried -- an unrecorded sign-off must not read as decided.
- Even a fully approved packet reports
  ``launch_authorised: False``: it is evidence that humans
  signed off, for a separate human launch decision.  ``status``
  is counts/state only; approver ids and evidence content are
  never returned.
"""

from __future__ import annotations

import hashlib
import json
import threading

__all__ = [
    "AcceptanceSignoffError",
    "AcceptanceSignoff",
    "build_acceptance_signoff",
]

_EVIDENCE_KEYS = {
    "kind", "outcome", "failed_phase", "failure_code",
    "duration_ms", "launch_authorised",
    "human_acceptance_required",
}
_MAX_DURATION_MS = 3_600_000


class AcceptanceSignoffError(Exception):
    """Coded, generic sign-off refusal (names only, no values)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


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


class AcceptanceSignoff:
    """Validate rehearsal evidence, collect human decisions."""

    def __init__(self, record_decision, config_loader) -> None:
        if not callable(record_decision) or not callable(
            config_loader
        ):
            raise AcceptanceSignoffError(
                "acceptance_signoff_not_configured"
            )
        self._record = record_decision
        self._config_loader = config_loader
        self._lock = threading.Lock()
        # awaiting_evidence|awaiting_approvals|approved|rejected
        self._state = "awaiting_evidence"
        self._digest = None
        self._approvals = set()
        self._rejected_actions = 0
        self._decisions_recorded = 0
        self._record_failures = 0
        self._pending_record = None

    def _approvers(self) -> list:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceSignoffError(
                "acceptance_signoff_not_configured"
            ) from None
        section = (
            config.get("smartstock_acceptance_signoff")
            if isinstance(config, dict) else None
        )
        if (
            not isinstance(section, dict)
            or set(section) != {"enabled", "approvers"}
            or section.get("enabled") is not True
        ):
            raise AcceptanceSignoffError(
                "acceptance_signoff_not_enabled"
            )
        approvers = section["approvers"]
        if (
            not isinstance(approvers, list)
            or len(approvers) < 2
            or any(
                not isinstance(item, str) or not item.strip()
                for item in approvers
            )
            or len(set(approvers)) != len(approvers)
        ):
            raise AcceptanceSignoffError(
                "acceptance_signoff_not_enabled"
            )
        return list(approvers)

    def review(self, evidence) -> dict:
        """Bind the packet to one passed rehearsal evidence."""
        with self._lock:
            self._approvers()
            if self._state != "awaiting_evidence":
                self._rejected_actions += 1
                raise AcceptanceSignoffError(
                    "acceptance_signoff_already_reviewed"
                )
            if not _valid_evidence(evidence):
                self._rejected_actions += 1
                raise AcceptanceSignoffError(
                    "acceptance_signoff_evidence_invalid"
                )
            canonical = json.dumps(
                evidence, sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            self._digest = hashlib.sha256(canonical).hexdigest()
            self._state = "awaiting_approvals"
            return self._status_locked()

    def _flush_record_locked(self) -> None:
        if self._pending_record is None:
            return
        try:
            self._record(dict(self._pending_record))
        except Exception:
            self._record_failures += 1
            raise AcceptanceSignoffError(
                "acceptance_signoff_record_failed"
            ) from None
        self._pending_record = None
        self._decisions_recorded += 1

    def _decide_locked(self, outcome: str) -> dict:
        self._state = outcome
        self._pending_record = {
            "kind": "acceptance_signoff",
            "outcome": outcome,
            "evidence_digest": self._digest,
            "approvals": len(self._approvals),
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
        self._flush_record_locked()
        return self._status_locked()

    def _check_actor_locked(self, approver, approvers) -> None:
        if self._state == "awaiting_evidence":
            self._rejected_actions += 1
            raise AcceptanceSignoffError(
                "acceptance_signoff_evidence_required"
            )
        if self._state in ("approved", "rejected"):
            # Retry only an unrecorded terminal decision.
            if self._pending_record is not None:
                self._flush_record_locked()
                return
            self._rejected_actions += 1
            raise AcceptanceSignoffError(
                "acceptance_signoff_already_decided"
            )
        if approver not in approvers:
            self._rejected_actions += 1
            raise AcceptanceSignoffError(
                "acceptance_signoff_approver_unknown"
            )

    def approve(self, approver) -> dict:
        """Record one configured approver's approval."""
        with self._lock:
            approvers = self._approvers()
            self._check_actor_locked(approver, approvers)
            if self._state != "awaiting_approvals":
                return self._status_locked()
            if approver in self._approvals:
                self._rejected_actions += 1
                raise AcceptanceSignoffError(
                    "acceptance_signoff_already_approved"
                )
            self._approvals.add(approver)
            if set(approvers) <= self._approvals:
                return self._decide_locked("approved")
            return self._status_locked()

    def reject(self, approver) -> dict:
        """Any configured approver may terminally reject."""
        with self._lock:
            approvers = self._approvers()
            self._check_actor_locked(approver, approvers)
            if self._state != "awaiting_approvals":
                return self._status_locked()
            return self._decide_locked("rejected")

    def _status_locked(self) -> dict:
        return {
            "state": self._state,
            "approvals": len(self._approvals),
            "evidence_bound": self._digest is not None,
            "decisions_recorded": self._decisions_recorded,
            "record_failures": self._record_failures,
            "rejected_actions": self._rejected_actions,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }

    def status(self) -> dict:
        """Counts/state only; ids and evidence never returned."""
        with self._lock:
            return self._status_locked()


def build_acceptance_signoff(record_decision, config_loader
                             ) -> AcceptanceSignoff:
    """Build one sign-off packet; construction records nothing."""
    try:
        return AcceptanceSignoff(record_decision, config_loader)
    except AcceptanceSignoffError:
        raise
    except Exception:
        raise AcceptanceSignoffError(
            "acceptance_signoff_not_configured"
        ) from None
