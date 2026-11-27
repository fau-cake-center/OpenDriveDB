"""Read-only access to the official collection (BUILD-SPEC §2 rules 1-2)."""
from __future__ import annotations

import os
import stat as _stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Protocol


class ReadOnlyViolation(PermissionError):
    """Raised for any attempt to write through a storage adapter."""


@dataclass(frozen=True)
class FileStat:
    rel_path: str
    size: int
    mtime: float


class StorageAdapter(Protocol):
    uri_prefix: str

    def open(self, rel_path: str, mode: str = "rb") -> BinaryIO: ...
    def stat(self, rel_path: str) -> FileStat: ...
    def list(self, rel_dir: str = "") -> Iterator[str]: ...
    def exists(self, rel_path: str) -> bool: ...
    def local_path(self, rel_path: str) -> Path: ...
    def uri(self, rel_path: str) -> str: ...


class LocalReadOnlyStorage:
    """Local / SMB / NFS mount. Every method is read-only; write modes raise ``ReadOnlyViolation``.

    ``local_path`` is exposed only so external read-only tools (ffprobe/ffmpeg ``-i``) can open files.
    """

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.uri_prefix = "file://" + self.root.as_posix().rstrip("/") + "/"

    # -- helpers ---------------------------------------------------------------------------------
    def _resolve(self, rel_path: str) -> Path:
        rel = PurePosixPath(rel_path.replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError(f"path escapes storage root: {rel_path!r}")
        return self.root.joinpath(*rel.parts)

    # -- interface -------------------------------------------------------------------------------
    def open(self, rel_path: str, mode: str = "rb") -> BinaryIO:
        if mode not in ("rb", "r"):
            raise ReadOnlyViolation(f"storage is read-only; refused mode {mode!r}")
        fd = os.open(self._resolve(rel_path), os.O_RDONLY | getattr(os, "O_BINARY", 0))
        return os.fdopen(fd, "rb")

    def stat(self, rel_path: str) -> FileStat:
        st = os.stat(self._resolve(rel_path))
        return FileStat(rel_path=rel_path, size=st.st_size, mtime=st.st_mtime)

    def list(self, rel_dir: str = "") -> Iterator[str]:
        base = self._resolve(rel_dir) if rel_dir else self.root
        if not base.is_dir():
            return
        for entry in sorted(os.scandir(base), key=lambda e: e.name):
            rel = f"{rel_dir.rstrip('/')}/{entry.name}" if rel_dir else entry.name
            yield rel + ("/" if entry.is_dir() else "")

    def exists(self, rel_path: str) -> bool:
        return self._resolve(rel_path).exists()

    def local_path(self, rel_path: str) -> Path:
        return self._resolve(rel_path)

    def uri(self, rel_path: str) -> str:
        return self.uri_prefix + rel_path

    # -- explicit refusals so mistakes fail loudly ----------------------------------------------
    def write(self, *a, **k):  # noqa: D401
        raise ReadOnlyViolation("storage is read-only")

    remove = rename = mkdir = write


def is_writable_mode(st_mode: int) -> bool:
    return bool(st_mode & (_stat.S_IWUSR | _stat.S_IWGRP | _stat.S_IWOTH))
