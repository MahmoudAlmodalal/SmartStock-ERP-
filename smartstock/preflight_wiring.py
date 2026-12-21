"""Deployment preflight for the SmartStock preview stack (#35).

One fail-closed check the deployed host runs before ``--run``: it
loads the host-owned site config through a host-supplied loader
(e.g. the merged ConfigFileLoader) and verifies every required
``smartstock_*`` section is present and explicitly enabled, so a
half-configured deployment refuses to start instead of booting
with silently disabled layers. Optionally delegates to HostMain
``--check`` after the section check passes.

Fail-closed by construction:
- ``smartstock_preflight`` must be a mapping with ``enabled``
  exactly True; unknown keys are refused.
- ``required_sections`` must be a non-empty list of unique
  allow-listed section names (the known wiring sections below);
  anything else is refused, never guessed.
- Each required section must be present as a mapping with
  ``enabled`` exactly True, except the boolean flag section
  ``smartstock_e2e_enabled`` which must be exactly True.
  Missing, non-mapping or not-exactly-True means not ready.
- Optional ``forbid_unknown_sections`` (default False): when
  exactly True, any ``smartstock_*`` top-level key outside the
  allow-list plus ``smartstock_preflight`` makes it not ready.
- Config comes only from the host-supplied loader; loader
  failures are generic. Results are section names + counts only:
  no config values, paths or exception text ever leak.
- Preflight never starts anything: the optional HostMain
  delegate is invoked with ``--check`` only, and a delegate
  failure or non-zero result means not ready. Human acceptance
  stays required; a passing preflight is not a launch approval.

This module reads nothing at import time and registers nothing.
Running it against the actual deployed host config, real
rehearsals and human acceptance remain with the deployed host
and issue #35.
"""

from __future__ import annotations

import threading
from typing import Any, Mapping, Optional

_KNOWN_SECTIONS = frozenset({
    "smartstock_host_main",
    "smartstock_process_runner",
    "smartstock_signal_handling",
    "smartstock_lifecycle",
    "smartstock_shutdown",
    "smartstock_host_composition",
    "smartstock_host_entrypoint",
    "smartstock_host_startup",
    "smartstock_scheduler",
    "smartstock_health",
    "smartstock_evidence_store",
    "smartstock_evidence_bundle",
    "smartstock_rehearsal",
    "smartstock_e2e_enabled",
    "smartstock_preview_callsite",
})
_FLAG_SECTIONS = frozenset({"smartstock_e2e_enabled"})
_CONFIG_KEYS = {"enabled", "required_sections", "forbid_unknown_sections"}


class PreflightError(RuntimeError):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _resolve_config(config: Any) -> dict:
    if not isinstance(config, Mapping):
        raise PreflightError("preflight_not_configured", 503)
    section = config.get("smartstock_preflight")
    if not isinstance(section, Mapping) or section.get("enabled") is not True:
        raise PreflightError("preflight_not_configured", 503)
    if set(section) - _CONFIG_KEYS:
        raise PreflightError("preflight_config_invalid", 400)
    required = section.get("required_sections")
    if not isinstance(required, (list, tuple)) or not required:
        raise PreflightError("preflight_config_invalid", 400)
    names = []
    for name in required:
        if not isinstance(name, str) or name not in _KNOWN_SECTIONS \
                or name in names:
            raise PreflightError("preflight_config_invalid", 400)
        names.append(name)
    forbid = section.get("forbid_unknown_sections", False)
    if not isinstance(forbid, bool):
        raise PreflightError("preflight_config_invalid", 400)
    return {"required": names, "forbid_unknown": forbid}


class DeploymentPreflight:
    """Required-section check (+ optional HostMain --check)."""

    def __init__(self, config_loader, host_main: Any = None) -> None:
        if not callable(config_loader):
            raise PreflightError("preflight_loader_invalid", 400)
        if host_main is not None and not callable(getattr(host_main, "main", None)):
            raise PreflightError("preflight_host_main_invalid", 400)
        self._load_config = config_loader
        self._host_main = host_main
        self._lock = threading.Lock()
        self._counts = {"checks": 0, "ready": 0, "not_ready": 0,
                        "loader_failures": 0, "delegate_failures": 0}

    def check(self) -> dict:
        with self._lock:
            self._counts["checks"] += 1
        try:
            config = self._load_config()
        except Exception:
            with self._lock:
                self._counts["loader_failures"] += 1
                self._counts["not_ready"] += 1
            raise PreflightError("preflight_config_unavailable", 503) from None
        cfg = _resolve_config(config)
        missing, disabled = [], []
        for name in cfg["required"]:
            value = config.get(name)
            if name in _FLAG_SECTIONS:
                if value is None:
                    missing.append(name)
                elif value is not True:
                    disabled.append(name)
            elif value is None:
                missing.append(name)
            elif not isinstance(value, Mapping) or value.get("enabled") is not True:
                disabled.append(name)
        unknown = []
        if cfg["forbid_unknown"]:
            allowed = _KNOWN_SECTIONS | {"smartstock_preflight"}
            unknown = sorted(
                k for k in config
                if isinstance(k, str) and k.startswith("smartstock_")
                and k not in allowed)
        ready = not missing and not disabled and not unknown
        delegate_checked = False
        if ready and self._host_main is not None:
            delegate_checked = True
            try:
                code = self._host_main.main(["--check"])
            except Exception:
                code = None
            if code != 0 or isinstance(code, bool):
                ready = False
                with self._lock:
                    self._counts["delegate_failures"] += 1
        with self._lock:
            self._counts["ready" if ready else "not_ready"] += 1
        return {
            "ready": ready,
            "required_count": len(cfg["required"]),
            "missing": missing,
            "disabled": disabled,
            "unknown": unknown,
            "delegate_checked": delegate_checked,
            "human_acceptance_required": True,
        }

    def status(self) -> dict:
        with self._lock:
            return {"counts": dict(self._counts),
                    "known_section_count": len(_KNOWN_SECTIONS),
                    "human_acceptance_required": True}
