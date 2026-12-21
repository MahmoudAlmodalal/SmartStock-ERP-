"""Operator runbook wiring for the SmartStock preview stack (#35).

Composes the already-merged deployment checks (preflight, readiness,
host ``--check`` and evidence) into one ordered, fail-closed operator
runbook.  Providers are host-injected callables only; nothing is taken
from a request payload, no step may be skipped or reordered, and the
run stops at the first failure so later steps never run on a broken
base.  Results carry step names and counts only -- provider payloads,
paths and exception text are never returned.  Completing the runbook
never authorises a launch: human acceptance is always still required.
"""

from __future__ import annotations

import re
from typing import Callable, Mapping

__all__ = ["CANONICAL_STEPS", "RunbookError", "OperatorRunbook"]

# The only steps a runbook may contain, in the only permitted order.
CANONICAL_STEPS = ("preflight", "readiness", "host_check", "evidence")

_CONFIG_KEY = "smartstock_runbook"
_REVISION_RE = re.compile(r"^[0-9a-f]{7,64}$")
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class RunbookError(Exception):
    """Coded, generic runbook refusal (no config/provider detail leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class OperatorRunbook:
    """Ordered, fail-closed composition of deployment-check providers."""

    def __init__(
        self,
        config: Mapping | None,
        providers: Mapping[str, Callable[[], Mapping]] | None,
    ) -> None:
        cfg = config.get(_CONFIG_KEY) if isinstance(config, Mapping) else None
        if not isinstance(cfg, Mapping) or cfg.get("enabled") is not True:
            raise RunbookError("runbook_not_configured")
        unknown = set(cfg) - {"enabled", "steps", "candidate_revision"}
        if unknown:
            raise RunbookError("runbook_config_invalid")
        steps = cfg.get("steps")
        if (
            not isinstance(steps, (list, tuple))
            or not steps
            or any(not isinstance(s, str) for s in steps)
            or len(set(steps)) != len(steps)
        ):
            raise RunbookError("runbook_config_invalid")
        # Steps must be a subsequence of the canonical order: no unknown
        # step, no reordering, and preflight (the base check) is mandatory.
        positions = []
        for step in steps:
            if step not in CANONICAL_STEPS:
                raise RunbookError("runbook_config_invalid")
            positions.append(CANONICAL_STEPS.index(step))
        if positions != sorted(positions) or steps[0] != "preflight":
            raise RunbookError("runbook_config_invalid")
        revision = cfg.get("candidate_revision")
        if revision is not None and (
            not isinstance(revision, str) or not _REVISION_RE.match(revision)
        ):
            raise RunbookError("runbook_config_invalid")
        if not isinstance(providers, Mapping):
            raise RunbookError("runbook_providers_invalid")
        for step in steps:
            if not callable(providers.get(step)):
                raise RunbookError("runbook_providers_invalid")
        self._steps = tuple(steps)
        self._revision = revision
        self._providers = {step: providers[step] for step in steps}
        self._runs = 0
        self._last_outcome: str | None = None

    def run(self) -> dict:
        """Run each configured step in order, stopping at first failure."""
        self._runs += 1
        results: list[dict] = []
        failed_at: str | None = None
        for step in self._steps:
            if failed_at is not None:
                results.append({"step": step, "state": "skipped"})
                continue
            state, code = self._run_step(step)
            entry = {"step": step, "state": state}
            if code is not None:
                entry["code"] = code
            results.append(entry)
            if state != "passed":
                failed_at = step
        passed = sum(1 for r in results if r["state"] == "passed")
        outcome = "passed" if failed_at is None else "failed"
        self._last_outcome = outcome
        return {
            "outcome": outcome,
            "failed_at": failed_at,
            "steps": results,
            "passed_count": passed,
            "step_count": len(results),
            "candidate_revision": self._revision,
            # A green runbook is evidence for a human decision, never a
            # launch authorisation by itself.
            "launch_authorised": False,
            "human_acceptance_required": True,
        }

    def _run_step(self, step: str) -> tuple[str, str | None]:
        try:
            result = self._providers[step]()
        except Exception:
            return "failed", "provider_error"
        if not isinstance(result, Mapping):
            return "failed", "provider_result_invalid"
        ok = result.get("ok")
        if ok is True:
            # If a provider binds its result to a revision, it must be
            # the configured candidate; other-candidate evidence fails.
            bound = result.get("candidate_revision")
            if bound is not None and bound != self._revision:
                return "failed", "candidate_mismatch"
            return "passed", None
        if ok is False:
            code = result.get("code")
            if isinstance(code, str) and _CODE_RE.match(code):
                return "failed", code
            return "failed", "check_failed"
        return "failed", "provider_result_invalid"

    def status(self) -> dict:
        """Counts/state only; no config values or provider detail."""
        return {
            "configured": True,
            "step_count": len(self._steps),
            "runs": self._runs,
            "last_outcome": self._last_outcome,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
