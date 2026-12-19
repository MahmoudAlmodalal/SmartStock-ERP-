"""Host store binding for SS preview persistence records (#35).

``persistence_wiring`` defines the get/put/delete/items store protocol
and the replay rules; this module binds that protocol to real host
backends so a deployment does not have to hand-roll it:

- ``CachePreviewStore`` over a Frappe/Redis-shaped cache object
  (``get_value`` / ``set_value`` / ``delete_value`` / ``get_keys``);
- ``DbPreviewStore`` over host-injected table callables
  (``fetch`` / ``upsert`` / ``delete`` / ``scan``), so the actual
  DocType/table stays owned by the host app.

Fail-closed throughout, matching the rest of the preview stack:
- the backend is chosen only from site config
  ``smartstock_preview_store`` (``{"backend": "cache"|"db"|"memory",
  "namespace": ...}``); anything malformed builds no store at all,
  which makes ``dispatch_persisted`` refuse rather than silently
  re-run handlers when persistence is enabled;
- keys must be the 64-char hex record keys from
  ``persistence_wiring.record_key`` and are namespaced, so preview
  records can never collide with or enumerate unrelated host data;
- records are stored as bounded JSON; a corrupted or oversized stored
  value raises instead of looking like "no record", because treating
  corruption as absence would re-run a handler that may already have
  run;
- enumeration (``items``) only ever returns keys inside the namespace
  and refuses if the backend cannot enumerate, rather than pretending
  the store is empty (pruning/capacity rely on it).

Preview-only: this persists preview outcomes for retry safety; it
writes no business documents.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from smartstock import persistence_wiring

MAX_RECORD_BYTES = 64 * 1024
DEFAULT_NAMESPACE = "smartstock:preview"
_NAMESPACE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_BACKENDS = ("cache", "db", "memory")


class StoreCorruptError(RuntimeError):
    """A stored record exists but cannot be trusted."""


def parse_store_config(raw: Any) -> dict[str, Any]:
    """Normalise ``smartstock_preview_store`` site config.

    Returns ``{"backend": None, "namespace": None}`` for anything other
    than an explicit, well-formed backend selection.
    """
    disabled: dict[str, Any] = {"backend": None, "namespace": None}
    if not isinstance(raw, Mapping):
        return disabled
    backend = raw.get("backend")
    if backend not in _BACKENDS:
        return disabled
    namespace = raw.get("namespace", DEFAULT_NAMESPACE)
    if not isinstance(namespace, str) or not _NAMESPACE_RE.match(namespace):
        return disabled
    return {"backend": backend, "namespace": namespace}


def _check_key(key: Any) -> str:
    if not isinstance(key, str) or not _KEY_RE.match(key):
        raise ValueError("invalid preview record key")
    return key


def encode_record(record: Mapping[str, Any]) -> str:
    """Serialise a record to bounded JSON, refusing anything odd."""
    if not isinstance(record, Mapping):
        raise ValueError("preview record must be a mapping")
    text = json.dumps(dict(record), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)
    if len(text.encode("utf-8")) > MAX_RECORD_BYTES:
        raise ValueError("preview record too large")
    return text


def decode_record(raw: Any) -> dict[str, Any] | None:
    """Decode a stored value; ``None`` only for genuine absence.

    Corruption raises :class:`StoreCorruptError` so callers refuse
    instead of re-running a handler.
    """
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StoreCorruptError("stored preview record is not UTF-8") from exc
    if not isinstance(raw, str) or not raw:
        raise StoreCorruptError("stored preview record has unexpected type")
    if len(raw.encode("utf-8")) > MAX_RECORD_BYTES:
        raise StoreCorruptError("stored preview record is oversized")
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise StoreCorruptError("stored preview record is not JSON") from exc
    if not isinstance(parsed, dict):
        raise StoreCorruptError("stored preview record is not an object")
    return parsed


class CachePreviewStore:
    """Store protocol over a Frappe/Redis-shaped cache object."""

    def __init__(self, cache: Any, *, namespace: str = DEFAULT_NAMESPACE) -> None:
        if cache is None or not all(
            callable(getattr(cache, name, None))
            for name in ("get_value", "set_value", "delete_value")
        ):
            raise ValueError("cache backend lacks get/set/delete_value")
        if not isinstance(namespace, str) or not _NAMESPACE_RE.match(namespace):
            raise ValueError("invalid preview store namespace")
        self._cache = cache
        self._prefix = namespace + ":"

    def _full(self, key: str) -> str:
        return self._prefix + _check_key(key)

    def get(self, key: str) -> dict[str, Any] | None:
        return decode_record(self._cache.get_value(self._full(key)))

    def put(self, key: str, record: Mapping[str, Any]) -> None:
        text = encode_record(record)
        expires = record.get("expires_at") if isinstance(record, Mapping) else None
        created = record.get("created_at") if isinstance(record, Mapping) else None
        ttl = None
        if (isinstance(expires, (int, float)) and not isinstance(expires, bool)
                and isinstance(created, (int, float))
                and not isinstance(created, bool) and expires > created):
            ttl = int(expires - created) + 1
        try:
            if ttl is not None:
                self._cache.set_value(self._full(key), text, expires_in_sec=ttl)
            else:
                self._cache.set_value(self._full(key), text)
        except TypeError:
            # Minimal cache doubles may not accept a TTL kwarg; the
            # record's own expires_at still governs replay/pruning.
            self._cache.set_value(self._full(key), text)

    def delete(self, key: str) -> None:
        self._cache.delete_value(self._full(key))

    def items(self) -> list[tuple[str, dict[str, Any]]]:
        get_keys = getattr(self._cache, "get_keys", None)
        if not callable(get_keys):
            raise StoreCorruptError("cache backend cannot enumerate records")
        out: list[tuple[str, dict[str, Any]]] = []
        for full in get_keys(self._prefix + "*") or []:
            if isinstance(full, (bytes, bytearray)):
                full = full.decode("utf-8", "replace")
            if not isinstance(full, str) or not full.startswith(self._prefix):
                continue  # never surface keys outside our namespace
            key = full[len(self._prefix):]
            if not _KEY_RE.match(key):
                continue
            record = self.get(key)
            if record is not None:
                out.append((key, record))
        return out


class DbPreviewStore:
    """Store protocol over host-injected table callables.

    ``fetch(key) -> row|None`` and ``scan() -> rows`` return mappings
    with at least ``record_key`` and ``record_json`` (or the raw JSON
    string); ``upsert(key, record_json, expires_at)`` and
    ``delete(key)`` write.  The host owns the schema; this adapter owns
    validation, encoding, and corruption handling.
    """

    def __init__(self, *, fetch: Callable[..., Any], upsert: Callable[..., Any],
                 delete: Callable[..., Any], scan: Callable[..., Any]) -> None:
        for name, fn in (("fetch", fetch), ("upsert", upsert),
                         ("delete", delete), ("scan", scan)):
            if not callable(fn):
                raise ValueError(f"db backend lacks callable {name}")
        self._fetch, self._upsert = fetch, upsert
        self._delete, self._scan = delete, scan

    @staticmethod
    def _row_json(row: Any) -> Any:
        if row is None or isinstance(row, (str, bytes, bytearray)):
            return row
        if isinstance(row, Mapping):
            return row.get("record_json")
        return getattr(row, "record_json", None)

    def get(self, key: str) -> dict[str, Any] | None:
        return decode_record(self._row_json(self._fetch(_check_key(key))))

    def put(self, key: str, record: Mapping[str, Any]) -> None:
        text = encode_record(record)
        expires = record.get("expires_at") if isinstance(record, Mapping) else None
        self._upsert(_check_key(key), text,
                     expires if isinstance(expires, (int, float))
                     and not isinstance(expires, bool) else None)

    def delete(self, key: str) -> None:
        self._delete(_check_key(key))

    def items(self) -> list[tuple[str, dict[str, Any]]]:
        out: list[tuple[str, dict[str, Any]]] = []
        for row in self._scan() or []:
            if isinstance(row, Mapping):
                key, raw = row.get("record_key"), row.get("record_json")
            else:
                key = getattr(row, "record_key", None)
                raw = getattr(row, "record_json", None)
            if not isinstance(key, str) or not _KEY_RE.match(key):
                continue  # foreign/malformed rows are never surfaced
            record = decode_record(raw)
            if record is not None:
                out.append((key, record))
        return out


def build_store(config: Any, *, cache: Any = None,
                db: Mapping[str, Callable[..., Any]] | None = None) -> Any:
    """Build the configured store, or ``None`` if not safely configured.

    Returning ``None`` is the fail-closed path: with persistence
    enabled, ``dispatch_persisted`` then refuses instead of re-running.
    """
    cfg = parse_store_config(config)
    backend = cfg["backend"]
    try:
        if backend == "memory":
            return persistence_wiring.InMemoryPreviewStore()
        if backend == "cache":
            return CachePreviewStore(cache, namespace=cfg["namespace"])
        if backend == "db" and isinstance(db, Mapping):
            return DbPreviewStore(fetch=db.get("fetch"), upsert=db.get("upsert"),
                                  delete=db.get("delete"), scan=db.get("scan"))
    except (ValueError, TypeError):
        return None
    return None


def store_health(store: Any, *, now: Any) -> dict[str, Any]:
    """Counts-only health for operators; never record contents."""
    status = persistence_wiring.store_status(store, now=now)
    if not status.get("ok"):
        return {"ok": False, "backend_ready": False,
                "error": status.get("error", {"code": "store_failed"})}
    return {"ok": True, "backend_ready": True,
            "records": status["records"], "live": status["live"],
            "expired": status["expired"]}
