"""Filesystem binding for the durable acceptance store (#35).

``acceptance_store_wiring.AcceptanceStore`` persists the exactly-once
human acceptance record through host-injected ``read_bytes`` /
``write_bytes_if_absent`` callables.  This module supplies those
callables backed by one host-owned file, so a deployed host no longer
needs hand-rolled storage glue: the directory comes only from host
configuration (never from a request payload), the file name is fixed,
creation is atomic write-if-absent (``O_CREAT|O_EXCL``, mode ``0600``)
with file and directory fsync, symlinks are refused on both the
directory and the record file, reads are size-capped and must see a
regular file, and a failed write removes only the partial file this
call created.  Errors are coded and generic -- no path or content
leaks -- status carries counts only, and storing acceptance still
never authorises a launch.
"""

from __future__ import annotations

import os
import stat
from typing import Callable, Mapping

__all__ = ["AcceptanceFileStoreError", "AcceptanceFileStore"]

_CONFIG_KEY = "smartstock_acceptance_file_store"
_FILE_NAME = "acceptance-record.json"
_DEFAULT_MAX_BYTES = 16384
_HARD_MAX_BYTES = 65536


class AcceptanceFileStoreError(Exception):
    """Coded, generic file-store refusal (no path/content leaks)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AcceptanceFileStore:
    """Atomic write-if-absent byte store in a host-owned directory."""

    def __init__(self, config: Mapping | None) -> None:
        cfg = config.get(_CONFIG_KEY) if isinstance(config, Mapping) else None
        if not isinstance(cfg, Mapping) or cfg.get("enabled") is not True:
            raise AcceptanceFileStoreError("acceptance_file_store_not_configured")
        if set(cfg) - {"enabled", "directory", "max_bytes"}:
            raise AcceptanceFileStoreError("acceptance_file_store_config_invalid")
        directory = cfg.get("directory")
        if (
            not isinstance(directory, str)
            or not directory
            or not os.path.isabs(directory)
            or "\x00" in directory
        ):
            raise AcceptanceFileStoreError("acceptance_file_store_config_invalid")
        max_bytes = cfg.get("max_bytes", _DEFAULT_MAX_BYTES)
        if (
            not isinstance(max_bytes, int)
            or isinstance(max_bytes, bool)
            or max_bytes < 1
            or max_bytes > _HARD_MAX_BYTES
        ):
            raise AcceptanceFileStoreError("acceptance_file_store_config_invalid")
        self._directory = directory
        self._path = os.path.join(directory, _FILE_NAME)
        self._max_bytes = max_bytes
        self._reads = 0
        self._writes_created = 0
        self._writes_refused_existing = 0

    def _check_directory(self) -> None:
        try:
            info = os.lstat(self._directory)
        except OSError:
            raise AcceptanceFileStoreError(
                "acceptance_file_store_directory_unavailable"
            ) from None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise AcceptanceFileStoreError(
                "acceptance_file_store_directory_unavailable"
            )

    def read_bytes(self) -> bytes | None:
        """Stored bytes, or ``None`` when no record exists yet."""
        self._check_directory()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self._path, flags)
        except FileNotFoundError:
            self._reads += 1
            return None
        except OSError:
            raise AcceptanceFileStoreError(
                "acceptance_file_store_read_failed"
            ) from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise AcceptanceFileStoreError("acceptance_file_store_read_failed")
            if info.st_size > self._max_bytes:
                raise AcceptanceFileStoreError("acceptance_file_store_too_large")
            chunks: list[bytes] = []
            remaining = self._max_bytes + 1
            while remaining > 0:
                chunk = os.read(fd, min(8192, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            data = b"".join(chunks)
        except AcceptanceFileStoreError:
            raise
        except OSError:
            raise AcceptanceFileStoreError(
                "acceptance_file_store_read_failed"
            ) from None
        finally:
            os.close(fd)
        if len(data) > self._max_bytes:
            raise AcceptanceFileStoreError("acceptance_file_store_too_large")
        self._reads += 1
        return data

    def write_bytes_if_absent(self, data: bytes) -> bool:
        """Create the record exactly once; ``True`` only if created."""
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise AcceptanceFileStoreError("acceptance_file_store_write_invalid")
        if len(data) > self._max_bytes:
            raise AcceptanceFileStoreError("acceptance_file_store_too_large")
        self._check_directory()
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            fd = os.open(self._path, flags, 0o600)
        except FileExistsError:
            self._writes_refused_existing += 1
            return False
        except OSError:
            raise AcceptanceFileStoreError(
                "acceptance_file_store_write_failed"
            ) from None
        try:
            view = memoryview(bytes(data))
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError("short write")
                view = view[written:]
            os.fsync(fd)
        except OSError:
            os.close(fd)
            # Remove only the partial file this call created, so a
            # later retry is not blocked by a torn record.
            try:
                os.unlink(self._path)
            except OSError:
                pass
            raise AcceptanceFileStoreError(
                "acceptance_file_store_write_failed"
            ) from None
        os.close(fd)
        # Persist the directory entry itself, best effort on hosts
        # that allow opening directories.
        try:
            dir_fd = os.open(self._directory, os.O_RDONLY)
        except OSError:
            dir_fd = None
        if dir_fd is not None:
            try:
                os.fsync(dir_fd)
            except OSError:
                pass
            finally:
                os.close(dir_fd)
        self._writes_created += 1
        return True

    def acceptance_store_callables(
        self,
    ) -> tuple[Callable[[], bytes | None], Callable[[bytes], bool]]:
        """The pair ``AcceptanceStore`` expects, bound to this file."""
        return self.read_bytes, self.write_bytes_if_absent

    def status(self) -> dict:
        """Counts only; never a path, content, or launch authority."""
        return {
            "reads": self._reads,
            "writes_created": self._writes_created,
            "writes_refused_existing": self._writes_refused_existing,
            "max_bytes": self._max_bytes,
            "launch_authorised": False,
        }
