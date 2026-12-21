"""Deployment readiness gate for the SmartStock preview stack (#35).

One fail-closed summary the deployed host can show an operator
before a rehearsal or human review: it runs host-supplied check
providers (deployment preflight, health status, evidence-bundle
status) and reports, by check name and counts only, whether every
required check passed. It starts nothing, persists nothing and
never authorises a launch: human acceptance stays required even
when every check is green.

Fail-closed by construction:
- ``smartstock_readiness`` must be a mapping with ``enabled``
  exactly True; unknown keys are refused.
- ``required_checks`` must be a non-empty list of unique
  allow-listed check names (``preflight``, ``health``,
  ``evidence``); anything else is refused, never guessed.
- Every required check needs a host-supplied callable provider;
  a missing provider, a provider exception, a non-mapping result
  or a result that does not strictly prove readiness counts as
  not ready. Provider exception text and result values never
  leak into the summary.
- Optional ``candidate_revision`` (7-64 hex chars) binds the
  summary to one candidate; a provider result that names a
  different ``candidate_revision`` counts as not ready.
- ``launch_authorised`` is always False and
  ``human_acceptance_required`` always True.

This module reads nothing at import time and registers nothing.
Running it against the actual deployed host, real rehearsals and
human acceptance remain with the deployed host and issue #35.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Mapping

_KNOWN_CHECKS = frozenset({"preflight", "health", "evidence"})
_CONFIG_KEYS = {"enabled", "required_checks", "candidate_revision"}
_REVISION_RE = re.compile(r"^[0-9a-f]{7,64}$")


class ReadinessError(RuntimeError):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _resolve_config(config: Any) -> dict:
    if not isinstance(config, Mapping):
        raise ReadinessError("readiness_not_configured", 503)
    section = config.get("smartstock_readiness")
    if not isinstance(section, Mapping) or section.get("enabled") is not True:
        raise ReadinessError("readiness_not_configured", 503)
    if set(section) - _CONFIG_KEYS:
        raise ReadinessError("readiness_config_invalid", 400)
    required = section.get("required_checks")
    if not isinstance(required, (list, tuple)) or not required:
        raise ReadinessError("readiness_config_invalid", 400)
    names = []
    for name in required:
        if not isinstance(name, str) or name not in _KNOWN_CHECKS \
                or name in names:
            raise ReadinessError("readiness_config_invalid", 400)
        names.append(name)
    revision = section.get("candidate_revision")
    if revision is not None and (
            not isinstance(revision, str)
            or not _REVISION_RE.match(revision)):
        raise ReadinessError("readiness_config_invalid", 400)
    return {"required": names, "candidate_revision": revision}


def _count_at_least_one(result: Mapping, keys) -> bool:
    for key in keys:
        value = result.get(key)
        if isinstance(value, int) and not isinstance(value, bool) \
                and value >= 1:
            return True
    return False


def _check_passed(name: str, result: Any, revision) -> bool:
    if not isinstance(result, Mapping):
        return False
    named = result.get("candidate_revision")
    if revision is not None and named is not None and named != revision:
        return False
    if name == "preflight":
        return result.get("ready") is True
    if name == "health":
        return result.get("healthy") is True \
            or result.get("status") == "ok"
    if name == "evidence":
        return result.get("ready") is True or _count_at_least_one(
            result, ("persisted_count", "bundle_count", "bundles"))
    return False


class DeploymentReadiness:
    """Required-check summary (+ never a launch approval)."""

    def __init__(self, config_loader, providers: Any = None) -> None:
        if not callable(config_loader):
            raise ReadinessError("readiness_loader_invalid", 400)
        if providers is None:
            providers = {}
        if not isinstance(providers, Mapping) or any(
                not isinstance(k, str) or k not in _KNOWN_CHECKS
                or not callable(v) for k, v in providers.items()):
            raise ReadinessError("readiness_providers_invalid", 400)
        self._load_config = config_loader
        self._providers = dict(providers)
        self._lock = threading.Lock()
        self._counts = {"checks": 0, "ready": 0, "not_ready": 0,
                        "provider_failures": 0}

    def check(self) -> dict:
        with self._lock:
            self._counts["checks"] += 1
        try:
            config = self._load_config()
        except Exception:
            with self._lock:
                self._counts["provider_failures"] += 1
                self._counts["not_ready"] += 1
            raise ReadinessError(
                "readiness_config_unavailable", 503) from None
        cfg = _resolve_config(config)
        passed, failed, missing = [], [], []
        for name in cfg["required"]:
            provider = self._providers.get(name)
            if provider is None:
                missing.append(name)
                continue
            try:
                result = provider()
            except Exception:
                with self._lock:
                    self._counts["provider_failures"] += 1
                failed.append(name)
                continue
            if _check_passed(name, result, cfg["candidate_revision"]):
                passed.append(name)
            else:
                failed.append(name)
        ready = not failed and not missing
        with self._lock:
            self._counts["ready" if ready else "not_ready"] += 1
        return {
            "ready_for_human_review": ready,
            "required_count": len(cfg["required"]),
            "passed": passed,
            "failed": failed,
            "missing_providers": missing,
            "candidate_revision": cfg["candidate_revision"],
            "launch_authorised": False,
            "human_acceptance_required": True,
        }

    def status(self) -> dict:
        with self._lock:
            return {"counts": dict(self._counts),
                    "known_check_count": len(_KNOWN_CHECKS),
                    "provider_count": len(self._providers),
                    "launch_authorised": False,
                    "human_acceptance_required": True}
