# ADR 0002: Recording identity and clips

Status: proposed (gate), 2026-11-27

* A **clip** is one moment of the camera rig: `<participant>/<date>/T<HHMMSS>`, with one file per camera.
  ID = uuid5(`clip:<clip_key>`).
* A **recording** is the unit users browse and annotate:
  * `trip` — one telemetry trip of the participant's linked device, with every clip that starts inside
    `[trip_start − 300 s, trip_end + 60 s]` (ADR 0005). ID = uuid5(`trip:<callname>:<trip_id>`).
  * `video_session` — consecutive unmatched clips (gap ≤ 300 s); case D. ID = uuid5 of its first clip key.
* IDs are deterministic so re-ingest rebuilds derived tables without breaking references held by
  OpenDriveAnnotate.
* Camera from channel through the per-participant `camera_map` (default 0 = driver, 1 = road).
