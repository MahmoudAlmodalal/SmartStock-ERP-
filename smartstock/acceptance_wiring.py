"""Human acceptance record wiring for the SmartStock preview stack (#35).

Records -- never fabricates -- a human acceptance decision for one exact
candidate revision.  Acceptors come only from host config
(``smartstock_acceptance``), the operator who ran the checks may not also
accept them, every configured checklist section must be reported passed,
and a decision is exactly-once per revision: a second, different decision
for the same revision is a conflict, not an overwrite.  Results carry
names, codes and counts only -- free text, paths and secrets are refused.
Recording acceptance never authorises a launch; launching remains a
separate human act outside this module.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Mapping

__all__ = ["CHECKLIST_SECTIONS", "DECISIONS", "AcceptanceError", "AcceptanceLedger"]

# The only checklist sections an acceptance may cover.
CHECKLIST_SECTIONS = (
    "preflight",
    "readiness",
    "runbook",
    "evidence",
    "rehearsal",
)
DECISIONS = ("accepted", "rejected")

_CONFIG_KEY = "smartstock_acceptance"
_REVISION_RE = re.compile(r"^[0-9a-f]{7,64}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class AcceptanceError(Exception):
    """Coded, generic acceptance refusal (no config/actor detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AcceptanceLedger:
    """Exactly-once, revision-bound record of human acceptance decisions."""

    def __init__(self, config: Mapping | None) -> None:
        cfg = config.get(_CONFIG_KEY) if isinstance(config, Mapping) else None
        if not isinstance(cfg, Mapping) or cfg.get("enabled") is not True:
            raise AcceptanceError("acceptance_not_configured")
        if set(cfg) - {"enabled", "candidate_revision", "acceptors", "sections"}:
            raise AcceptanceError("acceptance_config_invalid")
        revision = cfg.get("candidate_revision")
        if not isinstance(revision, str) or not _REVISION_RE.match(revision):
            raise AcceptanceError("acceptance_config_invalid")
        acceptors = cfg.get("acceptors")
        if (
            not isinstance(acceptors, (list, tuple))
            or not acceptors
            or any(not isinstance(a, str) or not _NAME_RE.match(a) for a in acceptors)
            or len(set(acceptors)) != len(acceptors)
        ):
            raise AcceptanceError("acceptance_config_invalid")
        sections = cfg.get("sections", CHECKLIST_SECTIONS)
        if (
            not isinstance(sections, (list, tuple))
            or not sections
            or any(s not in CHECKLIST_SECTIONS for s in sections)
            or len(set(sections)) != len(sections)
        ):
            raise AcceptanceError("acceptance_config_invalid")
        self._revision = revision
        self._acceptors = frozenset(acceptors)
        self._sections = tuple(sections)
        self._record: dict | None = None

    def record(self, submission: Mapping | None) -> dict:
        """Record one decision; identical replay returns the same record."""
        if not isinstance(submission, Mapping) or set(submission) - {
            "candidate_revision",
            "acceptor",
            "operator",
            "decision",
            "reason_code",
            "sections_passed",
        }:
            raise AcceptanceError("acceptance_submission_invalid")
        revision = submission.get("candidate_revision")
        acceptor = submission.get("acceptor")
        operator = submission.get("operator")
        decision = submission.get("decision")
        reason = submission.get("reason_code")
        passed = submission.get("sections_passed")
        if revision != self._revision:
            raise AcceptanceError("acceptance_revision_mismatch")
        if not isinstance(acceptor, str) or acceptor not in self._acceptors:
            raise AcceptanceError("acceptance_acceptor_not_allowed")
        if not isinstance(operator, str) or not _NAME_RE.match(operator):
            raise AcceptanceError("acceptance_submission_invalid")
        if operator == acceptor:
            # Separation of duties: whoever ran the checks cannot accept them.
            raise AcceptanceError("acceptance_self_acceptance_refused")
        if decision not in DECISIONS:
            raise AcceptanceError("acceptance_submission_invalid")
        if not isinstance(reason, str) or not _CODE_RE.match(reason):
            raise AcceptanceError("acceptance_submission_invalid")
        if (
            not isinstance(passed, (list, tuple))
            or any(s not in CHECKLIST_SECTIONS for s in passed)
            or len(set(passed)) != len(passed)
        ):
            raise AcceptanceError("acceptance_submission_invalid")
        if decision == "accepted" and set(passed) != set(self._sections):
            raise AcceptanceError("acceptance_checklist_incomplete")
        canonical = {
            "candidate_revision": revision,
            "acceptor": acceptor,
            "operator": operator,
            "decision": decision,
            "reason_code": reason,
            "sections_passed": sorted(passed),
        }
        fingerprint = hashlib.sha256(
            json.dumps(canonical, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if self._record is not None:
            if self._record["fingerprint"] == fingerprint:
                return dict(self._record, replayed=True)
            raise AcceptanceError("acceptance_already_recorded")
        self._record = {
            "candidate_revision": revision,
            "decision": decision,
            "reason_code": reason,
            "sections_passed": len(passed),
            "sections_required": len(self._sections),
            "fingerprint": fingerprint,
            "replayed": False,
            # Acceptance is a record, not a launch authorisation.
            "launch_authorised": False,
            "human_acceptance_recorded": True,
        }
        return dict(self._record)

    def status(self) -> dict:
        """Counts/state only; acceptor and operator names never returned."""
        return {
            "candidate_revision": self._revision,
            "sections_required": len(self._sections),
            "recorded": self._record is not None,
            "decision": self._record["decision"] if self._record else None,
            "launch_authorised": False,
            "human_acceptance_required": self._record is None,
        }
