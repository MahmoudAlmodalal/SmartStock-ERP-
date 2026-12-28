"""Checklist contract for inspecting one finished PC; no ERPNext posting."""

from dataclasses import dataclass
from re import fullmatch

REQUIRED_PC_CHECKS = (
    "power_on_self_test",
    "hardware_detection",
    "memory",
    "storage",
    "temperatures",
    "stability",
    "visual",
)


class ChecklistError(ValueError):
    """An inspection is missing a required check or its evidence."""


@dataclass(frozen=True)
class CheckResult:
    check: str
    result: str
    evidence_reference: str


@dataclass(frozen=True)
class InspectionChecklist:
    checks: tuple[CheckResult, ...]

    def validate_retest(self, previous: "InspectionChecklist") -> None:
        """After a failed inspection the complete passing test must use new evidence."""
        if previous.passes or not self.passes:
            return
        stale = {row.evidence_reference.casefold() for row in previous.checks}
        if any(row.evidence_reference.casefold() in stale for row in self.checks):
            raise ChecklistError("Use fresh evidence for every check after a failed inspection.")

    @property
    def passes(self) -> bool:
        return tuple(row.check for row in self.checks) == REQUIRED_PC_CHECKS and all(
            row.result == "pass" for row in self.checks
        )


def parse_pc_checklist(raw: object) -> InspectionChecklist:
    """Record failure as a valid result, but never infer that an omitted check passed."""
    if not isinstance(raw, list) or len(raw) != len(REQUIRED_PC_CHECKS):
        raise ChecklistError("Supply one result for each of the seven required checks.")
    by_check = {}
    for row in raw:
        if not isinstance(row, dict) or set(row) != {"check", "result", "evidence_reference"}:
            raise ChecklistError("Each row needs a check, explicit result and evidence reference.")
        check, result, evidence = row["check"], row["result"], row["evidence_reference"]
        if not isinstance(check, str) or check not in REQUIRED_PC_CHECKS or check in by_check:
            raise ChecklistError("Each required check must appear once.")
        if result not in ("pass", "fail"):
            raise ChecklistError("The result must be pass or fail.")
        if not isinstance(evidence, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", evidence):
            raise ChecklistError("Use an evidence reference, not a pasted log or customer details.")
        by_check[check] = CheckResult(check, result, evidence)
    return InspectionChecklist(tuple(by_check[key] for key in REQUIRED_PC_CHECKS))
