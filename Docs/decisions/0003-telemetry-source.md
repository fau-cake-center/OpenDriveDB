# ADR 0003: Telemetry source of truth

Status: proposed (gate), 2026-11-27

The only machine-readable telemetry is the trip-level parquet export (one row per trip). Parser
`parsers/trip_parquet.py` (v1) reads `in_vehicle_trip_level_all_sensors.parquet` (falls back to
`valid_trip_master.parquet`), filtered to the subset's device callnames.

* Statuses use `summary_only` (not `present`): endpoints and per-trip stats exist, traces do not.
* A sensor family with no observations is `null`; `n = 0` is never turned into a value.
* Street/house number/ZIP are dropped unless `ODDB_KEEP_STREET_ADDRESS=true`; coarse place names
  (city/county/state) and snapped endpoints are kept in the restricted index.
* Units are not documented: stored with `unit_raw = null` ("as recorded").
* The dashcam OSD (burned-in GPS/speed) is a later fallback parser with `origin = overlay_ocr` and a
  confidence; earlier tests read the clock well but the GPS line only ~20 % of frames with generic OCR.
