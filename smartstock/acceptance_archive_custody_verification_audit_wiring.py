"""Audit trail for periodic custody re-verification (#35).

The custody verification slice can prove, on demand, that the
archive the host still holds matches its custody receipt, but
a host that re-verifies on a schedule needs a durable,
gap-free record of every check -- including the failures --
before a human reviewer can trust that the evidence stayed
intact between checks.  This slice is that audit boundary,
fail-closed, and still never authorises launch:

- Config section
  ``smartstock_acceptance_archive_custody_verification_audit``
  is read fresh from the host ``config_loader`` on every run
  and must be exactly ``{"enabled": True}`` (literal boolean);
  anything else refuses before the verifier is called.
- ``run(receipt)`` delegates to the injected verifier's
  ``verify(receipt)`` exactly once and turns the outcome into
  one audit entry: a verified result must carry exactly the
  verifier's success shape (``verified`` True, outcome,
  approvals, byte length, ``launch_authorised`` False,
  ``human_acceptance_required`` True) or it is recorded as a
  coded ``verifier_result_invalid`` failure, never trusted.
  A verifier refusal is recorded with its coded ``code`` only
  when that code is one of the verification slice's known
  codes; anything else collapses to a generic coded failure,
  so exception text never reaches the audit record.
- Entries carry a monotonic sequence starting at 1 and are
  handed to a host-injected ``recorder`` callable that must
  return exactly ``True``.  If recording fails, the entry
  stays pending: ``run`` refuses while an entry is pending
  (no gaps, no reordering) and ``retry_record()`` re-offers
  the identical entry until the host records it exactly once.
- ``status`` and ``entries`` expose counts and the recorded
  coded entries only; archive content and digests are never
  accepted, stored or returned.  Even a verified approved
  archive reports ``launch_authorised: False`` and
  ``human_acceptance_required: True``: an intact audit trail
  is not the human launch decision.
"""

from __future__ import annotations

import threading

__all__ = [
    "AcceptanceArchiveCustodyVerificationAuditError",
    "AcceptanceArchiveCustodyVerificationAuditor",
    "build_acceptance_archive_custody_verification_auditor",
]

_PREFIX = "acceptance_archive_custody_verification_audit"
_VERIFIER_CODES = {
    "acceptance_archive_custody_verification_not_configured",
    "acceptance_archive_custody_verification_not_enabled",
    "acceptance_archive_custody_verification_receipt_invalid",
    "acceptance_archive_custody_verification_receipt_conflict",
    "acceptance_archive_custody_verification_load_failed",
    "acceptance_archive_custody_verification_integrity_failed",
}
_SUCCESS_KEYS = {
    "verified", "outcome", "approvals", "byte_length",
    "launch_authorised", "human_acceptance_required",
}
_OUTCOMES = {"approved", "rejected"}


