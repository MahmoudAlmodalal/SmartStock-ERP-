"""Operator report over acceptance enablement (#35).

``AcceptanceEnablement`` can dry-run its config check, report
counts/state and gate a rehearsal, but an operator on a deployed
host still had to assemble those three answers by hand -- and a
hand-assembled summary is exactly where a config value, a secret
or an over-claimed "ready" leaks in.  This slice is that report,
fail-closed and read-only:

- ``report()`` combines ``check()``, ``status()`` and (only while
  enabled) ``require_ready_for_rehearsal()`` into one JSON-safe
  dict.  It never calls ``enable``, ``uninstall`` or ``handle``.
- Section names are whitelisted against ``REQUIRED_SECTIONS``;
  anything else from a check or an exception is dropped, and
  config values are never copied.  Status is reduced to a fixed
  key whitelist with type checks, so extra host fields (paths,
  revisions, secrets) cannot ride along.
- The verdict is conservative: ``ready_for_human_acceptance``
  requires a clean check, the enabled state and a passing
  rehearsal gate together.  Every other combination names its
  blocker (``config_incomplete``, ``not_enabled``,
  ``rehearsal_not_ready``, ``uninstalled``,
  ``check_unavailable``) with deterministic next actions.
- ``exit_code()`` maps a report to a stable CLI exit code for a
  dry-run wrapper, and ``render_text()`` renders the same
  name-only facts as plain lines.  A report still never
  authorises a launch; human acceptance remains required.
"""

from __future__ import annotations

import threading

from smartstock.acceptance_config_wiring import REQUIRED_SECTIONS

__all__ = [
    "AcceptanceOperatorError",
    "AcceptanceOperatorReport",
    "operator_exit_code",
    "render_operator_report",
]

_STATES = ("not_enabled", "enabled", "uninstalled")
_VERDICTS = (
    "ready_for_human_acceptance",
    "config_incomplete",
    "not_enabled",
    "rehearsal_not_ready",
    "uninstalled",
    "check_unavailable",
)
_EXIT_CODES = {
    "ready_for_human_acceptance": 0,
    "config_incomplete": 2,
    "not_enabled": 3,
    "uninstalled": 3,
    "rehearsal_not_ready": 4,
    "check_unavailable": 5,
}
_STATUS_COUNTS = (
    "checks", "ok_checks", "failed_checks", "enables",
    "enable_replays", "failed_enables", "uninstalls",
    "failed_uninstalls",
)


