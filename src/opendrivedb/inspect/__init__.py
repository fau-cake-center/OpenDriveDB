"""Phase 1 profiler: aggregate facts about the collection. Never writes raw values, coordinates or names.

Listing sources (fastest first): a pre-built inventory CSV (``driver,date,file,bytes``) or a read-only walk
of the share through the storage adapter (slow on SMB: ~1.4M files).
"""
from __future__ import annotations

import csv
import datetime as dt
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from ..layout import PLAUSIBLE_FROM, PLAUSIBLE_TO, parse_clip
from ..probe import probe_video
from ..storage import StorageAdapter


@dataclass
class Entry:
    driver: str
    date: str
    file: str
    size: int


def from_inventory(path: Path) -> Iterator[Entry]:
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            yield Entry(r["driver"], r["date"], r["file"], int(r["bytes"]))


def from_walk(storage: StorageAdapter, drivers: Iterable[str] | None = None) -> Iterator[Entry]:
    tops = [d.rstrip("/") for d in storage.list("") if d.endswith("/")]
    for drv in tops if drivers is None else list(drivers):
        for day in storage.list(f"{drv}/Video"):
            if not day.endswith("/"):
                continue
            day = day.rstrip("/").rsplit("/", 1)[-1]
            for rel in storage.list(f"{drv}/Video/{day}"):
                if rel.endswith("/"):
                    continue
                yield Entry(drv, day, rel.rsplit("/", 1)[-1], storage.stat(rel).size)


