# ADR 0005: Time basis and alignment

Status: proposed (gate), 2026-11-27

* Clip time raw = folder date + file HHMMSS (device clock). Normalised `started_at` = raw interpreted
  in `ODDB_DEVICE_TIMEZONE` (default America/New_York, DST-aware), recorded as
  `time_basis = device_clock_as_America/New_York`. Raw is always kept.
* Trip time = `trip_start_utc`/`trip_end_utc` (true UTC; verified against the EST/EDT columns).
* Association: clip start ∈ `[trip_start − 300 s, trip_end + 60 s]`; one hit = matched, several =
  `AMBIGUOUS_MATCH` (nothing attached), none = video session. Trips without clips on a selected day =
  `ORPHAN_TELEMETRY`. Clips with implausible dates are not time-matched.
* `offset_s` of a clip = clip start − recording start; `telemetry_stream.offset_to_video_s` = first clip
  start − trip start. No interpolation, no clock correction in v1.
