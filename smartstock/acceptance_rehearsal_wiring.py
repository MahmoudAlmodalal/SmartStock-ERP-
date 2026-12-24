"""One acceptance rehearsal run with recorded evidence (#35).

``AcceptanceRuntime`` can start/stop the host and gate on
``require_ready_for_rehearsal``, but nothing sequenced an actual
rehearsal -- readiness, start, health, stop -- and recorded the
outcome as evidence, so a human still had to improvise the order
and transcribe the result.  This slice is that one rehearsal,
fail-closed:

- Construction validates shapes only; nothing starts or records.
  The config section ``smartstock_acceptance_rehearsal`` must be
  exactly ``{"enabled": True}`` (optionally
  ``max_duration_seconds`` in 1..3600, default 600) read fresh
  from the host ``config_loader`` at run time; anything else
  refuses before the runtime is touched.
- ``run(router)`` is exactly-once and terminal: readiness gate,
  runtime start, one health ``handle()`` probe that must report
  a ready/ok state, then stop -- always, even when a phase
  fails.  A failed stop fails the rehearsal even if every
  earlier phase passed.  Exceeding the duration budget fails
  the rehearsal (measured with the injected monotonic clock;
  the run is never killed mid-stop to enforce it).
- Exactly one evidence record is handed to the host
  ``record_evidence`` callable per run: outcome, failing phase
  (names only), duration, and ``launch_authorised: False`` /
  ``human_acceptance_required: True`` -- a passed rehearsal is
  evidence for a human, never a launch authorisation.  If
  recording itself fails, the run raises a coded refusal: an
  unrecorded rehearsal must not be reported as passed.
- ``status`` is counts/state only.  The real deployed-host call
  and human acceptance remain human work.
"""

from __future__ import annotations

import threading
import time

__all__ = [
    "AcceptanceRehearsalError",
    "AcceptanceRehearsal",
    "build_acceptance_rehearsal",
]

_HEALTHY_STATES = {"ready", "ok", "healthy"}
_PHASES = {"readiness", "start", "health", "stop", "duration"}


class AcceptanceRehearsalError(Exception):
    """Coded, generic rehearsal refusal (names only, no values)."""

    def __init__(self, code: str, phase=None) -> None:
        super().__init__(code)
        self.code = code
        self.phase = phase if phase in _PHASES else None


def _coded(exc: Exception, fallback: str, phase: str) -> Exception:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return AcceptanceRehearsalError(code, phase=phase)
    return AcceptanceRehearsalError(fallback, phase=phase)


