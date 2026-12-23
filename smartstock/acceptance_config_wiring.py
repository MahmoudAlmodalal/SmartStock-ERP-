"""Operator config template/check for acceptance bootstrap (#35).

``AcceptanceBootstrap`` refuses unless six config sections are each
exactly ``{"enabled": True}``, but until now an operator enabling a
deployed host had to discover those section names from source and
got only a generic ``acceptance_bootstrap_not_enabled`` refusal
when one was missing or malformed.  This slice is the operator
side of that contract, fail-closed and value-free:

- ``acceptance_config_template()`` returns a fresh deep copy of
  exactly the sections the bootstrap preflight requires, each
  ``{"enabled": True}`` -- nothing else, no other defaults.
- ``validate_acceptance_config(config)`` reports, by section name
  only, which required sections are ``missing`` and which are
  ``malformed`` (present but not exactly ``{"enabled": True}``).
  Config values are never copied into the result, so a section
  carrying a secret or a candidate revision cannot leak through a
  diagnostic.  A non-mapping config is refused generically.
- ``merge_acceptance_template(existing)`` fills in only the
  missing required sections and preserves every other section
  untouched (deep-copied; the input is never mutated).  If a
  required section already exists but is malformed/conflicting
  (disabled, extra keys, non-boolean), it refuses instead of
  silently overwriting an operator's explicit setting.
- ``AcceptanceConfigCheck`` binds a host ``config_loader``
  (``load()``-shaped or plain callable, same shapes the bootstrap
  accepts) and runs the validation on demand, counting checks;
  a loader failure is a coded generic refusal, never the loader's
  own message.

A valid config still never authorises a launch; it only means the
bootstrap preflight would pass.  Real deployed-host enablement,
rehearsal and human acceptance remain human work.
"""

from __future__ import annotations

import copy
import threading
from typing import Mapping

__all__ = [
    "AcceptanceConfigError",
    "REQUIRED_SECTIONS",
    "acceptance_config_template",
    "validate_acceptance_config",
    "merge_acceptance_template",
    "AcceptanceConfigCheck",
]

# Mirrors acceptance_bootstrap_wiring._REQUIRED_SECTIONS; a unit
# test asserts the two stay identical so this cannot drift.
REQUIRED_SECTIONS = (
    "smartstock_acceptance_bootstrap",
    "smartstock_acceptance_install",
    "smartstock_acceptance_hooks",
    "smartstock_acceptance_health_route",
    "smartstock_acceptance_health",
    "smartstock_health",
)


class AcceptanceConfigError(Exception):
    """Coded, generic config refusal (no config detail leaks)."""

    def __init__(self, code: str, sections=()) -> None:
        super().__init__(code)
        self.code = code
        # Section names only -- never values.
        self.sections = tuple(sections)


def _section_ok(value) -> bool:
    return (
        isinstance(value, Mapping)
        and set(value) == {"enabled"}
        and value["enabled"] is True
    )


def acceptance_config_template() -> dict:
    """Fresh template: exactly the required sections, enabled."""
    return {name: {"enabled": True} for name in REQUIRED_SECTIONS}


def validate_acceptance_config(config) -> dict:
    """Name-only missing/malformed report; values never copied."""
    if not isinstance(config, Mapping):
        return {
            "ok": False,
            "error": "acceptance_config_invalid",
            "missing": list(REQUIRED_SECTIONS),
            "malformed": [],
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
    missing = [n for n in REQUIRED_SECTIONS if n not in config]
    malformed = [
        n for n in REQUIRED_SECTIONS
        if n in config and not _section_ok(config[n])
    ]
    return {
        "ok": not missing and not malformed,
        "error": None if not missing and not malformed
        else "acceptance_config_not_enabled",
        "missing": missing,
        "malformed": malformed,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }


def merge_acceptance_template(existing) -> dict:
    """Fill missing required sections; refuse conflicting ones."""
    if not isinstance(existing, Mapping):
        raise AcceptanceConfigError("acceptance_config_invalid")
    conflicting = [
        n for n in REQUIRED_SECTIONS
        if n in existing and not _section_ok(existing[n])
    ]
    if conflicting:
        raise AcceptanceConfigError(
            "acceptance_config_conflict", conflicting
        )
    merged = copy.deepcopy(dict(existing))
    for name in REQUIRED_SECTIONS:
        merged.setdefault(name, {"enabled": True})
    return merged


class AcceptanceConfigCheck:
    """Run validate_acceptance_config against a host loader."""

    def __init__(self, config_loader) -> None:
        load = getattr(config_loader, "load", None)
        if not callable(load):
            load = config_loader if callable(config_loader) else None
        if load is None:
            raise AcceptanceConfigError(
                "acceptance_config_not_configured"
            )
        self._load = load
        self._lock = threading.Lock()
        self._checks = 0
        self._ok_checks = 0
        self._failed_checks = 0
        self._last_ok = None

    def check(self) -> dict:
        """Load + validate; loader errors are coded, never raw."""
        try:
            config = self._load()
        except Exception as exc:
            code = getattr(exc, "code", None)
            with self._lock:
                self._checks += 1
                self._failed_checks += 1
                self._last_ok = False
            if isinstance(code, str) and code:
                raise AcceptanceConfigError(code) from None
            raise AcceptanceConfigError(
                "acceptance_config_unavailable"
            ) from None
        result = validate_acceptance_config(config)
        with self._lock:
            self._checks += 1
            if result["ok"]:
                self._ok_checks += 1
            else:
                self._failed_checks += 1
            self._last_ok = result["ok"]
        return result

    def status(self) -> dict:
        """Counts/state only; no config content ever returned."""
        with self._lock:
            return {
                "checks": self._checks,
                "ok_checks": self._ok_checks,
                "failed_checks": self._failed_checks,
                "last_ok": self._last_ok,
                "launch_authorised": False,
                "human_acceptance_required": True,
            }