def profile_videos(entries: Iterable[Entry], min_bytes: int = 1_000_000) -> dict:
    n = Counter()
    by_ch = Counter()
    years = Counter()
    ext = Counter()
    sizes: list[int] = []
    per_driver = defaultdict(int)
    pair = defaultdict(set)
    for e in entries:
        n["files"] += 1
        n["bytes"] += e.size
        ext[Path(e.file).suffix.lower()] += 1
        per_driver[e.driver] += 1
        if e.size == 0:
            n["zero_byte"] += 1
        if e.size < min_bytes:
            n["stub"] += 1
        c = parse_clip(e.driver, e.date, e.file)
        if c is None:
            n["unrecognised_name"] += 1
            continue
        by_ch[c.channel] += 1
        years[e.date[:4]] += 1
        if not c.date_plausible():
            n["implausible_date"] += 1
        if e.size >= min_bytes:
            sizes.append(e.size)
            pair[c.clip_key].add(c.channel)
    sizes.sort()
    q = (lambda p: round(sizes[int(p * (len(sizes) - 1))] / 1e6, 1)) if sizes else (lambda p: None)
    pairs = Counter("both" if {"0", "1"} <= chs else "one" for chs in pair.values())
    counts = sorted(per_driver.values())
    return {
        "files": n["files"], "terabytes": round(n["bytes"] / 1e12, 2), "participant_folders": len(per_driver),
        "files_per_folder": {"min": counts[0] if counts else 0, "median": counts[len(counts) // 2] if counts else 0,
                             "max": counts[-1] if counts else 0},
        "extensions": dict(ext), "channels": dict(sorted(by_ch.items())),
        "zero_byte": n["zero_byte"], "stub_lt_1MB": n["stub"], "unrecognised_name": n["unrecognised_name"],
        "implausible_date": n["implausible_date"],
        "plausible_window": f"{PLAUSIBLE_FROM}..{PLAUSIBLE_TO}",
        "years": dict(sorted(years.items())),
        "size_MB_quantiles": {"p05": q(.05), "p25": q(.25), "p50": q(.5), "p75": q(.75), "p95": q(.95)},
        "clip_moments": len(pair), "moments_with_both_cameras": pairs["both"],
        "moments_one_camera_only": pairs["one"],
    }


def probe_sample(storage: StorageAdapter, entries: list[Entry], n: int, seed: int = 7,
                 ffprobe: str = "ffprobe", min_bytes: int = 1_000_000) -> dict:
    """Stratified sample: spread over folders and size quartiles."""
    rng = random.Random(seed)
    usable = [e for e in entries if e.size >= min_bytes and parse_clip(e.driver, e.date, e.file)]
    by_driver = defaultdict(list)
    for e in usable:
        by_driver[e.driver].append(e)
    pick: list[Entry] = []
    drivers = list(by_driver)
    rng.shuffle(drivers)
    while len(pick) < n and drivers:
        for d in list(drivers):
            if not by_driver[d]:
                drivers.remove(d)
                continue
            pick.append(by_driver[d].pop(rng.randrange(len(by_driver[d]))))
            if len(pick) >= n:
                break
    agg = Counter()
    codecs, res, fps, stream_layouts = Counter(), Counter(), Counter(), Counter()
    durations, header_err = [], 0
    for e in pick:
        m = probe_video(storage.local_path(f"{e.driver}/Video/{e.date}/{e.file}"), ffprobe=ffprobe)
        agg["probed"] += 1
        if not m.readable:
            agg["unreadable"] += 1
            continue
        codecs[m.codec] += 1
        res[f"{m.width}x{m.height}"] += 1
        fps[m.fps] += 1
        stream_layouts["+".join(str(s.get("codec_type")) for s in m.streams)] += 1
        if m.trailing_bad_packets:
            agg["trailing_bad_timestamps"] += 1
        if m.duration_s:
            durations.append(m.duration_s)
            if m.header_duration_s and abs(m.header_duration_s - m.duration_s) > 5:
                header_err += 1
    durations.sort()
    dq = (lambda p: round(durations[int(p * (len(durations) - 1))], 1)) if durations else (lambda p: None)
    return {
        "probed": agg["probed"], "participants_in_sample": len({e.driver for e in pick}),
        "unreadable": agg["unreadable"], "codecs": dict(codecs), "resolutions": dict(res),
        "fps": {str(k): v for k, v in fps.items()}, "stream_layouts": dict(stream_layouts),
        "trailing_bad_timestamps": agg["trailing_bad_timestamps"], "header_duration_wrong": header_err,
        "duration_s_quantiles": {"p05": dq(.05), "p50": dq(.5), "p95": dq(.95)},
    }


def profile_trips(telemetry_root: Path) -> dict:
    import pyarrow.parquet as pq

    out: dict = {"files": {}}
    for p in sorted(Path(telemetry_root).glob("*.parquet")):
        meta = pq.ParquetFile(p).metadata
        out["files"][p.name] = {"rows": meta.num_rows, "columns": meta.num_columns}
    master = Path(telemetry_root) / "in_vehicle_trip_level_all_sensors.parquet"
    if not master.exists():
        master = Path(telemetry_root) / "valid_trip_master.parquet"
    if not master.exists():
        return out
    cols = ["trip_id", "callname", "trip_start_utc", "trip_duration_minutes", "trip_distance_miles",
            "exclude_trip", "rpm_n", "engine_load_n", "fuel_level_n", "coolant_temp_n", "intake_temp_n",
            "ambient_temp_n", "battery_voltage_n", "accel_x_n", "start_lat_snapped", "end_lat_snapped"]
    have = set(pq.ParquetFile(master).schema_arrow.names)
    df = pq.read_table(master, columns=[c for c in cols if c in have]).to_pandas()
    per = df.groupby("callname").size()
    out.update({
        "trips": int(len(df)), "unique_trip_ids": int(df.trip_id.nunique()),
        "devices": int(df.callname.nunique()),
        "device_prefixes": dict(Counter(str(c)[:3] for c in df.callname.dropna().unique())),
        "date_range": [str(df.trip_start_utc.min().date()), str(df.trip_start_utc.max().date())],
        "trips_per_device": {"min": int(per.min()), "median": int(per.median()), "max": int(per.max())},
        "excluded_trips": int(df.exclude_trip.sum()) if "exclude_trip" in df else None,
        "duration_min_quantiles": {k: round(float(df.trip_duration_minutes.quantile(v)), 1)
                                   for k, v in (("p05", .05), ("p50", .5), ("p95", .95))},
        "distance_mi_quantiles": {k: round(float(df.trip_distance_miles.quantile(v)), 1)
                                  for k, v in (("p05", .05), ("p50", .5), ("p95", .95))},
        "coverage": {c[:-2]: round(float(df[c].notna().mean()), 3) for c in cols if c.endswith("_n") and c in df},
        "endpoint_coverage": round(float(df["start_lat_snapped"].notna().mean()), 3)
        if "start_lat_snapped" in df else None,
    })
    return out


def write_markdown(profile: dict, path: Path) -> None:
    v, s, t = profile.get("videos", {}), profile.get("sample", {}), profile.get("telemetry", {})
    L = [
        "# Data profile (Phase 1)", "",
        (f"Generated {profile['generated']} by `opendrivedb inspect`. Aggregate counts only: no participant IDs, "
         "coordinates, addresses, frames or raw values (BUILD-SPEC §8 Phase 1)."), "",
        "## Video", "",
        "| Measure | Value |", "|---|---|",
    ]
    for k in ("files", "terabytes", "participant_folders", "files_per_folder", "extensions", "channels",
              "clip_moments", "moments_with_both_cameras", "moments_one_camera_only", "zero_byte",
              "stub_lt_1MB", "unrecognised_name", "implausible_date", "plausible_window", "size_MB_quantiles"):
        if k in v:
            L.append(f"| {k} | {v[k]} |")
    if v.get("years"):
        L += ["", "Clips per folder year (device clock; years outside the plausible window are RTC resets):", "",
              "| Year | Files |", "|---|---|"] + [f"| {y} | {c} |" for y, c in v["years"].items()]
    if s:
        L += ["", f"## Probe sample ({s.get('probed')} files, {s.get('participants_in_sample')} folders)", "",
              "| Measure | Value |", "|---|---|"] + [f"| {k} | {val} |" for k, val in s.items()]
    if t:
        L += ["", "## Trip-level telemetry", "", "| Measure | Value |", "|---|---|"]
        L += [f"| {k} | {val} |" for k, val in t.items() if k != "files"]
        L += ["", "| File | Rows | Columns |", "|---|---|---|"]
        L += [f"| {n} | {m['rows']} | {m['columns']} |" for n, m in t.get("files", {}).items()]
    for sec in ("notes",):
        if profile.get(sec):
            L += ["", "## Notes", ""] + [f"- {x}" for x in profile[sec]]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(L) + "\n", encoding="utf-8")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
