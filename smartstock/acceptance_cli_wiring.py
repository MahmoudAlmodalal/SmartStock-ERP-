"""Read-only operator CLI over the acceptance report (#35).

``acceptance_operator_wiring`` already produces a name-only
verdict with a stable exit code, but a deployed host still had
no command an operator could actually run: every wrapper would
re-parse arguments, re-render the report and risk echoing a
config value, an exception message or an over-claimed "ready".
This slice is that command, fail-closed and read-only:

- Arguments are a closed set: no arguments or ``--text`` for
  plain lines, ``--json`` for one JSON object, ``--help``/``-h``
  for usage.  Unknown, duplicated, conflicting or value-bearing
  arguments are a usage error (exit 64) and the report source
  is never touched; nothing is read from the environment,
  files or stdin, so no secret can arrive through the CLI.
- The report source is host-injected: an object with
  ``report()`` (e.g. ``AcceptanceOperatorReport``) or a callable
  returning a report dict.  With no source injected ``main()``
  fails closed (exit 5) instead of guessing a host wiring.
- Output is rebuilt through a whitelist before printing:
  verdict, recomputed exit code, name-only missing/malformed
  sections, counts/state status, safe next actions.  Extra
  report fields (paths, revisions, secrets) never print, in
  either format.  A malformed report or a raising source is a
  generic ``check_unavailable`` (exit 5) with no exception text.
- The CLI never calls ``enable``, ``uninstall`` or ``handle``;
  it only reports.  A zero exit still never authorises a
  launch; human acceptance remains required.
"""

from __future__ import annotations

import json
import sys

from smartstock.acceptance_config_wiring import REQUIRED_SECTIONS
from smartstock.acceptance_operator_wiring import (
    operator_exit_code,
    render_operator_report,
)

__all__ = [
    "AcceptanceCliError",
    "AcceptanceOperatorCli",
    "main",
]

_USAGE = (
    "usage: smartstock-acceptance [--text|--json]\n"
    "read-only acceptance report; never enables anything\n"
    "launch_authorised: false\n"
    "human_acceptance_required: true\n"
)
_EXIT_USAGE = 64
_EXIT_UNAVAILABLE = 5
_STATES = ("not_enabled", "enabled", "uninstalled")
_BOOTSTRAP_STATES = _STATES + (
    "not_installed", "installed", "bootstrapped", "not_bootstrapped",
)
_STATUS_COUNTS = (
    "checks", "ok_checks", "failed_checks", "enables",
    "enable_replays", "failed_enables", "uninstalls",
    "failed_uninstalls",
)


