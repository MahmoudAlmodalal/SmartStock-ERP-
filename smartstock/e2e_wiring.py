"""E2E evidence harness wiring (#35 parent; SS slices #37-#57).

Preview/evidence layer only. The host injects the dispatch callable
(typically the preview API dispatch); this module never talks to a
database, never enables itself, and never claims human acceptance.
A run only produces an evidence record bound to a candidate revision
in a non-production environment, with secret-bearing payload values
redacted before fingerprinting.
"""

import copy
import hashlib
import json
import re

MAX_STEPS = 50
MAX_PAYLOAD_BYTES = 64 * 1024
ALLOWED_ENVIRONMENTS = ("test", "rehearsal", "staging")
_SCENARIO_ID = re.compile(r"^E2E-\d{3}$")
_REVISION = re.compile(r"^[0-9a-f]{7,64}$")
_SECRET_MARKERS = ("secret", "password", "token", "api_key", "apikey",
                   "credential", "authorization")


class E2EWiringError(ValueError):
    """Raised for malformed scenarios or refused runs (fail closed)."""


def _redact(value):
    if isinstance(value, dict):
        return {
            key: ("[redacted]" if any(m in str(key).lower()
                                      for m in _SECRET_MARKERS)
                  else _redact(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    return value


def _fingerprint(record):
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"),
                           default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_scenario(scenario):
    """Return a normalised copy, or raise E2EWiringError."""
    if not isinstance(scenario, dict):
        raise E2EWiringError("scenario must be an object")
    scenario_id = scenario.get("id")
    if not isinstance(scenario_id, str) or not _SCENARIO_ID.match(scenario_id):
        raise E2EWiringError("scenario id must look like E2E-001")
    steps = scenario.get("steps")
    if not isinstance(steps, list) or not steps:
        raise E2EWiringError("scenario needs at least one step")
    if len(steps) > MAX_STEPS:
        raise E2EWiringError("scenario exceeds step limit")
    normalised = []
    for step in steps:
        if not isinstance(step, dict):
            raise E2EWiringError("step must be an object")
        endpoint = step.get("endpoint")
        payload = step.get("payload", {})
        if not isinstance(endpoint, str) or not endpoint.strip():
            raise E2EWiringError("step endpoint is required")
        if not isinstance(payload, dict):
            raise E2EWiringError("step payload must be an object")
        try:
            encoded = json.dumps(payload).encode("utf-8")
        except (TypeError, ValueError):
            raise E2EWiringError("step payload is not JSON-serialisable")
        if len(encoded) > MAX_PAYLOAD_BYTES:
            raise E2EWiringError("step payload exceeds size limit")
        normalised.append({"endpoint": endpoint.strip(),
                           "payload": copy.deepcopy(payload)})
    return {"id": scenario_id, "steps": normalised}


def build_registry(scenarios):
    """Validate a scenario list into an id -> scenario registry."""
    if not isinstance(scenarios, (list, tuple)):
        raise E2EWiringError("scenarios must be a list")
    registry = {}
    for scenario in scenarios:
        normalised = validate_scenario(scenario)
        if normalised["id"] in registry:
            raise E2EWiringError("duplicate scenario id: " + normalised["id"])
        registry[normalised["id"]] = normalised
    return registry


def run_scenario(scenario, dispatch, config, environment,
                 candidate_revision):
    """Run one scenario through the injected dispatch, fail closed.

    Refuses unless the host config explicitly enables E2E evidence,
    the environment is non-production, and a candidate revision is
    bound. Steps run sequentially and stop at the first failure;
    handler exceptions are reported generically, never leaked.
    """
    config = config if isinstance(config, dict) else {}
    if config.get("smartstock_e2e_enabled") is not True:
        raise E2EWiringError("e2e evidence is not enabled")
    if environment not in ALLOWED_ENVIRONMENTS:
        raise E2EWiringError("e2e evidence refused outside test/rehearsal/staging")
    if not isinstance(candidate_revision, str) or \
            not _REVISION.match(candidate_revision):
        raise E2EWiringError("candidate revision is required")
    if not callable(dispatch):
        raise E2EWiringError("dispatch callable is required")
    normalised = validate_scenario(scenario)

    results = []
    passed = True
    for index, step in enumerate(normalised["steps"]):
        if not passed:
            results.append({"endpoint": step["endpoint"], "status": "skipped"})
            continue
        idempotency_key = "%s:%s:%d" % (normalised["id"],
                                        candidate_revision, index)
        try:
            outcome = dispatch(step["endpoint"],
                               copy.deepcopy(step["payload"]),
                               idempotency_key)
        except Exception:
            outcome = None
        if isinstance(outcome, dict) and outcome.get("ok") is True:
            results.append({"endpoint": step["endpoint"], "status": "passed"})
        else:
            passed = False
            code = outcome.get("error") if isinstance(outcome, dict) else None
            results.append({"endpoint": step["endpoint"], "status": "failed",
                            "error": code if isinstance(code, str)
                            else "step_failed"})
    record = {
        "scenario_id": normalised["id"],
        "candidate_revision": candidate_revision,
        "environment": environment,
        "evidence_kind": "injected_dispatch",
        "human_acceptance_required": True,
        "passed": passed,
        "steps": results,
        "payloads": [_redact(step["payload"])
                     for step in normalised["steps"]],
    }
    record["fingerprint"] = _fingerprint(
        {key: value for key, value in record.items()})
    return record


def summarise_runs(records, expected_ids):
    """Counts-only summary; all_passed only when every expected
    scenario is present exactly once and passed."""
    expected = list(expected_ids or [])
    seen = {}
    duplicates = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        scenario_id = record.get("scenario_id")
        if scenario_id in seen:
            duplicates.append(scenario_id)
        seen[scenario_id] = record
    missing = [sid for sid in expected if sid not in seen]
    failed = [sid for sid in expected
              if sid in seen and seen[sid].get("passed") is not True]
    return {
        "expected": len(expected),
        "recorded": len([sid for sid in expected if sid in seen]),
        "missing": missing,
        "failed": failed,
        "duplicates": sorted(set(duplicates)),
        "all_passed": bool(expected) and not missing and not failed
        and not duplicates,
        "human_acceptance_required": True,
    }
