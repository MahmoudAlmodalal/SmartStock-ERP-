"""Host config-file loader for the SmartStock preview stack (#35).

Supplies the ``config_loader`` callable the merged HostMain expects:
``ConfigFileLoader(path).load()`` reads one host-owned JSON file and
returns the site-config mapping. The path comes only from host code
(or one allow-listed environment variable read by host code through
``from_environment``); never from argv, requests or payloads.

Fail-closed by construction:
- The path must be an absolute string naming an existing regular
  file; symlinks (file or any parent component resolved differently)
  are refused, as are directories, devices and missing files.
- Size is capped (256 KiB default, host may lower it, never raise
  past 1 MiB); content must be UTF-8 JSON, a single top-level
  object, with no duplicate keys at any level and no NaN/Infinity.
- Top-level keys must be strings starting with ``smartstock_``;
  anything else is refused so a wrong file cannot silently feed
  unrelated settings into the stack.
- Every failure is a generic coded error: no path, file content,
  config values or exception text ever leak.
- ``load()`` re-reads and re-validates on every call (no stale
  cache) and returns a deep copy, so callers cannot mutate a
  shared config. ``status()`` is counts/state only and never
  exposes the path; human acceptance stays required.

This module reads nothing at import time and registers nothing.
Pointing it at the actual deployed host's config file, real
rehearsals and human acceptance remain with the deployed host
and issue #35.
"""

from __future__ import annotations

import copy
import json
import math
import os
import stat as _stat
import threading
from typing import Any, Mapping, Optional

_ENV_VAR = "SMARTSTOCK_CONFIG_FILE"
_DEFAULT_MAX_BYTES = 256 * 1024
_HARD_MAX_BYTES = 1024 * 1024
_KEY_PREFIX = "smartstock_"


class ConfigFileError(RuntimeError):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ConfigFileError("config_file_duplicate_key", 400)
        obj[key] = value
    return obj


def _reject_constant(_value):
    raise ConfigFileError("config_file_invalid", 400)


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ConfigFileError("config_file_invalid", 400)
    return value


def _open_regular_no_follow(path):
    """Open path refusing symlinks in every component.

    Walks parent directories with dir_fd + O_NOFOLLOW so a component
    swapped for a symlink (or the file swapped for a FIFO/device)
    after any pathname check is refused on the descriptor actually
    read, never followed or blocked on.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    parts = [part for part in os.path.normpath(path).split(os.sep) if part]
    if not parts:
        raise ConfigFileError("config_file_unavailable", 503)
    dir_fd = os.open(os.sep, flags | getattr(os, "O_DIRECTORY", 0))
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, flags | getattr(os, "O_DIRECTORY", 0), dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = next_fd
        fd = os.open(parts[-1], flags, dir_fd=dir_fd)
    except OSError:
        raise ConfigFileError("config_file_unavailable", 503) from None
    finally:
        os.close(dir_fd)
    return fd


class ConfigFileLoader:
    """Strict host-owned JSON config file -> site-config mapping."""

    def __init__(self, path: Any, max_bytes: Any = _DEFAULT_MAX_BYTES) -> None:
        if not isinstance(path, str) or not path or not os.path.isabs(path):
            raise ConfigFileError("config_file_path_invalid", 400)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) \
                or not (1 <= max_bytes <= _HARD_MAX_BYTES):
            raise ConfigFileError("config_file_limit_invalid", 400)
        self._path = path
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._loads = 0
        self._failures = 0
        self._last_key_count: Optional[int] = None

    @classmethod
    def from_environment(cls, environ: Any = None,
                         max_bytes: Any = _DEFAULT_MAX_BYTES) -> "ConfigFileLoader":
        env = os.environ if environ is None else environ
        if not isinstance(env, Mapping):
            raise ConfigFileError("config_file_path_invalid", 400)
        return cls(env.get(_ENV_VAR), max_bytes=max_bytes)

    def load(self) -> dict:
        with self._lock:
            try:
                config = self._load_locked()
            except ConfigFileError:
                self._failures += 1
                raise
            self._loads += 1
            self._last_key_count = len(config)
            return config

    # HostMain expects a plain callable; make the loader itself one.
    __call__ = load

    def _load_locked(self) -> dict:
        if os.path.realpath(self._path) != os.path.normpath(self._path):
            raise ConfigFileError("config_file_unavailable", 503)
        fd = _open_regular_no_follow(self._path)
        try:
            st = os.fstat(fd)
            if not _stat.S_ISREG(st.st_mode):
                raise ConfigFileError("config_file_unavailable", 503)
            if st.st_size > self._max_bytes:
                raise ConfigFileError("config_file_too_large", 400)
            chunks = []
            remaining = self._max_bytes + 1
            while remaining > 0:
                chunk = os.read(fd, remaining)
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            raw = b"".join(chunks)
        except ConfigFileError:
            raise
        except OSError:
            raise ConfigFileError("config_file_unavailable", 503) from None
        finally:
            os.close(fd)
        if len(raw) > self._max_bytes:
            raise ConfigFileError("config_file_too_large", 400)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ConfigFileError("config_file_invalid", 400) from None
        try:
            parsed = json.loads(
                text,
                object_pairs_hook=_no_duplicates,
                parse_constant=_reject_constant,
                parse_float=_finite_float,
            )
        except ConfigFileError:
            raise
        except (ValueError, RecursionError):
            raise ConfigFileError("config_file_invalid", 400) from None
        if not isinstance(parsed, dict):
            raise ConfigFileError("config_file_invalid", 400)
        for key in parsed:
            if not isinstance(key, str) or not key.startswith(_KEY_PREFIX) \
                    or len(key) == len(_KEY_PREFIX):
                raise ConfigFileError("config_file_keys_invalid", 400)
        try:
            return copy.deepcopy(parsed)
        except RecursionError:
            raise ConfigFileError("config_file_invalid", 400) from None

    def status(self) -> dict:
        with self._lock:
            return {
                "loads": self._loads,
                "failures": self._failures,
                "last_key_count": self._last_key_count,
                "max_bytes": self._max_bytes,
                "human_acceptance_required": True,
            }
