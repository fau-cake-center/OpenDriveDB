# Phase 1 findings and gate review (2026-11-27)

🛑 **Gate:** these findings and ADRs 0002–0006 need PI review before the parsers are treated as final.
The numbers come from `Docs/data-profile.md` (generated; aggregate only) and from read-only probes of the
dev subset. No participant IDs, coordinates, addresses or frames appear in this repository.

## What the collection is

| Topic | Finding | Consequence |
|---|---|---|
| Video layout | `<participant>/Video/<YYYY-MM-DD>/T<HHMMSS>000<C>00.asf`, 257 folders, 1.38 M files, 93.8 TB | Naming rule is the recording identity source (ADR 0002) |
| Cameras | Channel 0 = driver-facing, 1 = road-facing, 2/3 auxiliary (ignored). One known participant has the two **swapped** for the whole period | Per-participant `camera_map` in the subset manifest; never infer camera from filename alone for a new participant |
| Clip length | Typically ~1.5 min (e.g. 1,473 frames at 15 fps = 98 s); H.264 Main 1280x720 15 fps, G.726 audio, plus one empty data stream | Clips are short islands; a trip has several clips with gaps |
| **Header duration** | ASF header claims e.g. 12,429 s for a 98 s clip | Never use `format.duration` |
| **Trailing timestamps** | Last ~3 video packets jump forward (97.9 s → 12,430.8 s) | Probe takes the valid timeline up to the jump; remux cuts with `-t` (ADR 0006) |
| Stubs | 23,509 files < 1 MB (249 are 0 bytes) | Flagged `STUB_FILE`, never indexed as video |
| One camera only | 29,403 clip moments have a single camera | Flagged `MISSING_CAMERA`; clip kept |
| Device clock | 9,040 files in folders dated outside 2018–2026 (1970, 2000–2004, 2013–2015, 2026–2036): RTC resets. Known from earlier work: some clocks ~12 h off | Kept, flagged `IMPLAUSIBLE_DATE`, not time-matched |
| Embedded telemetry | Stream 2 has no packets; GPS/speed exist only **burned into the frames** (OSD) | No machine-readable GPS in the video; OSD OCR is a later fallback (`origin=overlay_ocr`) |
| Telemetry | Trip-level parquet: 170,427 trips, 300 devices (`TMU###`, `SCV###`), 2021-05 → 2026-01, `exclude_trip = 0` everywhere | One row per trip: endpoints + sensor summary stats; **no GPS trace or OBD time series** (ADR 0003) |
| Sensor files | `trip_sensor_*` have more rows than the master (e.g. 206 k vs 170 k) | They include trips the master filtered; the parser uses `in_vehicle_trip_level_all_sensors` (= master + stats) |
| Coverage | rpm 99.9 %, engine load 97.6 %, fuel 80.9 %, ambient 71.5 %, IMU 76.6 %, coolant 16.2 %, intake 16.9 %; endpoints 99.8 % | Each family stored as `null` when absent, never 0 |
| Addresses | Start/end street, house number, ZIP present | **Dropped at ingest** by default (`ODDB_KEEP_STREET_ADDRESS=false`) |
| Time zones | `end_est` − `end_utc` is −4 h or −5 h (DST-aware) | Trip times are true UTC; folder times are device-local, assumed US/Eastern (ADR 0005) |
| **Participant ↔ device** | **No crosswalk exists.** Folders use participant IDs, telemetry uses device callnames | Links come from statistical time matching and are stored as evidence (`device_link.method/evidence`), ADR 0004 |

## Dev subset (`dev-subset-v1`)

Kept outside the repo (`<data_dir>/subsets/dev-subset-v1.yaml`). Selection rule (`opendrivedb subset suggest`):
three participants with the strongest statistical device links (z = 42.9, 23.3, 7.1), three days each, where
every clip has both cameras, no stub, plausible date, ≥ 2 trips, every trip has video, ≤ 40 clips/day, at most
one day per month. Result: 9 participant-days, 310 video files (155 clip moments).

## Open questions blocking "final"

1. Official participant ↔ device crosswalk (replaces statistical links; Q1).
2. Is the device clock really US/Eastern for all participants, and how to correct known offsets (Q1)?
3. Derived media approval (Q3): the dev instance remuxes MP4 copies of the subset to `<data_dir>/derived`
   (outside the repo and the official storage). Needs explicit sign-off before any wider use.
4. Do point-level GPS/OBD logs exist anywhere upstream of the trip export? If yes, a `gps_*`/`obd_*` parser
   plugs in under `parsers/` and statuses become `present`.
5. Units for OBD/IMU summary stats are undocumented in the export (stored as recorded).
