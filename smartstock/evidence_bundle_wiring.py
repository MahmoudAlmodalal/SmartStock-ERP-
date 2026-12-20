"""Evidence bundle persistence/export binding (#35).

``rehearsal_wiring.run_rehearsal`` produces a revision-bound
evidence bundle in memory; nothing could store or export it for
the human reviewer.  This module is that binding, fail-closed:

* persistence needs explicit host config --
  ``smartstock_evidence_bundle`` with ``enabled`` exactly ``True``
  and a hex ``candidate_revision``; a bundle for any other
  revision, or a malformed bundle, is refused, never stored;
* the bundle fingerprint is recomputed exactly as
  ``rehearsal_wiring`` computed it and must match, so a tampered
  or hand-assembled bundle cannot be persisted as rehearsal
  evidence; secret-shaped values anywhere in the bundle refuse
  the write (rehearsal records are already redacted);
* storage is a host-injected mapping-like store with
  ``get(key) -> bytes | None`` and ``put(key, bytes)`` -- this
  module opens no files, sockets or database connections;
* bundles are content-addressed by fingerprint: re-persisting
  the same bundle is idempotent, different bytes under the same
  key are a hard conflict, and every read re-verifies the
  checksum and fingerprint before returning anything;
* export is a counts-only manifest (revision, environment,
  scenario counts, fingerprint, byte size) -- never payloads,
  actor or config values -- and ``human_acceptance_required``
  is always ``True``: stored evidence is never acceptance.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_CONFIG_KEY = "smartstock_evidence_bundle"
_REVISION = re.compile(r"^[0-9a-f]{7,64}$")
_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
_SECRET_KEY = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|authorization|cookie)",
    re.IGNORECASE)
MAX_BUNDLE_BYTES = 1_048_576
MAX_RECORDS = 30
_KEY_PREFIX = "smartstock-evidence/"


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True,
            "human_acceptance_required": True}


def _config(site_config: Any) -> dict | None:
    if not isinstance(site_config, dict):
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None
    revision = config.get("candidate_revision")
    if not isinstance(revision, str) or not _REVISION.match(revision):
        return None
    return config


def _has_secret(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            (_SECRET_KEY.search(str(key))
             and item not in ("[redacted]", None, ""))
            or _has_secret(item)
            for key, item in value.items())
    if isinstance(value, list):
        return any(_has_secret(item) for item in value)
    return False


def _fingerprint(bundle: dict) -> str:
    canonical = json.dumps(
        {key: bundle.get(key) for key in
         ("candidate_revision", "environment", "evidence_kind")},
        sort_keys=True, separators=(",", ":"))
    fingerprints = [record.get("fingerprint")
                    if isinstance(record, dict) else None
                    for record in bundle.get("records", [])]
    return hashlib.sha256(
        (canonical + "|" + "|".join(
            fp if isinstance(fp, str) else "" for fp in fingerprints)
         ).encode("utf-8")).hexdigest()


def _valid_bundle(bundle: Any, revision: str) -> bool:
    if not isinstance(bundle, dict):
        return False
    if bundle.get("candidate_revision") != revision:
        return False
    if bundle.get("evidence_kind") != "booted_preview_rehearsal":
        return False
    if not isinstance(bundle.get("environment"), str) \
            or not bundle["environment"]:
        return False
    records = bundle.get("records")
    if not isinstance(records, list) or not records \
            or len(records) > MAX_RECORDS:
        return False
    if not isinstance(bundle.get("summary"), dict):
        return False
    fingerprint = bundle.get("fingerprint")
    if not isinstance(fingerprint, str) \
            or not _FINGERPRINT.match(fingerprint):
        return False
    if _fingerprint(bundle) != fingerprint:
        return False
    return not _has_secret(bundle)


def _serialise(bundle: dict) -> bytes:
    return json.dumps(bundle, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def evidence_status(site_config: Any) -> dict[str, Any]:
    """Counts-only readiness; never config values."""
    return {"ok": True, "preview_only": True,
            "configured": _config(site_config) is not None,
            "human_acceptance_required": True}


def persist_bundle(site_config: Any, store: Any,
                   bundle: Any) -> dict[str, Any]:
    """Store one verified bundle content-addressed, fail closed."""
    config = _config(site_config)
    if config is None:
        return _error("evidence_bundle_not_configured")
    get = getattr(store, "get", None)
    put = getattr(store, "put", None)
    if not callable(get) or not callable(put):
        return _error("evidence_store_unavailable")
    if not _valid_bundle(bundle, config["candidate_revision"]):
        return _error("evidence_bundle_invalid", 400)
    payload = _serialise(bundle)
    if len(payload) > MAX_BUNDLE_BYTES:
        return _error("evidence_bundle_too_large", 413)
    key = _KEY_PREFIX + bundle["fingerprint"] + ".json"
    try:
        existing = get(key)
    except Exception:
        return _error("evidence_store_unavailable")
    if existing is not None:
        if existing == payload:
            return {"ok": True, "preview_only": True,
                    "human_acceptance_required": True,
                    "stored": True, "already_present": True,
                    "key": key, "bytes": len(payload),
                    "fingerprint": bundle["fingerprint"]}
        return _error("evidence_bundle_conflict", 409)
    try:
        put(key, payload)
        written = get(key)
    except Exception:
        return _error("evidence_store_unavailable")
    if written != payload:
        return _error("evidence_bundle_unverified")
    return {"ok": True, "preview_only": True,
            "human_acceptance_required": True,
            "stored": True, "already_present": False,
            "key": key, "bytes": len(payload),
            "fingerprint": bundle["fingerprint"]}


def load_bundle(site_config: Any, store: Any,
                fingerprint: Any) -> dict[str, Any]:
    """Read back one bundle, re-verifying it before returning."""
    config = _config(site_config)
    if config is None:
        return _error("evidence_bundle_not_configured")
    get = getattr(store, "get", None)
    if not callable(get):
        return _error("evidence_store_unavailable")
    if not isinstance(fingerprint, str) \
            or not _FINGERPRINT.match(fingerprint):
        return _error("evidence_bundle_invalid", 400)
    try:
        payload = get(_KEY_PREFIX + fingerprint + ".json")
    except Exception:
        return _error("evidence_store_unavailable")
    if payload is None:
        return _error("evidence_bundle_missing", 404)
    if not isinstance(payload, (bytes, bytearray)) \
            or len(payload) > MAX_BUNDLE_BYTES:
        return _error("evidence_bundle_unverified")
    try:
        bundle = json.loads(bytes(payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return _error("evidence_bundle_unverified")
    if not _valid_bundle(bundle, config["candidate_revision"]) \
            or bundle["fingerprint"] != fingerprint:
        return _error("evidence_bundle_unverified")
    return {"ok": True, "preview_only": True,
            "human_acceptance_required": True, "bundle": bundle}


def export_manifest(site_config: Any, store: Any,
                    fingerprint: Any) -> dict[str, Any]:
    """Counts-only manifest for the human reviewer; no payloads."""
    loaded = load_bundle(site_config, store, fingerprint)
    if not loaded["ok"]:
        return loaded
    bundle = loaded["bundle"]
    summary = bundle["summary"]
    return {"ok": True, "preview_only": True,
            "human_acceptance_required": True,
            "manifest": {
                "candidate_revision": bundle["candidate_revision"],
                "environment": bundle["environment"],
                "evidence_kind": bundle["evidence_kind"],
                "fingerprint": bundle["fingerprint"],
                "record_count": len(bundle["records"]),
                "all_passed": summary.get("all_passed") is True,
                "stopped_boot_lost":
                    bundle.get("stopped_boot_lost") is True,
                "bytes": len(_serialise(bundle)),
            }}
