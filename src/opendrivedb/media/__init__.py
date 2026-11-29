"""Derived media (feature-flagged by ``ODDB_DERIVED_MEDIA``; BUILD-SPEC Q3).

Browsers cannot play ASF. The clips are already H.264, so a *remux* (no re-encode) into MP4 is enough:
fast, lossless, and it never touches the original. The valid timeline from the probe is passed as ``-t`` so
the corrupt trailing timestamps are dropped. Cabin audio (G.726) is not carried over unless enabled.
Derived files live in ``derived_dir`` (outside the repo and outside the official storage).
"""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from ..config import Settings

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class DerivedMediaDisabled(RuntimeError):
    pass


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _atomic_ffmpeg(cmd: list[str], out: Path) -> None:
    tmp = out.with_suffix(out.suffix + ".part")
    out.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(cmd + [str(tmp)], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
    if res.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(res.stderr.strip()[-500:])
    os.replace(tmp, out)


def proxy_path(settings: Settings, video_asset_id: str) -> Path:
    return settings.resolved_derived_dir() / "mp4" / video_asset_id[:2] / f"{video_asset_id}.mp4"


def thumb_path(settings: Settings, video_asset_id: str) -> Path:
    return settings.resolved_derived_dir() / "thumb" / video_asset_id[:2] / f"{video_asset_id}.jpg"


def ensure_proxy(settings: Settings, video_asset_id: str, src: Path, duration_s: float | None) -> Path:
    if not settings.derived_media:
        raise DerivedMediaDisabled("derived media is disabled (ODDB_DERIVED_MEDIA=false)")
    out = proxy_path(settings, video_asset_id)
    if out.exists():
        return out
    with _lock(str(out)):
        if out.exists():
            return out
        cmd = [settings.ffmpeg, "-v", "error", "-y", "-i", str(src), "-map", "0:v:0"]
        if settings.keep_audio:
            cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "64k"]
        else:
            cmd += ["-an"]
        cmd += ["-c:v", "copy", "-map_metadata", "-1"]
        if duration_s:
            cmd += ["-t", f"{duration_s:.3f}"]
        cmd += ["-movflags", "+faststart", "-f", "mp4"]
        _atomic_ffmpeg(cmd, out)
    return out


def ensure_thumbnail(settings: Settings, video_asset_id: str, src: Path, at_s: float = 1.0) -> Path:
    if not settings.derived_media:
        raise DerivedMediaDisabled("derived media is disabled (ODDB_DERIVED_MEDIA=false)")
    out = thumb_path(settings, video_asset_id)
    if out.exists():
        return out
    with _lock(str(out)):
        if out.exists():
            return out
        cmd = [settings.ffmpeg, "-v", "error", "-y", "-ss", f"{at_s}", "-i", str(src), "-frames:v", "1",
               "-vf", "scale=320:-2", "-q:v", "5", "-f", "image2"]
        _atomic_ffmpeg(cmd, out)
    return out
