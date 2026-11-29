"""Parser for the in-vehicle *trip-level* telemetry export (Phase 1, Docs/decisions/0003-telemetry-source.md).

Source files (one row per trip):
  * ``valid_trip_master.parquet``             trip identity, device, start/end, duration, distance, exclusions
  * ``in_vehicle_trip_level_all_sensors.parquet``  the master columns + per-sensor summary stats
  * ``trip_sensor_*.parquet``                 one sensor family each (same stats; used as a fallback)

Rules applied:
  * Only per-trip *summaries* exist; there are no GPS traces or OBD time series. Statuses therefore use
    ``summary_only`` rather than ``present``.
  * A sensor family with no observations for a trip is ``None`` (missing), never 0.
  * Street, house number and ZIP are dropped unless ``keep_street_address`` is set (they locate homes).
  * Units are not documented in the export; they are stored as ``unit_raw=None`` ("as recorded").
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow.parquet as pq

PARSER_NAME = "trip_parquet"
PARSER_VERSION = "1"

MASTER = "valid_trip_master.parquet"
ALL_SENSORS = "in_vehicle_trip_level_all_sensors.parquet"

IDENTITY_COLS = [
    "trip_id", "device_id", "callname", "trip_start_utc", "trip_end_utc", "trip_duration_minutes",
    "trip_distance_miles", "trip_date", "exclude_trip",
]
EXCLUDE_COLS = [
    "exclude_invalid_time", "exclude_missing_distance", "exclude_missing_duration", "exclude_distance_short",
    "exclude_distance_long", "exclude_duration_short", "exclude_duration_long",
]
COARSE_PLACE_COLS = ["start_city", "start_county", "start_state", "end_city", "end_county", "end_state"]
STREET_COLS = [
    "start_street", "start_house_number", "start_street_type", "start_zip",
    "end_street", "end_house_number", "end_street_type", "end_zip",
]
POINT_COLS = ["start_lat_snapped", "start_lon_snapped", "end_lat_snapped", "end_lon_snapped",
              "start_lat", "start_lon", "end_lat", "end_lon"]

# sensor family -> (obs column, [metric prefixes]); stat suffixes are _n/_mean/_median/_sd/_min/_max
SENSORS: dict[str, tuple[str, list[str]]] = {
    "rpm": ("rpm_observations", ["rpm"]),
    "engine_load": ("engine_load_observations", ["engine_load"]),
    "fuel_level": ("fuel_level_observations", ["fuel_level"]),
    "coolant_temp": ("coolant_temp_observations", ["coolant_temp"]),
    "intake_temp": ("intake_temp_observations", ["intake_temp"]),
    "ambient_temp": ("ambient_temp_observations", ["ambient_temp"]),
    "battery": ("battery_observations", ["battery_voltage", "battery_level"]),
    "imu": ("acc_gyro_acc_xyz_n_observations",
            ["accel_x", "accel_y", "accel_z", "gyro_x", "gyro_y", "gyro_z", "accel_magnitude"]),
}
OBD_FAMILIES = ["rpm", "engine_load", "fuel_level", "coolant_temp", "intake_temp", "ambient_temp", "battery"]
STATS = ["n", "mean", "median", "sd", "min", "max"]


def _clean(x):
    if x is None:
        return None
    if isinstance(x, float) and math.isnan(x):
        return None
    if hasattr(x, "to_pydatetime"):
        x = x.to_pydatetime()
    if isinstance(x, dt.datetime):
        return x.replace(tzinfo=dt.timezone.utc) if x.tzinfo is None else x
    if hasattr(x, "item"):
        return x.item()
    return x


@dataclass
class TripRecord:
    trip_id: int
    device_id: str | None
    callname: str | None
    start_utc: dt.datetime | None
    end_utc: dt.datetime | None
    duration_min: float | None
    distance_mi: float | None
    excluded: bool | None
    exclusion_flags: dict
    start_point: tuple[float, float] | None   # (lat, lon)
    end_point: tuple[float, float] | None
    places: dict                              # coarse place names (+ street if enabled)
    sensors: dict                             # family -> {metric: {stat: value}} or None if absent
    source_file: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def has_points(self) -> bool:
        return self.start_point is not None or self.end_point is not None

    @property
    def has_obd(self) -> bool:
        return any(self.sensors.get(f) for f in OBD_FAMILIES)

    @property
    def has_imu(self) -> bool:
        return bool(self.sensors.get("imu"))


def _point(row: dict, prefix: str) -> tuple[float, float] | None:
    for lat_c, lon_c in ((f"{prefix}_lat_snapped", f"{prefix}_lon_snapped"), (f"{prefix}_lat", f"{prefix}_lon")):
        lat, lon = _clean(row.get(lat_c)), _clean(row.get(lon_c))
        if lat is not None and lon is not None and not (lat == 0 and lon == 0):
            return (float(lat), float(lon))
    return None


def _sensors(row: dict) -> dict:
    out: dict = {}
    for fam, (obs_col, metrics) in SENSORS.items():
        fam_out = {}
        for m in metrics:
            stats = {s: _clean(row.get(f"{m}_{s}")) for s in STATS}
            if stats["n"] not in (None, 0):
                fam_out[m] = stats
        if fam_out:
            fam_out["_observations"] = _clean(row.get(obs_col))
            out[fam] = fam_out
        else:
            out[fam] = None
    return out


def read_trips(
    telemetry_root: Path,
    callnames: list[str] | None = None,
    start_utc: dt.datetime | None = None,
    end_utc: dt.datetime | None = None,
    keep_street_address: bool = False,
) -> list[TripRecord]:
    root = Path(telemetry_root)
    path = root / ALL_SENSORS
    if not path.exists():
        path = root / MASTER
    pf = pq.ParquetFile(path)
    available = set(pf.schema_arrow.names)
    wanted = IDENTITY_COLS + EXCLUDE_COLS + COARSE_PLACE_COLS + POINT_COLS
    if keep_street_address:
        wanted += STREET_COLS
    for _fam, (obs, metrics) in SENSORS.items():
        wanted.append(obs)
        wanted += [f"{m}_{s}" for m in metrics for s in STATS]
    cols = [c for c in dict.fromkeys(wanted) if c in available]

    filters = []
    if callnames:
        filters.append(("callname", "in", list(callnames)))
    table = pq.read_table(path, columns=cols, filters=filters or None)
    df = table.to_pandas()
    if start_utc is not None:
        df = df[df["trip_end_utc"] >= start_utc.replace(tzinfo=None)]
    if end_utc is not None:
        df = df[df["trip_start_utc"] <= end_utc.replace(tzinfo=None)]

    trips: list[TripRecord] = []
    for row in df.to_dict("records"):
        places = {c: _clean(row.get(c)) for c in COARSE_PLACE_COLS if c in row}
        if keep_street_address:
            places.update({c: _clean(row.get(c)) for c in STREET_COLS if c in row})
        excl = _clean(row.get("exclude_trip"))
        trips.append(
            TripRecord(
                trip_id=int(row["trip_id"]),
                device_id=_clean(row.get("device_id")),
                callname=_clean(row.get("callname")),
                start_utc=_clean(row.get("trip_start_utc")),
                end_utc=_clean(row.get("trip_end_utc")),
                duration_min=_clean(row.get("trip_duration_minutes")),
                distance_mi=_clean(row.get("trip_distance_miles")),
                excluded=None if excl is None else bool(excl),
                exclusion_flags={c: _clean(row.get(c)) for c in EXCLUDE_COLS if c in row},
                start_point=_point(row, "start"),
                end_point=_point(row, "end"),
                places=places,
                sensors=_sensors(row),
                source_file=path.name,
            )
        )
    return trips


def sensor_fields() -> list[dict]:
    """Field catalogue stored on telemetry_stream.fields."""
    out = []
    for fam, (_obs, metrics) in SENSORS.items():
        for m in metrics:
            out.append({"family": fam, "name": m, "stats": STATS, "unit_raw": None, "unit_norm": None})
    return out
