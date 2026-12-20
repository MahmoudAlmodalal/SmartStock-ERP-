"""Host evidence-store binding (#35).

``evidence_bundle_wiring`` persists verified rehearsal bundles
through a host-injected ``get``/``put`` store, but no concrete
store existed for a deployed host to inject.  This module is
that binding, fail-closed:

* the store is built only from explicit host config --
  ``smartstock_evidence_store`` with ``enabled`` exactly ``True``
  and an absolute ``root`` directory the host owns; anything
  else yields no store, never a default location;
* only the exact content-addressed evidence key shape
  (``smartstock-evidence/<64-hex>.json``) is accepted, so the
  store can never be used as a general file read/write oracle:
  traversal, absolute keys, other prefixes and non-JSON names
  are refused before touching the filesystem;
* writes are atomic (unique temp file in the same directory,
  flush + fsync, ``os.replace``), size-capped to the bundle
  limit, and never follow a symlinked evidence directory or
  file -- a planted symlink refuses the operation instead of
  redirecting evidence outside the host root;
* reads return ``None`` only for a genuinely missing bundle;
  oversized or non-regular entries raise, so
  ``evidence_bundle_wiring`` reports the store unavailable
  rather than treating corruption as absence;
* ``store_status`` is counts/booleans only -- the root path and
  config values are never returned -- and
  ``human_acceptance_required`` stays ``True``: a stored bundle
  is evidence for a human, never acceptance.
"""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path
from typing import Any

_CONFIG_KEY = "smartstock_evidence_store"
_KEY = re.compile(r"^smartstock-evidence/([0-9a-f]{64})\.json$")
MAX_BUNDLE_BYTES = 1_048_576


class EvidenceStoreError(RuntimeError):
    """Raised for any refused or failed store operation."""


def _config(site_config: Any) -> Path | None:
    if not isinstance(site_config, dict):
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None
    root = config.get("root")
    if not isinstance(root, str) or not root:
        return None
    path = Path(root)
    if not path.is_absolute() or ".." in path.parts:
        return None
    return path


def store_status(site_config: Any) -> dict[str, Any]:
    """Booleans-only readiness; never the root path."""
    root = _config(site_config)
    return {"ok": True, "preview_only": True,
            "configured": root is not None,
            "root_exists": bool(root and root.is_dir()
                                and not root.is_symlink()),
            "human_acceptance_required": True}


class EvidenceStore:
    """Filesystem ``get``/``put`` store for evidence bundles."""

    def __init__(self, root: Path):
        self._root = root

    def _directory(self, create: bool) -> Path:
        if self._root.is_symlink() or not self._root.is_dir():
            raise EvidenceStoreError("evidence store root unavailable")
        directory = self._root / "smartstock-evidence"
        if directory.is_symlink():
            raise EvidenceStoreError("evidence store directory refused")
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
            if directory.is_symlink() or not directory.is_dir():
                raise EvidenceStoreError(
                    "evidence store directory refused")
        return directory

    def _path(self, key: Any, create: bool) -> Path:
        match = _KEY.match(key) if isinstance(key, str) else None
        if match is None:
            raise EvidenceStoreError("evidence key refused")
        path = self._directory(create) / (match.group(1) + ".json")
        if path.is_symlink():
            raise EvidenceStoreError("evidence entry refused")
        return path

    def get(self, key: str) -> bytes | None:
        path = self._path(key, create=False)
        if not path.exists():
            return None
        if not path.is_file():
            raise EvidenceStoreError("evidence entry refused")
        if path.stat().st_size > MAX_BUNDLE_BYTES:
            raise EvidenceStoreError("evidence entry too large")
        return path.read_bytes()

    def put(self, key: str, payload: Any) -> None:
        if not isinstance(payload, (bytes, bytearray)) \
                or not payload or len(payload) > MAX_BUNDLE_BYTES:
            raise EvidenceStoreError("evidence payload refused")
        path = self._path(key, create=True)
        tmp = path.with_name(
            "." + path.stem + "." + secrets.token_hex(8) + ".tmp")
        try:
            with open(tmp, "xb") as handle:
                handle.write(bytes(payload))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise


def build_evidence_store(site_config: Any) -> EvidenceStore | None:
    """Return the configured store, or ``None`` fail-closed."""
    root = _config(site_config)
    if root is None or root.is_symlink() or not root.is_dir():
        return None
    return EvidenceStore(root)
