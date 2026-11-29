"""Idempotent ingest of a subset manifest (BUILD-SPEC Phase 3).

hash -> probe -> parse trips -> associate -> statuses -> recordings -> findings.

* Source files are only ever opened read-only (``StorageAdapter``); a before/after fingerprint is stored.
* A file whose path, size and mtime are unchanged keeps its cached hash/probe (re-runs are cheap).
* Recording and clip IDs are deterministic (uuid5 of their natural key), so the derived tables can be
  rebuilt on every run without breaking references held by OpenDriveAnnotate.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..associate import ClipTime, TripWindow, associate, case_code
from ..config import Settings
from ..db.models import (
    Clip,
    DeviceLink,
    Finding,
    IngestRun,
    Recording,
    SourceFile,
    TelemetryStream,
    VideoAsset,
    stable_id,
)
from ..integrity import fingerprint, sha256_file
from ..layout import ClipName, parse_clip
from ..parsers import trip_parquet
from ..probe import probe_video
from ..storage import LocalReadOnlyStorage, StorageAdapter
from ..subset import Subset

Log = Callable[[str], None]


@dataclass
class _FileWork:
    name: ClipName
    camera: str
    rel_path: str
    source: SourceFile | None = None


@dataclass
class _Findings:
    rows: list[dict] = field(default_factory=list)

    def add(self, severity: str, code: str, **kw) -> None:
        detail = kw.pop("detail", {})
        self.rows.append({"severity": severity, "code": code, "detail": detail, **kw})


def _local_to_utc(local: dt.datetime | None, tz: ZoneInfo) -> dt.datetime | None:
    if local is None:
        return None
    try:
        return local.replace(tzinfo=tz).astimezone(dt.timezone.utc)
    except Exception:
        return None


def _utc(x: dt.datetime | None) -> dt.datetime | None:
    if x is None:
        return None
    return x.replace(tzinfo=dt.timezone.utc) if x.tzinfo is None else x.astimezone(dt.timezone.utc)


def _sf_id(uri: str) -> str:
    return stable_id("source_file", uri)


def run_ingest(
    settings: Settings,
    subset: Subset,
    session: Session,
    storage: StorageAdapter | None = None,
    *,
    hash_files: bool = True,
    workers: int = 4,
    dry_run: bool = False,
    log: Log = print,
) -> IngestRun:
    if storage is None:
        if not settings.video_root:
            raise ValueError("ODDB_VIDEO_ROOT is not set")
        storage = LocalReadOnlyStorage(settings.video_root)
    tz = ZoneInfo(settings.device_timezone)
    time_basis = f"device_clock_as_{settings.device_timezone}"
    findings = _Findings()
    stats: Counter = Counter()

    run = IngestRun(mode="dry_run" if dry_run else "ingest", subset_name=subset.name)
    session.add(run)
    session.flush()

    # ---- 1. enumerate files --------------------------------------------------------------------
    work: list[_FileWork] = []
    for drv in subset.drivers:
        for day in drv.days:
            rel_dir = f"{drv.driver}/Video/{day}"
            entries = list(storage.list(rel_dir))
            if not entries:
                findings.add("warn", "MISSING_DAY", detail={"driver": drv.driver, "day": day})
                continue
            for rel in entries:
                if rel.endswith("/"):
                    continue
                fname = rel.rsplit("/", 1)[-1]
                name = parse_clip(drv.driver, day, fname)
                if name is None:
                    stats["files_unrecognised"] += 1
                    findings.add("info", "UNRECOGNISED_FILE", detail={"rel_path": rel})
                    continue
                camera = drv.camera_map.get(name.channel)
                if camera is None:
                    stats["files_ignored_channel"] += 1
                    continue
                work.append(_FileWork(name=name, camera=camera, rel_path=name.rel_path))
    stats["files_selected"] = len(work)
    log(f"selected {len(work)} video files from {sum(len(d.days) for d in subset.drivers)} driver-days")

    rel_paths = [w.rel_path for w in work]
    run.integrity_before = fingerprint(storage, rel_paths)

    # ---- 2. stat / hash / probe (cached) -------------------------------------------------------
    existing = {
        s.storage_uri: s
        for s in session.scalars(select(SourceFile).where(SourceFile.kind == "video")).all()
    }

    def _process_once(w: _FileWork) -> tuple[_FileWork, dict]:
        uri = storage.uri(w.rel_path)
        st = storage.stat(w.rel_path)
        prev = existing.get(uri)
        unchanged = prev is not None and prev.size_bytes == st.size and abs(prev.mtime - st.mtime) < 1e-3
        if unchanged and prev.probe_json is not None and (prev.sha256 or not hash_files):
            return w, {"cached": True}
        out: dict = {"uri": uri, "size": st.size, "mtime": st.mtime}
        if st.size < settings.min_video_bytes:
            out.update(readable=False, error=f"stub file ({st.size} bytes)", probe={"stub": True, "size": st.size})
        else:
            meta = probe_video(storage.local_path(w.rel_path), ffprobe=settings.ffprobe)
            if not meta.readable and "Invalid argument" in (meta.error or ""):
                raise OSError(22, f"ffprobe I/O error: {meta.error}")  # transient share error -> retry
            # an unreadable probe is not cached (probe=None) so the next run retries it
            out.update(readable=meta.readable, error=meta.error, probe=meta.to_json() if meta.readable else None)
        if hash_files:
            out["sha256"] = sha256_file(storage, w.rel_path)
        return w, out

    def process(w: _FileWork) -> tuple[_FileWork, dict]:
        """Network shares fail transiently (seen: EINVAL on SMB); retry, then record instead of aborting."""
        last: Exception | None = None
        for attempt in range(3):
            try:
                return _process_once(w)
            except OSError as e:
                last = e
                time.sleep(2 * (attempt + 1))
        try:
            st = storage.stat(w.rel_path)
            size, mtime = st.size, st.mtime
        except OSError:
            size, mtime = 0, 0.0
        return w, {"uri": storage.uri(w.rel_path), "size": size, "mtime": mtime, "readable": False,
                   "error": f"read error after 3 attempts: {last}"[:500], "probe": None}

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for w, res in ex.map(process, work):
            done += 1
            uri = storage.uri(w.rel_path)
            if res.get("cached"):
                stats["files_cached"] += 1
                w.source = existing[uri]
            else:
                stats["files_probed"] += 1
                sf = existing.get(uri) or SourceFile(
                    id=_sf_id(uri), storage_uri=uri, rel_path=w.rel_path, kind="video", first_seen_run=run.id
                )
                sf.size_bytes, sf.mtime = res["size"], res["mtime"]
                sf.readable, sf.error, sf.probe_json = res["readable"], res["error"], res["probe"]
                sf.sha256 = res.get("sha256", sf.sha256)
                sf.last_verified_at = dt.datetime.now(dt.timezone.utc)
                if uri not in existing:
                    session.add(sf)
                    existing[uri] = sf
                w.source = sf
            if done % 5 == 0 or done == len(work):
                log(f"  files {done}/{len(work)}")
            if not dry_run and done % 25 == 0:
                session.commit()  # keep finished probes/hashes if a later step fails
    session.flush()

    # ---- 3. clips ------------------------------------------------------------------------------
    by_clip: dict[str, list[_FileWork]] = defaultdict(list)
    for w in work:
        by_clip[w.name.clip_key].append(w)

    clip_rows: dict[str, dict] = {}
    for key, files in by_clip.items():
        name = files[0].name
        sub = subset.driver(name.driver)
        assert sub is not None
        readable = [f for f in files if f.source and f.source.readable]
        for f in files:
            if f.source and not f.source.readable:
                err = f.source.error or ""
                code = ("STUB_FILE" if err.startswith("stub") else
                        "READ_ERROR" if err.startswith("read error") else "UNREADABLE")
                findings.add("warn", code, source_file_id=f.source.id,
                             detail={"rel_path": f.rel_path, "error": f.source.error})
            elif f.source and f.source.probe_json:
                p = f.source.probe_json
                if p.get("trailing_bad_packets"):
                    stats["files_trailing_bad_timestamps"] += 1
                hd, d = p.get("header_duration_s"), p.get("duration_s")
                if hd and d and abs(hd - d) > 5:
                    stats["files_header_duration_wrong"] += 1
        expected = set(sub.camera_map.values())
        cams = {f.camera for f in readable}
        if cams and cams != expected:
            findings.add("warn", "MISSING_CAMERA", clip_id=stable_id("clip", key),
                         detail={"clip_key": key, "present": sorted(cams), "expected": sorted(expected)})
        if not readable:
            stats["clips_unusable"] += 1
            continue
        plausible = name.date_plausible()
        if not plausible:
            findings.add("warn", "IMPLAUSIBLE_DATE", clip_id=stable_id("clip", key),
                         detail={"clip_key": key, "started_at_raw": name.started_at_raw})
        start = _local_to_utc(name.local_datetime(), tz) if plausible else None
        durations = [f.source.probe_json.get("duration_s") for f in readable if f.source.probe_json]
        durations = [d for d in durations if d]
        clip_rows[key] = {
            "name": name,
            "files": readable,
            "start": start,
            "duration": max(durations) if durations else None,
            "plausible": plausible,
        }
    stats["clips"] = len(clip_rows)

    # ---- 4. telemetry --------------------------------------------------------------------------
    trips_by_driver: dict[str, list] = {}
    tel_source: SourceFile | None = None
    linked = [d for d in subset.drivers if d.device_callname]
    if linked and settings.telemetry_root:
        days = sorted({day for d in linked for day in d.days})
        t0 = dt.datetime.fromisoformat(days[0]) - dt.timedelta(days=1)
        t1 = dt.datetime.fromisoformat(days[-1]) + dt.timedelta(days=2)
        trips = trip_parquet.read_trips(
            Path(settings.telemetry_root), [d.device_callname for d in linked], t0, t1,
            keep_street_address=settings.keep_street_address,
        )
        tel_path = Path(settings.telemetry_root) / (trips[0].source_file if trips else trip_parquet.ALL_SENSORS)
        if tel_path.exists():
            st = tel_path.stat()
            uri = "file://" + tel_path.as_posix()
            tel_source = session.get(SourceFile, _sf_id(uri)) or SourceFile(
                id=_sf_id(uri), storage_uri=uri, rel_path=tel_path.name, kind="telemetry", first_seen_run=run.id
            )
            tel_source.size_bytes, tel_source.mtime, tel_source.readable = st.st_size, st.st_mtime, True
            if tel_source.sha256 is None and hash_files:
                tel_source.sha256 = hashlib.sha256(tel_path.read_bytes()).hexdigest()
            session.merge(tel_source)
        for d in linked:
            days_set = set(d.days)
            mine = []
            for t in trips:
                if t.callname != d.device_callname or t.start_utc is None or t.end_utc is None:
                    continue
                if _utc(t.start_utc).astimezone(tz).date().isoformat() in days_set:
                    mine.append(t)
            trips_by_driver[d.driver] = mine
    elif linked:
        findings.add("warn", "TELEMETRY_ROOT_UNSET", detail={"drivers": [d.driver for d in linked]})

    # ---- 5. rebuild derived rows for these drivers ---------------------------------------------
    drivers = [d.driver for d in subset.drivers]
    if not dry_run:
        old_clip_ids = select(Clip.id).where(Clip.participant_ref.in_(drivers))
        old_rec_ids = select(Recording.id).where(Recording.participant_ref.in_(drivers))
        session.execute(delete(VideoAsset).where(VideoAsset.clip_id.in_(old_clip_ids)))
        session.execute(delete(Clip).where(Clip.participant_ref.in_(drivers)))
        session.execute(delete(TelemetryStream).where(TelemetryStream.recording_id.in_(old_rec_ids)))
        session.execute(delete(Recording).where(Recording.participant_ref.in_(drivers)))
        session.execute(delete(DeviceLink).where(DeviceLink.driver_ref.in_(drivers)))
        session.flush()

    case_counts: Counter = Counter()

    def make_clip(key: str, rec_id: str | None, rec_start: dt.datetime | None, status: str) -> Clip:
        row = clip_rows[key]
        name: ClipName = row["name"]
        clip = Clip(
            id=stable_id("clip", key), clip_key=key, recording_id=rec_id, participant_ref=name.driver,
            date_raw=name.date, started_at_raw=name.started_at_raw, started_at=row["start"],
            time_basis=time_basis if row["start"] else None, date_plausible=row["plausible"],
            duration_s=row["duration"], match_status=status,
            offset_s=(row["start"] - rec_start).total_seconds() if (row["start"] and rec_start) else None,
            cameras=sorted({f.camera for f in row["files"]}),
        )
        for f in row["files"]:
            p = f.source.probe_json or {}
            clip.assets.append(VideoAsset(
                id=stable_id("video_asset", f.source.storage_uri), source_file_id=f.source.id,
                camera=f.camera, channel=f.name.channel, container=p.get("container"), codec=p.get("codec"),
                width=p.get("width"), height=p.get("height"), fps=p.get("fps"), duration_s=p.get("duration_s"),
                header_duration_s=p.get("header_duration_s"),
                trailing_bad_packets=p.get("trailing_bad_packets"), readable=True,
            ))
        return clip

    for d in subset.drivers:
        keys = [k for k, r in clip_rows.items() if r["name"].driver == d.driver]
        times = [ClipTime(k, clip_rows[k]["start"], clip_rows[k]["duration"]) for k in keys]
        trips = trips_by_driver.get(d.driver, [])
        windows = [TripWindow(t.trip_id, _utc(t.start_utc), _utc(t.end_utc)) for t in trips]
        assoc = associate(times, windows, settings.match_slop_before_s, settings.match_slop_after_s,
                          settings.video_session_gap_s)
        if d.device_callname:
            session.add(DeviceLink(driver_ref=d.driver, device_callname=d.device_callname,
                                   method=d.link_method, evidence=d.link_evidence, subset_name=subset.name))
        else:
            findings.add("info", "NO_DEVICE_LINK", detail={"driver": d.driver})

        trip_by_id = {t.trip_id: t for t in trips}
        for trip_id, ckeys in assoc.matched.items():
            t = trip_by_id[trip_id]
            rec_id = stable_id("trip", f"{t.callname}:{t.trip_id}")
            start, end = _utc(t.start_utc), _utc(t.end_utc)
            gps = "summary_only" if t.has_points else "not_found"
            obd = "summary_only" if t.has_obd else "not_found"
            imu = "summary_only" if t.has_imu else "not_found"
            pts = [p for p in (t.start_point, t.end_point) if p]
            rec = Recording(
                id=rec_id, external_key=f"trip:{t.callname}:{t.trip_id}", kind="trip",
                participant_ref=d.driver, device_callname=t.callname, trip_id=t.trip_id,
                subset_name=subset.name, started_at_raw=t.start_utc.isoformat() if t.start_utc else None,
                started_at=start, ended_at=end, time_basis="telemetry_utc",
                local_date=start.astimezone(tz).date().isoformat(),
                duration_s=(t.duration_min * 60) if t.duration_min is not None else None,
                distance_mi=t.distance_mi, gps_status=gps, obd_status=obd, imu_status=imu,
                case_code=case_code(gps, obd),
                start_lat=t.start_point[0] if t.start_point else None,
                start_lon=t.start_point[1] if t.start_point else None,
                end_lat=t.end_point[0] if t.end_point else None,
                end_lon=t.end_point[1] if t.end_point else None,
                min_lat=min(p[0] for p in pts) if pts else None, max_lat=max(p[0] for p in pts) if pts else None,
                min_lon=min(p[1] for p in pts) if pts else None, max_lon=max(p[1] for p in pts) if pts else None,
                places=t.places,
            )
            if not dry_run:
                session.add(rec)
            clips = [make_clip(k, rec_id, start, "matched") for k in ckeys]
            rec.clip_count = len(clips)
            rec.video_s = round(sum(c.duration_s or 0 for c in clips), 3)
            first = min((c.started_at for c in clips if c.started_at), default=None)
            stream = TelemetryStream(
                id=stable_id("stream", rec.external_key), recording_id=rec_id,
                source_file_id=tel_source.id if tel_source else None, kind="trip_summary",
                origin="separate_file", parser=trip_parquet.PARSER_NAME,
                parser_version=trip_parquet.PARSER_VERSION, fields=trip_parquet.sensor_fields(),
                sample_count=1, time_basis="utc (telemetry export)",
                offset_to_video_s=(first - start).total_seconds() if first else None,
                alignment_method="clip_start_within_trip_window",
                summary={
                    "trip_id": t.trip_id, "device_callname": t.callname, "start_utc": str(start),
                    "end_utc": str(end), "duration_min": t.duration_min, "distance_mi": t.distance_mi,
                    "excluded": t.excluded, "exclusion_flags": t.exclusion_flags, "sensors": t.sensors,
                    "source": t.source_file,
                },
            )
            if t.excluded:
                findings.add("info", "TRIP_EXCLUDED_BY_SOURCE", recording_id=rec_id,
                             detail={"trip_id": t.trip_id, "flags": t.exclusion_flags})
            if not dry_run:
                session.add_all(clips + [stream])
            case_counts[rec.case_code] += 1

        for trip_id in assoc.orphan_trips:
            t = trip_by_id[trip_id]
            findings.add("info", "ORPHAN_TELEMETRY",
                         detail={"trip_id": trip_id, "device_callname": t.callname,
                                 "driver": d.driver, "start_utc": str(_utc(t.start_utc))})
        for ckey, trip_ids in assoc.ambiguous.items():
            findings.add("warn", "AMBIGUOUS_MATCH", clip_id=stable_id("clip", ckey),
                         detail={"clip_key": ckey, "trip_ids": trip_ids})
            if not dry_run:
                session.add(make_clip(ckey, None, None, "ambiguous"))
        for group in assoc.sessions + ([assoc.untimed] if assoc.untimed else []):
            first = clip_rows[group[0]]
            rec_key = f"video:{d.driver}:{group[0].split('/', 1)[1]}"
            rec_id = stable_id("session", rec_key)
            start = first["start"]
            last = clip_rows[group[-1]]
            end = (last["start"] + dt.timedelta(seconds=last["duration"] or 0)) if last["start"] else None
            status = "no_telemetry"
            rec = Recording(
                id=rec_id, external_key=rec_key, kind="video_session", participant_ref=d.driver,
                device_callname=d.device_callname, subset_name=subset.name,
                started_at_raw=first["name"].started_at_raw, started_at=start, ended_at=end,
                time_basis=time_basis if start else None, local_date=first["name"].date,
                duration_s=(end - start).total_seconds() if (start and end) else None,
                gps_status=status, obd_status=status, imu_status=status, case_code="D",
            )
            clips = [make_clip(k, rec_id, start, "unmatched") for k in group]
            rec.clip_count = len(clips)
            rec.video_s = round(sum(c.duration_s or 0 for c in clips), 3)
            if not dry_run:
                session.add(rec)
                session.add_all(clips)
            case_counts["D"] += 1
        stats["orphan_trips"] += len(assoc.orphan_trips)
        stats["ambiguous_clips"] += len(assoc.ambiguous)
        stats["trips_in_window"] += len(trips)

    if stats["files_trailing_bad_timestamps"]:
        findings.add("info", "TRAILING_BAD_TIMESTAMPS",
                     detail={"files": stats["files_trailing_bad_timestamps"],
                             "note": "last packets jump forward; valid timeline used for duration and remux"})
    if stats["files_header_duration_wrong"]:
        findings.add("info", "HEADER_DURATION_WRONG", detail={"files": stats["files_header_duration_wrong"]})

    # ---- 6. findings, integrity ---------------------------------------------------------------
    for f in findings.rows:
        session.add(Finding(run_id=run.id, **f))
    stats["findings"] = len(findings.rows)
    stats.update({f"case_{k}": v for k, v in case_counts.items()})
    run.integrity_after = fingerprint(storage, rel_paths)
    run.ok = run.integrity_before == run.integrity_after
    run.stats = dict(stats)
    run.finished_at = dt.datetime.now(dt.timezone.utc)
    if dry_run:
        session.rollback()
        return run
    session.commit()
    log(f"done: {dict(stats)}  integrity_ok={run.ok}")
    return run


def verify(session: Session, storage: StorageAdapter, log: Log = print) -> dict:
    """Re-hash originals and compare with the stored sha256 (``opendrivedb verify``)."""
    out = Counter()
    for sf in session.scalars(select(SourceFile).where(SourceFile.kind == "video")).all():
        if not sf.sha256:
            out["no_hash"] += 1
            continue
        try:
            now = sha256_file(storage, sf.rel_path)
        except FileNotFoundError:
            out["missing"] += 1
            log(f"MISSING {sf.rel_path}")
            continue
        if now == sf.sha256:
            out["ok"] += 1
            sf.last_verified_at = dt.datetime.now(dt.timezone.utc)
        else:
            out["drift"] += 1
            log(f"DRIFT {sf.rel_path}")
    session.commit()
    return dict(out)