class AcceptanceCliError(Exception):
    """Coded, generic CLI refusal (no values echoed)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _sections(value) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    present = {item for item in value if isinstance(item, str)}
    return [name for name in REQUIRED_SECTIONS if name in present]


def _count(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _safe_actions(value) -> list:
    actions = []
    if isinstance(value, list):
        for action in value:
            if isinstance(action, str) and action and all(
                char.isalnum() or char in "_:-" for char in action
            ):
                actions.append(action)
    return actions


def _generated_at(value):
    if (
        isinstance(value, str)
        and 0 < len(value) <= 64
        and "\n" not in value
        and "\r" not in value
    ):
        return value
    return None


def _clean_report(report) -> dict:
    """Whitelist rebuild; raises on an unusable report."""
    if not isinstance(report, dict):
        raise AcceptanceCliError("acceptance_cli_report_invalid")
    # operator_exit_code fails closed (5) on a bad verdict or a
    # launch claim; render validation below is the second gate.
    exit_code = operator_exit_code(report)
    check = report.get("check")
    if not isinstance(check, dict):
        raise AcceptanceCliError("acceptance_cli_report_invalid")
    status = report.get("status")
    if not isinstance(status, dict):
        status = {}
    state = status.get("state")
    bootstrap_state = status.get("bootstrap_state")
    cleaned_status = {
        "state": state if state in _STATES else "not_enabled",
        "bootstrap_state": (
            bootstrap_state if bootstrap_state in _BOOTSTRAP_STATES
            else None
        ),
    }
    for key in _STATUS_COUNTS:
        cleaned_status[key] = _count(status.get(key))
    return {
        "verdict": report.get("verdict"),
        "exit_code": exit_code,
        "generated_at": _generated_at(report.get("generated_at")),
        "check": {
            "available": check.get("available") is True,
            "ok": check.get("ok") is True,
            "missing": _sections(check.get("missing")),
            "malformed": _sections(check.get("malformed")),
        },
        "status": cleaned_status,
        "rehearsal_ready": report.get("rehearsal_ready") is True,
        "next_actions": _safe_actions(report.get("next_actions")),
        "reports": _count(report.get("reports")),
        "launch_authorised": False,
        "human_acceptance_required": True,
    }


def _parse(argv) -> str:
    """Return text|json|help, or raise a coded usage refusal."""
    if argv is None:
        argv = []
    if not isinstance(argv, (list, tuple)):
        raise AcceptanceCliError("acceptance_cli_usage")
    args = list(argv)
    if not args:
        return "text"
    if len(args) != 1 or not isinstance(args[0], str):
        raise AcceptanceCliError("acceptance_cli_usage")
    if args[0] in ("--help", "-h"):
        return "help"
    if args[0] == "--text":
        return "text"
    if args[0] == "--json":
        return "json"
    raise AcceptanceCliError("acceptance_cli_usage")


class AcceptanceOperatorCli:
    """One read-only report command over an injected source."""

    def __init__(self, report_source, stdout=None, stderr=None) -> None:
        report = getattr(report_source, "report", None)
        if callable(report):
            self._source = report
        elif callable(report_source):
            self._source = report_source
        else:
            raise AcceptanceCliError("acceptance_cli_not_configured")
        for writer in (stdout, stderr):
            if writer is not None and not callable(
                getattr(writer, "write", None)
            ):
                raise AcceptanceCliError(
                    "acceptance_cli_not_configured"
                )
        self._stdout = stdout if stdout is not None else sys.stdout
        self._stderr = stderr if stderr is not None else sys.stderr
        self._runs = 0

    def _write(self, writer, text) -> bool:
        try:
            writer.write(text)
        except Exception:
            return False
        return True

    def run(self, argv=None) -> int:
        """Parse, report once, print whitelisted output only."""
        try:
            mode = _parse(argv)
        except AcceptanceCliError:
            self._write(self._stderr, _USAGE)
            return _EXIT_USAGE
        if mode == "help":
            return 0 if self._write(self._stdout, _USAGE) else (
                _EXIT_UNAVAILABLE
            )
        self._runs += 1
        try:
            cleaned = _clean_report(self._source())
            if cleaned["exit_code"] == _EXIT_UNAVAILABLE and (
                cleaned["verdict"] != "check_unavailable"
            ):
                raise AcceptanceCliError(
                    "acceptance_cli_report_invalid"
                )
            if mode == "json":
                text = json.dumps(
                    cleaned, sort_keys=True, separators=(",", ":")
                ) + "\n"
            else:
                text = render_operator_report(cleaned)
        except Exception:
            # Generic only: no exception text, no report fields.
            self._write(
                self._stderr,
                "verdict: check_unavailable\n"
                "launch_authorised: false\n"
                "human_acceptance_required: true\n",
            )
            return _EXIT_UNAVAILABLE
        if not self._write(self._stdout, text):
            return _EXIT_UNAVAILABLE
        return cleaned["exit_code"]

    def status(self) -> dict:
        """Counts only; the source and output are never copied."""
        return {
            "runs": self._runs,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }


def main(argv=None, report_source=None, stdout=None, stderr=None) -> int:
    """Host entrypoint; without an injected source, fail closed."""
    if report_source is None:
        writer = stderr if stderr is not None else sys.stderr
        try:
            writer.write(
                "verdict: check_unavailable\n"
                "launch_authorised: false\n"
                "human_acceptance_required: true\n"
            )
        except Exception:
            pass
        return _EXIT_UNAVAILABLE
    try:
        cli = AcceptanceOperatorCli(
            report_source, stdout=stdout, stderr=stderr
        )
    except AcceptanceCliError:
        return _EXIT_UNAVAILABLE
    return cli.run(argv)


if __name__ == "__main__":  # pragma: no cover - host injects source
    raise SystemExit(main())
