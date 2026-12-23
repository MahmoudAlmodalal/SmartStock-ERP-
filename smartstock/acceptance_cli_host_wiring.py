"""Deployed-host binding for the acceptance operator CLI (#35).

``acceptance_cli_wiring`` gives an operator a read-only report
command, but only over a host-injected report source, and its
``main()`` fails closed when none is injected -- so a deployed
host still had to hand-assemble enablement -> operator report
-> CLI itself, and could just as easily wire the CLI to a
different enablement object than the one it enables, reporting
on a state that is not the live one.  This slice is that
binding, fail-closed and read-only:

- ``AcceptanceCliHost`` takes the host's one enablement object
  and builds the operator report and CLI over exactly that
  object.  Construction validates shapes only: it calls neither
  ``check`` nor any mutating method, so building the command
  can never enable, install or register anything.
- ``build_acceptance_cli_host`` is the one-call form for a host
  that has not built enablement yet: it constructs
  ``AcceptanceEnablement`` from the same primitives and loader
  the host would pass it, then binds the CLI to that instance.
  The enablement is exposed read-only via ``enablement`` so the
  host enables the very object the CLI reports on.  A failed
  construction is one coded, generic refusal; nothing is
  registered and no router is touched.
- ``run(argv)`` delegates to the CLI under a lock, so two
  operator invocations cannot interleave output or double-read
  a changing state.  Argument parsing, whitelist output and
  exit codes stay the CLI's; this layer adds no new output.
- ``run_cli(argv, enablement=...)`` is the command entrypoint:
  with no enablement injected, or an unusable one, it fails
  closed (exit 5) with the generic verdict only -- it never
  guesses a host wiring, reads the environment, or echoes the
  arguments it was given.
- ``status`` is counts/state only (runs, last exit code).  The
  host never calls ``enable``, ``uninstall`` or ``handle``;
  a zero exit still never authorises a launch and human
  acceptance remains required.
"""

from __future__ import annotations

import sys
import threading

from smartstock.acceptance_cli_wiring import AcceptanceOperatorCli
from smartstock.acceptance_enablement_wiring import (
    AcceptanceEnablement,
)
from smartstock.acceptance_operator_wiring import (
    AcceptanceOperatorReport,
)

__all__ = [
    "AcceptanceCliHostError",
    "AcceptanceCliHost",
    "build_acceptance_cli_host",
    "run_cli",
]

_EXIT_UNAVAILABLE = 5
_UNAVAILABLE = (
    "verdict: check_unavailable\n"
    "launch_authorised: false\n"
    "human_acceptance_required: true\n"
)


class AcceptanceCliHostError(Exception):
    """Coded, generic host-binding refusal (no values echoed)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AcceptanceCliHost:
    """Operator CLI bound to the host's one enablement object."""

    def __init__(self, enablement, clock=None, stdout=None,
                 stderr=None) -> None:
        try:
            report = AcceptanceOperatorReport(enablement, clock=clock)
            cli = AcceptanceOperatorCli(
                report, stdout=stdout, stderr=stderr
            )
        except Exception:
            raise AcceptanceCliHostError(
                "acceptance_cli_host_not_configured"
            ) from None
        self._enablement = enablement
        self._cli = cli
        self._lock = threading.Lock()
        self._runs = 0
        self._last_exit_code = None

    @property
    def enablement(self):
        """The exact object this CLI reports on (host enables it)."""
        return self._enablement

    def run(self, argv=None) -> int:
        """Run the read-only report command once, serialised."""
        with self._lock:
            code = self._cli.run(argv)
            self._runs += 1
            self._last_exit_code = code
            return code

    def status(self) -> dict:
        """Counts/state only; enablement and output never copied."""
        with self._lock:
            return {
                "runs": self._runs,
                "last_exit_code": self._last_exit_code,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }


def build_acceptance_cli_host(entrypoint, probe, register_hook,
                              app_provider, config_loader,
                              clock=None, stdout=None,
                              stderr=None) -> AcceptanceCliHost:
    """Build enablement + bound CLI in one host call.

    Construction touches neither registrar nor router; enabling
    stays the host's explicit ``host.enablement.enable(router)``.
    """
    try:
        enablement = AcceptanceEnablement(
            entrypoint, probe, register_hook, app_provider,
            config_loader,
        )
    except Exception:
        raise AcceptanceCliHostError(
            "acceptance_cli_host_not_configured"
        ) from None
    return AcceptanceCliHost(
        enablement, clock=clock, stdout=stdout, stderr=stderr
    )


def run_cli(argv=None, enablement=None, clock=None, stdout=None,
            stderr=None) -> int:
    """Command entrypoint; no injected enablement, fail closed."""
    if enablement is None:
        writer = stderr if stderr is not None else sys.stderr
        try:
            writer.write(_UNAVAILABLE)
        except Exception:
            pass
        return _EXIT_UNAVAILABLE
    try:
        host = AcceptanceCliHost(
            enablement, clock=clock, stdout=stdout, stderr=stderr
        )
    except AcceptanceCliHostError:
        writer = stderr if stderr is not None else sys.stderr
        try:
            writer.write(_UNAVAILABLE)
        except Exception:
            pass
        return _EXIT_UNAVAILABLE
    return host.run(argv)


if __name__ == "__main__":  # pragma: no cover - host injects enablement
    raise SystemExit(run_cli())