class AcceptanceArchiveCustodyVerificationAuditError(Exception):
    """Coded refusal; the code never carries host data."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _valid_success(result) -> bool:
    return (
        isinstance(result, dict)
        and set(result) == _SUCCESS_KEYS
        and result["verified"] is True
        and result["outcome"] in _OUTCOMES
        and isinstance(result["approvals"], int)
        and not isinstance(result["approvals"], bool)
        and result["approvals"] >= 0
        and (
            result["outcome"] != "approved"
            or result["approvals"] >= 2
        )
        and isinstance(result["byte_length"], int)
        and not isinstance(result["byte_length"], bool)
        and result["byte_length"] > 0
        and result["launch_authorised"] is False
        and result["human_acceptance_required"] is True
    )


class AcceptanceArchiveCustodyVerificationAuditor:
    """Record every custody re-verification, gap-free."""

    def __init__(self, config_loader, verifier, recorder) -> None:
        if (
            not callable(config_loader)
            or not callable(getattr(verifier, "verify", None))
            or not callable(recorder)
        ):
            raise AcceptanceArchiveCustodyVerificationAuditError(
                _PREFIX + "_not_configured"
            )
        self._config_loader = config_loader
        self._verifier = verifier
        self._recorder = recorder
        self._lock = threading.Lock()
        self._next_sequence = 1
        self._pending = None
        self._entries = []
        self._verified = 0
        self._failed = 0
        self._rejected_actions = 0

    def _require_enabled(self) -> None:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceArchiveCustodyVerificationAuditError(
                _PREFIX + "_not_configured"
            ) from None
        section = (
            config.get(
                "smartstock_acceptance_archive_custody"
                "_verification_audit"
            )
            if isinstance(config, dict) else None
        )
        if not (
            isinstance(section, dict)
            and set(section) == {"enabled"}
            and section["enabled"] is True
        ):
            raise AcceptanceArchiveCustodyVerificationAuditError(
                _PREFIX + "_not_enabled"
            )

    def _record(self, entry) -> dict:
        """Offer one entry to the host recorder exactly once."""
        try:
            recorded = self._recorder(dict(entry))
        except Exception:
            recorded = None
        if recorded is not True:
            self._pending = entry
            self._rejected_actions += 1
            raise AcceptanceArchiveCustodyVerificationAuditError(
                _PREFIX + "_record_failed"
            )
        self._pending = None
        self._entries.append(entry)
        self._next_sequence += 1
        if entry["result"] == "verified":
            self._verified += 1
        else:
            self._failed += 1
        return {
            "recorded": True,
            "sequence": entry["sequence"],
            "result": entry["result"],
            "code": entry["code"],
            "launch_authorised": False,
            "human_acceptance_required": True,
        }

    def run(self, receipt) -> dict:
        """Verify once and audit the outcome, success or not."""
        with self._lock:
            self._require_enabled()
            if self._pending is not None:
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyVerificationAuditError(
                    _PREFIX + "_record_pending"
                )
            try:
                result = self._verifier.verify(receipt)
            except Exception as exc:
                code = getattr(exc, "code", None)
                if code not in _VERIFIER_CODES:
                    code = _PREFIX + "_verifier_failed"
                entry = {
                    "sequence": self._next_sequence,
                    "result": "failed",
                    "code": code,
                    "outcome": None,
                    "approvals": None,
                    "launch_authorised": False,
                    "human_acceptance_required": True,
                }
                return self._record(entry)
            if not _valid_success(result):
                entry = {
                    "sequence": self._next_sequence,
                    "result": "failed",
                    "code": _PREFIX + "_verifier_result_invalid",
                    "outcome": None,
                    "approvals": None,
                    "launch_authorised": False,
                    "human_acceptance_required": True,
                }
                return self._record(entry)
            entry = {
                "sequence": self._next_sequence,
                "result": "verified",
                "code": None,
                "outcome": result["outcome"],
                "approvals": result["approvals"],
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
            return self._record(entry)

    def retry_record(self) -> dict:
        """Re-offer the pending entry unchanged, if any."""
        with self._lock:
            self._require_enabled()
            if self._pending is None:
                self._rejected_actions += 1
                raise AcceptanceArchiveCustodyVerificationAuditError(
                    _PREFIX + "_nothing_pending"
                )
            return self._record(self._pending)

    def entries(self) -> list:
        """Recorded coded entries only; copies, never digests."""
        with self._lock:
            return [dict(entry) for entry in self._entries]

    def status(self) -> dict:
        """Counts/state only; content/digests never returned."""
        with self._lock:
            return {
                "state": (
                    "record_pending"
                    if self._pending is not None else "ready"
                ),
                "recorded": len(self._entries),
                "verified": self._verified,
                "failed": self._failed,
                "pending": 1 if self._pending is not None else 0,
                "next_sequence": self._next_sequence,
                "rejected_actions": self._rejected_actions,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }


def build_acceptance_archive_custody_verification_auditor(
        config_loader, verifier, recorder
) -> AcceptanceArchiveCustodyVerificationAuditor:
    """Build one auditor; construction calls nothing."""
    try:
        return AcceptanceArchiveCustodyVerificationAuditor(
            config_loader, verifier, recorder
        )
    except AcceptanceArchiveCustodyVerificationAuditError:
        raise
    except Exception:
        raise AcceptanceArchiveCustodyVerificationAuditError(
            _PREFIX + "_not_configured"
        ) from None
