"""Video <-> trip association (Docs/decisions/0005-time-basis.md). Pure functions, no I/O.

Rule: a clip belongs to a trip when the clip *start* lies in ``[trip_start - slop_before, trip_end + slop_after]``
on the UTC timeline (clip time = device clock interpreted in the configured zone).

* exactly one trip  -> matched
* more than one     -> ambiguous: attached to nothing, AMBIGUOUS_MATCH finding (report, don't guess)
* none              -> unmatched: grouped into a video-only session (consecutive clips with gaps
                       <= ``session_gap_s``), case D
* a trip with no clip -> ORPHAN_TELEMETRY finding; no recording is created for it
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field


@dataclass
class ClipTime:
    clip_key: str
    start: dt.datetime | None   # UTC
    duration_s: float | None


@dataclass
class TripWindow:
    trip_id: int
    start: dt.datetime
    end: dt.datetime


@dataclass
class Association:
    matched: dict[int, list[str]] = field(default_factory=dict)       # trip_id -> clip_keys
    ambiguous: dict[str, list[int]] = field(default_factory=dict)     # clip_key -> trip_ids
    unmatched: list[str] = field(default_factory=list)
    untimed: list[str] = field(default_factory=list)                  # clip time unparseable
    orphan_trips: list[int] = field(default_factory=list)
    sessions: list[list[str]] = field(default_factory=list)           # groups of unmatched clips


def associate(
    clips: list[ClipTime],
    trips: list[TripWindow],
    slop_before_s: int = 300,
    slop_after_s: int = 60,
    session_gap_s: int = 300,
) -> Association:
    out = Association()
    before = dt.timedelta(seconds=slop_before_s)
    after = dt.timedelta(seconds=slop_after_s)
    for c in sorted(clips, key=lambda c: (c.start is None, c.start or dt.datetime.min, c.clip_key)):
        if c.start is None:
            out.untimed.append(c.clip_key)
            continue
        hits = [t.trip_id for t in trips if t.start - before <= c.start <= t.end + after]
        if len(hits) == 1:
            out.matched.setdefault(hits[0], []).append(c.clip_key)
        elif len(hits) > 1:
            out.ambiguous[c.clip_key] = sorted(hits)
        else:
            out.unmatched.append(c.clip_key)

    contested = {tid for tids in out.ambiguous.values() for tid in tids}
    out.orphan_trips = sorted(t.trip_id for t in trips if t.trip_id not in out.matched and t.trip_id not in contested)

    by_key = {c.clip_key: c for c in clips}
    session: list[str] = []
    last_end: dt.datetime | None = None
    for key in out.unmatched:  # already time-sorted
        c = by_key[key]
        assert c.start is not None
        if session and last_end is not None and (c.start - last_end).total_seconds() > session_gap_s:
            out.sessions.append(session)
            session = []
        session.append(key)
        last_end = c.start + dt.timedelta(seconds=c.duration_s or 0)
    if session:
        out.sessions.append(session)
    return out


def case_code(gps_status: str, obd_status: str) -> str:
    gps = gps_status in ("present", "summary_only")
    obd = obd_status in ("present", "summary_only")
    return {(True, True): "A", (True, False): "B", (False, True): "C", (False, False): "D"}[(gps, obd)]