class AcceptanceRehearsal:
    """Readiness -> start -> health -> stop, evidence recorded."""

    def __init__(self, runtime, record_evidence, config_loader,
                 clock=None) -> None:
        usable = (
            all(
                callable(getattr(runtime, name, None))
                for name in (
                    "start", "stop", "handle",
                    "require_ready_for_rehearsal", "status",
                )
            )
            and callable(record_evidence)
            and callable(config_loader)
            and (clock is None or callable(clock))
        )
        if not usable:
            raise AcceptanceRehearsalError(
                "acceptance_rehearsal_not_configured"
            )
        self._runtime = runtime
        self._record = record_evidence
        self._config_loader = config_loader
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._state = "not_run"  # not_run|running|passed|failed
        self._runs = 0
        self._rejected_runs = 0
        self._evidence_recorded = 0
        self._evidence_failures = 0

    def _budget_seconds(self) -> float:
        try:
            config = self._config_loader()
        except Exception:
            raise AcceptanceRehearsalError(
                "acceptance_rehearsal_not_configured"
            ) from None
        section = (
            config.get("smartstock_acceptance_rehearsal")
            if isinstance(config, dict) else None
        )
        if not isinstance(section, dict):
            raise AcceptanceRehearsalError(
                "acceptance_rehearsal_not_enabled"
            )
        if set(section) - {"enabled", "max_duration_seconds"}:
            raise AcceptanceRehearsalError(
                "acceptance_rehearsal_not_enabled"
            )
        if section.get("enabled") is not True:
            raise AcceptanceRehearsalError(
                "acceptance_rehearsal_not_enabled"
            )
        budget = section.get("max_duration_seconds", 600)
        if (
            isinstance(budget, bool)
            or not isinstance(budget, (int, float))
            or not 1 <= budget <= 3600
        ):
            raise AcceptanceRehearsalError(
                "acceptance_rehearsal_not_enabled"
            )
        return float(budget)

    def run(self, router) -> dict:
        """Run the rehearsal once; record exactly one evidence."""
        with self._lock:
            if self._state != "not_run":
                self._rejected_runs += 1
                raise AcceptanceRehearsalError(
                    "acceptance_rehearsal_already_run"
                )
            budget = self._budget_seconds()
            if router is None:
                self._rejected_runs += 1
                raise AcceptanceRehearsalError(
                    "acceptance_rehearsal_router_required",
                    phase="start",
                )
            self._state = "running"
            self._runs += 1
            started = self._clock()
            failure = None
            started_runtime = False
            try:
                self._runtime.require_ready_for_rehearsal()
            except Exception as exc:
                failure = _coded(
                    exc, "acceptance_rehearsal_not_ready",
                    "readiness",
                )
            if failure is None:
                try:
                    self._runtime.start(router)
                    started_runtime = True
                except Exception as exc:
                    failure = _coded(
                        exc, "acceptance_rehearsal_start_failed",
                        "start",
                    )
            if failure is None:
                try:
                    health = self._runtime.handle()
                    state = (
                        health.get("state")
                        if isinstance(health, dict) else None
                    )
                    if state not in _HEALTHY_STATES:
                        failure = AcceptanceRehearsalError(
                            "acceptance_rehearsal_unhealthy",
                            phase="health",
                        )
                except Exception as exc:
                    failure = _coded(
                        exc, "acceptance_rehearsal_unhealthy",
                        "health",
                    )
            if started_runtime:
                try:
                    self._runtime.stop()
                except Exception as exc:
                    # A failed stop fails the rehearsal even if
                    # every earlier phase passed.
                    failure = _coded(
                        exc, "acceptance_rehearsal_stop_failed",
                        "stop",
                    )
            duration = max(0.0, self._clock() - started)
            if failure is None and duration > budget:
                failure = AcceptanceRehearsalError(
                    "acceptance_rehearsal_over_budget",
                    phase="duration",
                )
            self._state = "failed" if failure else "passed"
            evidence = {
                "kind": "acceptance_rehearsal",
                "outcome": self._state,
                "failed_phase": (
                    failure.phase if failure else None
                ),
                "failure_code": (
                    failure.code if failure else None
                ),
                "duration_ms": int(duration * 1000),
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
            try:
                self._record(dict(evidence))
                self._evidence_recorded += 1
            except Exception:
                self._evidence_failures += 1
                raise AcceptanceRehearsalError(
                    "acceptance_rehearsal_evidence_failed",
                    phase=failure.phase if failure else None,
                ) from None
            if failure is not None:
                raise failure
            return evidence

    def status(self) -> dict:
        """Counts/state only; config content never returned."""
        with self._lock:
            return {
                "state": self._state,
                "runs": self._runs,
                "rejected_runs": self._rejected_runs,
                "evidence_recorded": self._evidence_recorded,
                "evidence_failures": self._evidence_failures,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }


def build_acceptance_rehearsal(runtime, record_evidence,
                               config_loader, clock=None
                               ) -> AcceptanceRehearsal:
    """Build one rehearsal around the merged runtime, in one call.

    Construction starts and records nothing; the fail-closed
    config section is read fresh when ``run`` is called.
    """
    try:
        return AcceptanceRehearsal(
            runtime, record_evidence, config_loader, clock=clock
        )
    except AcceptanceRehearsalError:
        raise
    except Exception:
        raise AcceptanceRehearsalError(
            "acceptance_rehearsal_not_configured"
        ) from None
