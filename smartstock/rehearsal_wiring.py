"""E2E rehearsal binding against the booted preview stack (#35).

``e2e_wiring`` runs scenarios through an injected dispatch and
``boot_callsite_wiring`` boots the preview routes exactly once, but
nothing tied a rehearsal to a stack that is actually booted.  This
module is that binding, and it stays fail-closed:

* rehearsal needs explicit host config -- ``smartstock_rehearsal``
  with ``enabled`` exactly ``True``, a non-production
  ``environment`` (test/rehearsal/staging), a hex
  ``candidate_revision`` and a named non-Guest ``actor`` -- plus the
  lower-layer ``smartstock_e2e_enabled`` gate; a scenario payload
  can never enable or reconfigure it;
* the call site must report ``booted`` with a positive route count
  before the first scenario and before every following one, so a
  rehearsal against an unbooted (or since-shutdown) stack refuses
  or stops instead of producing evidence for routes that do not
  exist;
* dispatch is a host-injected callable
  ``(endpoint, payload, idempotency_key) -> dict`` -- typically the
  preview API dispatch of the booted stack; this module opens no
  sockets, talks to no database and performs no business writes;
* scenarios run sequentially in registry order through
  ``e2e_wiring.run_scenario`` (stop-on-failure inside a scenario,
  secret-redacted fingerprints); a failed scenario does not stop
  the remaining scenarios, but losing the boot does -- unrun
  scenarios stay missing in the summary, never silently passed;
* the result is an evidence bundle bound to the candidate
  revision with a bundle fingerprint over the per-scenario
  fingerprints, counts-only status, and
  ``human_acceptance_required`` always ``True`` -- a green
  rehearsal is evidence, never acceptance or launch approval.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from smartstock.e2e_wiring import (
    ALLOWED_ENVIRONMENTS,
    E2EWiringError,
    build_registry,
    run_scenario,
    summarise_runs,
)

_CONFIG_KEY = "smartstock_rehearsal"
_REVISION = re.compile(r"^[0-9a-f]{7,64}$")
MAX_SCENARIOS = 30


class RehearsalError(ValueError):
    """Rehearsal refused (fail closed); carries only a generic code."""


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True,
            "human_acceptance_required": True}


def _rehearsal_config(site_config: Any) -> dict | None:
    """Validated rehearsal config, else None (fail closed)."""
    if not isinstance(site_config, dict):
        return None
    if site_config.get("smartstock_e2e_enabled") is not True:
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None
    if config.get("environment") not in ALLOWED_ENVIRONMENTS:
        return None
    revision = config.get("candidate_revision")
    if not isinstance(revision, str) or not _REVISION.match(revision):
        return None
    actor = config.get("actor")
    if not isinstance(actor, str) or not actor.strip() \
            or actor.strip() == "Guest":
        return None
    return config


def _booted(callsite: Any) -> bool:
    """True only when the call site reports a live booted stack."""
    status_fn = getattr(callsite, "status", None)
    if not callable(status_fn):
        return False
    try:
        status = status_fn()
    except Exception:
        return False
    return isinstance(status, dict) \
        and status.get("booted") is True \
        and isinstance(status.get("route_count"), int) \
        and status["route_count"] > 0


def rehearsal_status(site_config: Any, callsite: Any) -> dict[str, Any]:
    """Counts-only readiness; never config values or route paths."""
    return {"ok": True, "preview_only": True,
            "configured": _rehearsal_config(site_config) is not None,
            "booted": _booted(callsite),
            "human_acceptance_required": True}


def run_rehearsal(site_config: Any, callsite: Any, scenarios: Any,
                  dispatch: Any) -> dict[str, Any]:
    """Run every scenario against the booted stack, fail closed.

    Returns an evidence bundle, or a generic refusal dict.  A
    scenario failure is recorded and the rehearsal continues; a
    lost boot stops it with the remaining scenarios missing.
    """
    config = _rehearsal_config(site_config)
    if config is None:
        return _error("rehearsal_not_configured")
    if not callable(dispatch):
        return _error("rehearsal_dispatch_unavailable")
    if not _booted(callsite):
        return _error("preview_not_booted")
    try:
        registry = build_registry(scenarios)
    except E2EWiringError:
        return _error("rehearsal_scenarios_invalid", 400)
    if not registry or len(registry) > MAX_SCENARIOS:
        return _error("rehearsal_scenarios_invalid", 400)

    records = []
    stopped = False
    for scenario_id in sorted(registry):
        if not _booted(callsite):
            stopped = True
            break
        try:
            records.append(run_scenario(
                registry[scenario_id], dispatch, site_config,
                config["environment"], config["candidate_revision"]))
        except E2EWiringError:
            return _error("rehearsal_refused")

    summary = summarise_runs(records, sorted(registry))
    bundle = {
        "candidate_revision": config["candidate_revision"],
        "environment": config["environment"],
        "actor": config["actor"].strip(),
        "evidence_kind": "booted_preview_rehearsal",
        "records": records,
        "summary": summary,
        "stopped_boot_lost": stopped,
    }
    canonical = json.dumps(
        {key: bundle[key] for key in
         ("candidate_revision", "environment", "evidence_kind")},
        sort_keys=True, separators=(",", ":"))
    fingerprints = [record.get("fingerprint") for record in records]
    bundle["fingerprint"] = hashlib.sha256(
        (canonical + "|" + "|".join(
            fp if isinstance(fp, str) else "" for fp in fingerprints)
         ).encode("utf-8")).hexdigest()
    return {"ok": True, "preview_only": True,
            "human_acceptance_required": True,
            "all_passed": summary["all_passed"],
            "bundle": bundle}
