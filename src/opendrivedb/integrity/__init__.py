"""Hashing and before/after fingerprints of the originals (BUILD-SPEC §2 rule 1)."""
from __future__ import annotations

import hashlib
from collections.abc import Iterable

from ..storage import StorageAdapter

CHUNK = 4 * 1024 * 1024


def sha256_file(storage: StorageAdapter, rel_path: str) -> str:
    h = hashlib.sha256()
    with storage.open(rel_path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(storage: StorageAdapter, rel_paths: Iterable[str]) -> str:
    """Cheap fingerprint of a file set: path, size and mtime of each file (no content read)."""
    h = hashlib.sha256()
    for p in sorted(rel_paths):
        try:
            st = storage.stat(p)
            h.update(f"{p}|{st.size}|{st.mtime:.3f}\n".encode())
        except FileNotFoundError:
            h.update(f"{p}|missing\n".encode())
    return h.hexdigest()
