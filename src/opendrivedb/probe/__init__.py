"""ffprobe wrapper (read-only: ffprobe only opens its input).

Phase 1 finding: the ASF *header* duration is unreliable and the last few packets of a clip often carry a
corrupt timestamp (e.g. 97.9 s -> 12430.8 s). The usable duration is therefore taken from the packet
timeline up to the first backwards/huge jump, and the count of trailing bad packets is recorded.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path

PROBE_VERSION = "1"
JUMP_S = 2.0  # a forward gap larger than this between consecutive video packets ends the valid timeline


@dataclass
class VideoMetadata:
    readable: bool
    error: str | None = None
    container: str | None = None
    codec: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    duration_s: float | None = None          # valid timeline length
    header_duration_s: float | None = None   # as claimed by the container (kept for provenance)
    start_pts: float | None = None
    packets: int | None = None
    packets_valid: int | None = None
    trailing_bad_packets: int = 0
    streams: list[dict] = field(default_factory=list)
    probe_version: str = PROBE_VERSION

    def to_json(self) -> dict:
        return asdict(self)


def _run(cmd: list[str], timeout: int) -> str:
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:500] or f"exit {out.returncode}")
    return out.stdout


def valid_timeline(times: list[float]) -> tuple[float, int]:
    """Return (duration of the valid prefix, number of packets in it)."""
    if not times:
        return 0.0, 0
    n = 1
    for prev, cur in zip(times, times[1:], strict=False):
        if cur < prev or cur - prev > JUMP_S:
            break
        n += 1
    valid = times[:n]
    step = (valid[-1] - valid[0]) / (n - 1) if n > 1 else 0.0
    return round(valid[-1] - valid[0] + step, 3), n


def probe_video(path: Path, ffprobe: str = "ffprobe", timeout: int = 300) -> VideoMetadata:
    try:
        info = json.loads(
            _run(
                [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], timeout
            )
        )
    except Exception as e:  # unreadable / stub / not ASF
        return VideoMetadata(readable=False, error=str(e)[:500])

    streams = info.get("streams", [])
    fmt = info.get("format", {})
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v is None:
        return VideoMetadata(readable=False, error="no video stream", container=fmt.get("format_name"))

    try:
        txt = _run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=dts_time,pts_time",
             "-of", "csv=p=0", str(path)],
            timeout,
        )
    except Exception as e:
        return VideoMetadata(readable=False, error=f"packet scan failed: {e}"[:500])

    times: list[float] = []
    for line in txt.splitlines():
        for tok in line.split(","):
            try:
                times.append(float(tok))
                break
            except ValueError:
                continue
    duration, n_valid = valid_timeline(times)
    fps = None
    if v.get("avg_frame_rate") and v["avg_frame_rate"] != "0/0":
        fps = float(Fraction(v["avg_frame_rate"]))

    def _f(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    return VideoMetadata(
        readable=n_valid > 0,
        error=None if n_valid > 0 else "no decodable packets",
        container=fmt.get("format_name"),
        codec=v.get("codec_name"),
        width=v.get("width"),
        height=v.get("height"),
        fps=fps,
        duration_s=duration if n_valid else None,
        header_duration_s=_f(fmt.get("duration")),
        start_pts=times[0] if times else None,
        packets=len(times),
        packets_valid=n_valid,
        trailing_bad_packets=len(times) - n_valid,
        streams=[
            {k: s.get(k) for k in ("index", "codec_type", "codec_name", "width", "height", "avg_frame_rate")}
            for s in streams
        ],
    )
