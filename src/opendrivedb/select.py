"""Choose a small, clean subset of driver-days (``opendrivedb subset suggest``).

A day qualifies when:
  * every clip moment has both cameras and no file is a stub (< min_bytes);
  * the date is inside the plausible device-clock window;
  * the linked device has >= ``min_trips`` trips that local day and *every* trip has at least one clip
    starting inside its window (so the day yields case A-C recordings and no orphan telemetry);
  * the day has between ``min_clips`` and ``max_clips`` clip moments (keeps the subset small).
Ranking prefers days whose trips have IMU, then more trips. Days are spread out (one per month at most).
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .inspect import Entry
from .layout import parse_clip


def suggest_days(
    entries: list[Entry], telemetry_root: Path, driver: str, callname: str, n_days: int = 3,
    tz: str = "America/New_York", min_bytes: int = 1_000_000, min_trips: int = 2,
    min_clips: int = 8, max_clips: int = 40, slop_s: int = 300,
) -> list[dict]:
    zone = ZoneInfo(tz)
    moments: dict[str, dict[str, dict]] = defaultdict(lambda: defaultdict(dict))
    for e in entries:
        if e.driver != driver:
            continue
        c = parse_clip(e.driver, e.date, e.file)
        if c is None or c.channel not in ("0", "1"):
            continue
        moments[e.date][c.hms][c.channel] = e.size

    import pyarrow.parquet as pq

    master = Path(telemetry_root) / "valid_trip_master.parquet"
    cols = ["trip_id", "callname", "trip_start_utc", "trip_end_utc"]
    trips = pq.read_table(master, columns=cols, filters=[("callname", "=", callname)]).to_pandas()
    sens = Path(telemetry_root) / "in_vehicle_trip_level_all_sensors.parquet"
    if sens.exists():
        imu = pq.read_table(sens, columns=["trip_id", "accel_x_n"], filters=[("callname", "=", callname)]).to_pandas()
        trips = trips.merge(imu, on="trip_id", how="left")
    else:
        trips["accel_x_n"] = np.nan
    trips["local_date"] = (trips.trip_start_utc.dt.tz_localize("UTC").dt.tz_convert(tz).dt.date.astype(str))

    out = []
    for day, ms in moments.items():
        try:
            d = dt.date.fromisoformat(day)
        except ValueError:
            continue
        c0 = parse_clip(driver, day, "T000000000000.asf")
        if c0 is None or not c0.date_plausible():
            continue
        if not (min_clips <= len(ms) <= max_clips):
            continue
        if any(set(ch) != {"0", "1"} or min(ch.values()) < min_bytes for ch in ms.values()):
            continue
        tday = trips[trips.local_date == day]
        if len(tday) < min_trips:
            continue
        starts = []
        for hms in ms:
            local = dt.datetime.combine(d, dt.time(int(hms[:2]), int(hms[2:4]), int(hms[4:])))
            starts.append(pd.Timestamp(local.replace(tzinfo=zone).astimezone(dt.timezone.utc)).tz_localize(None))
        st = pd.Series(starts)
        covered = all(((st >= s - pd.Timedelta(seconds=slop_s)) & (st <= e)).any()
                      for s, e in zip(tday.trip_start_utc, tday.trip_end_utc, strict=True))
        if not covered:
            continue
        out.append({"day": day, "clips": len(ms), "trips": int(len(tday)),
                    "imu_share": float(tday.accel_x_n.notna().mean())})
    out.sort(key=lambda r: (-r["imu_share"], -r["trips"], r["day"]))
    picked, months = [], set()
    for r in out:
        if r["day"][:7] in months:
            continue
        picked.append(r)
        months.add(r["day"][:7])
        if len(picked) >= n_days:
            break
    return sorted(picked, key=lambda r: r["day"])