class AcceptanceOperatorError(Exception):
    """Coded, generic operator-report refusal (no values)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _sections(value) -> tuple:
    """Whitelist section names, in required-section order."""
    if not isinstance(value, (list, tuple)):
        return ()
    present = {item for item in value if isinstance(item, str)}
    return tuple(name for name in REQUIRED_SECTIONS if name in present)


def _count(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _clean_status(raw) -> dict:
    if not isinstance(raw, dict):
        raw = {}
    state = raw.get("state")
    cleaned = {"state": state if state in _STATES else "not_enabled"}
    bootstrap_state = raw.get("bootstrap_state")
    cleaned["bootstrap_state"] = (
        bootstrap_state
        if isinstance(bootstrap_state, str)
        and bootstrap_state
        in _STATES
        + ("not_installed", "installed", "bootstrapped", "not_bootstrapped")
        else None
    )
    for key in _STATUS_COUNTS:
        cleaned[key] = _count(raw.get(key))
    return cleaned


class AcceptanceOperatorReport:
    """Read-only operator view over one enablement object."""

    def __init__(self, enablement, clock=None) -> None:
        for name in ("check", "status", "require_ready_for_rehearsal"):
            if not callable(getattr(enablement, name, None)):
                raise AcceptanceOperatorError(
                    "acceptance_operator_not_configured"
                )
        if clock is not None and not callable(clock):
            raise AcceptanceOperatorError(
                "acceptance_operator_not_configured"
            )
        self._enablement = enablement
        self._clock = clock
        self._lock = threading.Lock()
        self._reports = 0

    def _generated_at(self):
        if self._clock is None:
            return None
        try:
            value = self._clock()
        except Exception:
            return None
        if (
            isinstance(value, str)
            and 0 < len(value) <= 64
            and "\n" not in value
            and "\r" not in value
        ):
            return value
        return None

    def report(self) -> dict:
        """Assemble the name-only report; nothing is enabled."""
        check_ok = False
        check_available = True
        missing: tuple = ()
        malformed: tuple = ()
        try:
            raw_check = self._enablement.check()
        except Exception as exc:
            check_available = False
            missing = _sections(getattr(exc, "missing", ()))
            malformed = _sections(getattr(exc, "malformed", ()))
        else:
            if isinstance(raw_check, dict):
                missing = _sections(raw_check.get("missing"))
                malformed = _sections(raw_check.get("malformed"))
                check_ok = (
                    raw_check.get("ok") is True
                    and not missing
                    and not malformed
                )
            else:
                check_available = False

        try:
            status = _clean_status(self._enablement.status())
        except Exception:
            status = _clean_status(None)
        state = status["state"]

        rehearsal_ready = False
        if state == "enabled" and check_available and check_ok:
            try:
                gate = self._enablement.require_ready_for_rehearsal()
            except Exception:
                rehearsal_ready = False
            else:
                rehearsal_ready = (
                    gate is True
                    or (isinstance(gate, dict) and gate.get("ok") is True)
                    or (
                        isinstance(gate, dict)
                        and gate.get("ready") is True
                    )
                )

        if not check_available:
            verdict = "check_unavailable"
        elif missing or malformed or not check_ok:
            verdict = "config_incomplete"
        elif state == "uninstalled":
            verdict = "uninstalled"
        elif state != "enabled":
            verdict = "not_enabled"
        elif not rehearsal_ready:
            verdict = "rehearsal_not_ready"
        else:
            verdict = "ready_for_human_acceptance"

        actions = [f"add_section:{name}" for name in missing]
        actions += [f"fix_section:{name}" for name in malformed]
        if verdict == "check_unavailable":
            actions.append("restore_config_loader")
        elif verdict == "not_enabled":
            actions.append("call_enable_from_deployed_host")
        elif verdict == "uninstalled":
            actions.append("restart_host_to_reenable")
        elif verdict == "rehearsal_not_ready":
            actions.append("run_rehearsal")
        elif verdict == "ready_for_human_acceptance":
            actions.append("human_acceptance_required")

        with self._lock:
            self._reports += 1
            reports = self._reports
        return {
            "verdict": verdict,
            "exit_code": _EXIT_CODES[verdict],
            "generated_at": self._generated_at(),
            "check": {
                "available": check_available,
                "ok": check_ok,
                "missing": list(missing),
                "malformed": list(malformed),
            },
            "status": status,
            "rehearsal_ready": rehearsal_ready,
            "next_actions": actions,
            "reports": reports,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }


def operator_exit_code(report) -> int:
    """Stable dry-run exit code; malformed reports fail closed."""
    if not isinstance(report, dict):
        return _EXIT_CODES["check_unavailable"]
    verdict = report.get("verdict")
    if verdict not in _VERDICTS:
        return _EXIT_CODES["check_unavailable"]
    if report.get("launch_authorised") is not False:
        return _EXIT_CODES["check_unavailable"]
    return _EXIT_CODES[verdict]


def render_operator_report(report) -> str:
    """Plain name-only lines for an operator terminal/log."""
    if not isinstance(report, dict) or report.get("verdict") not in _VERDICTS:
        raise AcceptanceOperatorError("acceptance_operator_report_invalid")
    check = report.get("check")
    if not isinstance(check, dict):
        raise AcceptanceOperatorError("acceptance_operator_report_invalid")
    status = _clean_status(report.get("status"))
    missing = _sections(check.get("missing"))
    malformed = _sections(check.get("malformed"))
    actions = report.get("next_actions")
    safe_actions = []
    if isinstance(actions, list):
        for action in actions:
            if isinstance(action, str) and all(
                char.isalnum() or char in "_:-" for char in action
            ):
                safe_actions.append(action)
    lines = [
        f"verdict: {report['verdict']}",
        f"exit_code: {operator_exit_code(report)}",
        f"state: {status['state']}",
        f"config_ok: {str(check.get('ok') is True).lower()}",
        "missing: " + (", ".join(missing) or "none"),
        "malformed: " + (", ".join(malformed) or "none"),
        "rehearsal_ready: "
        + str(report.get("rehearsal_ready") is True).lower(),
        "next_actions: " + (", ".join(safe_actions) or "none"),
        "launch_authorised: false",
        "human_acceptance_required: true",
    ]
    return "\n".join(lines) + "\n"
