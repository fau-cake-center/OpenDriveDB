"""Generate a tiny SYNTHETIC dataset with the real layout (BUILD-SPEC Phase 2). No real data involved.

    python scripts/make_synthetic_dataset.py OUT_DIR

Creates ``OUT_DIR/videos/<driver>/Video/<date>/T<HHMMSS>000<C>00.asf`` (ffmpeg testsrc, 4 s, 160x120, 15 fps,
with SYNTHETIC in the title metadata) and ``OUT_DIR/telemetry/*.parquet`` with the trip-level schema.

Scenario (participant SYN001, device SYNTMU1, local date 2024-01-10, US/Eastern = UTC-5):
  09:00:00 + 09:00:30  clips  -> trip 1 with endpoints + OBD + IMU          case A
  11:00:00             clip   -> trip 2 with endpoints, no OBD              case B
  13:00:00             clip   -> trip 3 without endpoints, OBD              case C
  15:00:00             clip   -> no trip                                    case D (video_session)
  -                           -> trip 4 has no clip                         ORPHAN_TELEMETRY
  17:00:00             clip   -> inside trips 5 and 6 (overlap)             AMBIGUOUS_MATCH
  18:00:00             ch0 is a 0-byte stub, ch1 missing                    STUB_FILE / unusable
  19:00:00             only ch1 (road)                                      MISSING_CAMERA
Participant SYN002 has no device link: its one clip becomes a case D session.
"""
from __future__ import annotations

import datetime as dt
import shutil
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

DAY = "2024-01-10"
UTC_OFF = 5  # EST


def utc(hms: str) -> dt.datetime:
    h, m, s = int(hms[:2]), int(hms[2:4]), int(hms[4:])
    return dt.datetime(2024, 1, 10, h, m, s) + dt.timedelta(hours=UTC_OFF)


def make_clip(path: Path, seconds: int = 4, ffmpeg: str = "ffmpeg") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=160x120:rate=15:duration={seconds}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15", "-metadata", "title=SYNTHETIC",
         "-f", "asf", str(path)],
        check=True, stdin=subprocess.DEVNULL,
    )


def build(out: Path, ffmpeg: str = "ffmpeg") -> Path:
    if out.exists():
        shutil.rmtree(out)
    vid = out / "videos"
    base = vid / "SYN001" / "Video" / DAY
    tmpl = None
    for hms, channels in [("090000", "01"), ("090030", "01"), ("110000", "01"), ("130000", "01"),
                          ("150000", "01"), ("170000", "01"), ("190000", "1")]:
        for ch in channels:
            p = base / f"T{hms}000{ch}00.asf"
            if tmpl is None:
                make_clip(p, ffmpeg=ffmpeg)
                tmpl = p
            else:
                shutil.copyfile(tmpl, p)
    (base / "T180000000000.asf").write_bytes(b"")          # stub
    (base / "T090000000200.asf").write_bytes(b"aux")       # ignored channel 2
    p2 = vid / "SYN002" / "Video" / DAY / "T100000000000.asf"
    p2.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(tmpl, p2)
    shutil.copyfile(tmpl, p2.with_name("T100000000100.asf"))

    trips = [
        # id, start, end, points?, obd?, imu?
        (1, "085955", "091500", True, True, True),
        (2, "105958", "111000", True, False, False),
        (3, "125950", "131000", False, True, False),
        (4, "200000", "201000", True, True, False),
        (5, "165900", "171000", True, True, False),
        (6, "165930", "171500", True, True, False),
    ]
    n = len(trips)
    none = [None] * n
    cols: dict[str, list] = {
        "trip_id": [t[0] for t in trips],
        "device_id": ["00000000-0000-0000-0000-000000000001"] * n,
        "callname": ["SYNTMU1"] * n,
        "trip_start_utc": [utc(t[1]) for t in trips],
        "trip_end_utc": [utc(t[2]) for t in trips],
        "trip_duration_minutes": [(utc(t[2]) - utc(t[1])).total_seconds() / 60 for t in trips],
        "trip_distance_miles": [3.0 + i for i in range(n)],
        "trip_date": [dt.date(2024, 1, 10)] * n,
        "exclude_trip": [0] * n,
        "start_lat_snapped": [26.0 + i * 0.01 if t[3] else None for i, t in enumerate(trips)],
        "start_lon_snapped": [-80.0 - i * 0.01 if t[3] else None for i, t in enumerate(trips)],
        "end_lat_snapped": [26.05 + i * 0.01 if t[3] else None for i, t in enumerate(trips)],
        "end_lon_snapped": [-80.05 - i * 0.01 if t[3] else None for i, t in enumerate(trips)],
        "start_city": ["Synthville" if t[3] else None for t in trips],
        "end_city": ["Synthville" if t[3] else None for t in trips],
        "start_street": ["1 Fake St"] * n,  # must be dropped by default
        "rpm_observations": [100 if t[4] else None for t in trips],
        "rpm_n": [100 if t[4] else None for t in trips],
        "rpm_mean": [1800.0 if t[4] else None for t in trips],
        "rpm_min": [700.0 if t[4] else None for t in trips],
        "rpm_max": [3200.0 if t[4] else None for t in trips],
        "engine_load_observations": none, "engine_load_n": none,
        "acc_gyro_acc_xyz_n_observations": [500 if t[5] else None for t in trips],
        "accel_x_n": [500 if t[5] else None for t in trips],
        "accel_x_mean": [0.01 if t[5] else None for t in trips],
    }
    tel = out / "telemetry"
    tel.mkdir(parents=True, exist_ok=True)
    table = pa.table(cols)
    pq.write_table(table, tel / "in_vehicle_trip_level_all_sensors.parquet")
    master_cols = [c for c in cols if not c.startswith(("rpm", "engine", "acc_", "accel"))]
    pq.write_table(table.select(master_cols), tel / "valid_trip_master.parquet")

    (out / "subset.yaml").write_text(
        "name: synthetic\n"
        "selection: SYNTHETIC fixture\n"
        "drivers:\n"
        f"  - driver: SYN001\n    device_callname: SYNTMU1\n    link_method: synthetic\n    days: ['{DAY}']\n"
        f"  - driver: SYN002\n    days: ['{DAY}']\n",
        encoding="utf-8",
    )
    (out / "SYNTHETIC_README.txt").write_text("Generated test data. Not research data.\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "data/synthetic"))
    print("ok")
