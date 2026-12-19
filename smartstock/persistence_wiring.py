"""Persistence wiring for SS preview idempotency records (#35).

The preview dispatch layer (``api_wiring``) already requires an
idempotency key for state-changing previews, but nothing remembered
the outcome, so a retry re-ran the handler.  This module is the
persistence seam: a host-injected record store plus the rules for
replaying, conflicting, expiring, and pruning stored preview results.

Fail-closed throughout:
- persistence is off unless site config explicitly enables it with a
  sane TTL; malformed config leaves it off, never half-on;
- only successful preview envelopes are stored, never refusals;
- a stored record replays only for the same endpoint, actor, and
  idempotency key *and* an identical (secret-redacted) payload
  fingerprint; the same key with a different payload is a conflict,
  not a silent overwrite;
- expired records are deleted, never replayed;
- store failures are disclosed in the envelope, never hidden, and a
  failed lookup never falls through to re-running a handler that may
  already have run (that path refuses instead).

This is still preview-only: it persists preview outcomes for retry
safety, it does not write business documents.  The host supplies the
real store (database table / cache) behind the small get/put/delete/
items protocol; ``InMemoryPreviewStore`` is for tests and local runs.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from typing import Any, Callable, Mapping

from smartstock import api_wiring

MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 86_400
DEFAULT_MAX_RECORDS = 1_000
MAX_RECORDS_LIMIT = 100_000


def parse_config(raw: Any) -> dict[str, Any]:
    """Normalise ``smartstock_preview_persistence`` site config.

    Anything other than an explicit ``{"enabled": True, ...}`` with a
    valid TTL returns the disabled config.
    """
    disabled = {"enabled": False, "ttl_seconds": None, "max_records": None}
    if not isinstance(raw, Mapping) or raw.get("enabled") is not True:
        return disabled
    ttl = raw.get("ttl_seconds")
    if isinstance(ttl, bool) or not isinstance(ttl, int):
        return disabled
    if not MIN_TTL_SECONDS <= ttl <= MAX_TTL_SECONDS:
        return disabled
    max_records = raw.get("max_records", DEFAULT_MAX_RECORDS)
    if isinstance(max_records, bool) or not isinstance(max_records, int):
        return disabled
    if not 1 <= max_records <= MAX_RECORDS_LIMIT:
        return disabled
    return {"enabled": True, "ttl_seconds": ttl, "max_records": max_records}


def payload_fingerprint(payload: Any) -> str:
    """Stable hash of the secret-redacted payload."""
    canonical = json.dumps(
        api_wiring.redact(payload if isinstance(payload, dict) else {}),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_key(endpoint: str, actor: str, idempotency_key: str) -> str:
    raw = "\x1f".join((endpoint, actor, idempotency_key))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class InMemoryPreviewStore:
    """Thread-safe dict store implementing the host store protocol."""

    def __init__(self) -> None:
        self._records: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._records.get(key)
            return dict(record) if record is not None else None

    def put(self, key: str, record: Mapping[str, Any]) -> None:
        with self._lock:
            self._records[key] = dict(record)

    def delete(self, key: str) -> None:
        with self._lock:
            self._records.pop(key, None)

    def items(self) -> list[tuple[str, dict[str, Any]]]:
        with self._lock:
            return [(key, dict(record)) for key, record in self._records.items()]


def _valid_now(now: Any) -> bool:
    return (
        isinstance(now, (int, float))
        and not isinstance(now, bool)
        and math.isfinite(now)
        and now >= 0
    )


def _store_ready(store: Any) -> bool:
    return store is not None and all(
        callable(getattr(store, name, None))
        for name in ("get", "put", "delete", "items")
    )


def prune_expired(store: Any, *, now: Any) -> dict[str, Any]:
    """Delete every expired record; report how many were removed."""
    if not _store_ready(store) or not _valid_now(now):
        return {"ok": False, "error": {"code": "invalid_prune_request"}}
    removed = 0
    try:
        for key, record in store.items():
            expires = record.get("expires_at") if isinstance(record, Mapping) else None
            if not _valid_now(expires) or expires <= now:
                store.delete(key)
                removed += 1
    except Exception:
        return {"ok": False, "error": {"code": "store_failed"}, "removed": removed}
    return {"ok": True, "removed": removed}


def store_status(store: Any, *, now: Any) -> dict[str, Any]:
    """Counts only — never record contents, actors, or keys."""
    if not _store_ready(store) or not _valid_now(now):
        return {"ok": False, "error": {"code": "invalid_status_request"}}
    try:
        records = [r for _, r in store.items() if isinstance(r, Mapping)]
    except Exception:
        return {"ok": False, "error": {"code": "store_failed"}}
    live = sum(1 for r in records if _valid_now(r.get("expires_at")) and r["expires_at"] > now)
    return {"ok": True, "records": len(records), "live": live, "expired": len(records) - live}


def _enforce_capacity(store: Any, max_records: int, now: float) -> None:
    prune_expired(store, now=now)
    entries = store.items()
    overflow = len(entries) - max_records + 1
    if overflow > 0:
        oldest = sorted(
            entries,
            key=lambda item: item[1].get("created_at", 0)
            if isinstance(item[1], Mapping)
            else 0,
        )
        for key, _ in oldest[:overflow]:
            store.delete(key)


def dispatch_persisted(
    endpoint_name: Any,
    *,
    config: Any = None,
    store: Any = None,
    now: Any = None,
    method: Any = "POST",
    actor: Any = None,
    capabilities: Any = None,
    payload: Any = None,
    idempotency_key: Any = None,
    handlers: Mapping[str, Callable[..., Any]] | None = None,
) -> dict[str, Any]:
    """Run a preview through ``api_wiring.dispatch`` with replay safety.

    When persistence is disabled, unconfigured, or not required for
    the endpoint, this is exactly the plain dispatch plus a
    ``persistence`` marker saying so.
    """
    cfg = parse_config(config)
    endpoint = next(
        (e for e in api_wiring.ENDPOINTS if e.name == endpoint_name), None
    )
    plain = lambda marker: {  # noqa: E731 - small local helper
        **api_wiring.dispatch(
            endpoint_name,
            method=method,
            actor=actor,
            capabilities=capabilities,
            payload=payload,
            idempotency_key=idempotency_key,
            handlers=handlers,
        ),
        "persistence": marker,
    }
    if endpoint is None or not endpoint.requires_idempotency:
        return plain("not_required")
    if not cfg["enabled"]:
        return plain("disabled")
    if (
        not _store_ready(store)
        or not _valid_now(now)
        or not isinstance(actor, str)
        or not actor.strip()
        or not isinstance(idempotency_key, str)
        or not idempotency_key.strip()
    ):
        # Let plain dispatch produce the canonical refusal for bad
        # actor/key; a missing store or clock is a config fault and
        # must not silently re-run handlers, so refuse that directly.
        if isinstance(actor, str) and actor.strip() and isinstance(
            idempotency_key, str
        ) and idempotency_key.strip():
            return {
                "ok": False,
                "endpoint": endpoint.name,
                "preview_only": True,
                "persistence": "store_unavailable",
                "error": {
                    "code": "persistence_unavailable",
                    "message": "Preview persistence is enabled but unavailable.",
                },
            }
        return plain("disabled")

    key = record_key(endpoint.name, actor, idempotency_key)
    fingerprint = payload_fingerprint(payload)
    try:
        existing = store.get(key)
    except Exception:
        return {
            "ok": False,
            "endpoint": endpoint.name,
            "preview_only": True,
            "persistence": "store_failed",
            "error": {
                "code": "persistence_unavailable",
                "message": "Preview persistence lookup failed.",
            },
        }
    if isinstance(existing, Mapping):
        expires = existing.get("expires_at")
        if _valid_now(expires) and expires > now:
            if existing.get("payload_fingerprint") != fingerprint:
                return {
                    "ok": False,
                    "endpoint": endpoint.name,
                    "preview_only": True,
                    "persistence": "conflict",
                    "error": {
                        "code": "idempotency_conflict",
                        "message": "Idempotency key was already used with a different payload.",
                    },
                }
            stored = existing.get("envelope")
            if isinstance(stored, Mapping) and stored.get("ok") is True:
                return {**dict(stored), "persistence": "replayed", "replayed": True}
        try:
            store.delete(key)
        except Exception:
            pass

    envelope = api_wiring.dispatch(
        endpoint_name,
        method=method,
        actor=actor,
        capabilities=capabilities,
        payload=payload,
        idempotency_key=idempotency_key,
        handlers=handlers,
    )
    if envelope.get("ok") is not True:
        return {**envelope, "persistence": "not_stored"}
    try:
        _enforce_capacity(store, cfg["max_records"], float(now))
        store.put(
            key,
            {
                "endpoint": endpoint.name,
                "issue": endpoint.issue,
                "actor": actor,
                "payload_fingerprint": fingerprint,
                "envelope": envelope,
                "created_at": float(now),
                "expires_at": float(now) + cfg["ttl_seconds"],
            },
        )
    except Exception:
        return {**envelope, "persistence": "store_failed"}
    return {**envelope, "persistence": "stored", "replayed": False}
