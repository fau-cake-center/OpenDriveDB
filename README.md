# OpenDriveDB

Open-source infrastructure for organising two-camera driving video (road-facing + driver-facing ASF) with
trip-level telemetry: read-only indexing, a query API, browser playback with signed URLs, and audited
dataset export. Project 1 of the FAU CAKE NSF IUCRC project *Developing Open-Source Driving Video Datasets*.
Its companion is **OpenDriveAnnotate** (separate repository), which consumes this API.

> The software is open source; the research dataset is **not**. Driver-facing video shows identifiable
> people and trip endpoints can reveal homes. No research data, participant IDs, device IDs, coordinates,
> addresses or frames belong in this repository (BUILD-SPEC §2, §11).

## Status (2026-11-27)

| Phase | State |
|---|---|
| 1 Data inspection | `opendrivedb inspect` done; findings in [Docs/phase1-findings.md](Docs/phase1-findings.md) and [Docs/data-profile.md](Docs/data-profile.md). 🛑 **Gate: ADRs 0002–0007 await PI review** |
| 2 Foundation | Package, config, read-only storage, synthetic generator, Docker/CI |
| 3 Ingest & index | Idempotent, resumable ingest of a **subset manifest**; integrity fingerprint; `verify` |
| 4 Query API | `/api/v1` recordings/filters/spatial/telemetry/findings/stats |
| 5 Streaming & access | On-demand MP4 remux (feature-flagged), signed URLs, grants, audit, export with Range resume |
| 6 Release | Pending: license (Q8), CONTRIBUTING/CITATION, release gate |

## How it works

```text
<VIDEO_ROOT>/<participant>/Video/<date>/T<HHMMSS>000<C>00.asf (read-only)    <TELEMETRY_ROOT>/*.parquet (read-only)
            │                                                                         │
            └──── subset manifest (YAML, outside repo): participants, device link, days ──┘
                                    │
              opendrivedb ingest: stat → sha256 → ffprobe (valid timeline) → trips → associate
                                    │
          SQLite (dev) / PostgreSQL:  recording ─ clip ─ video_asset(road|driver)   telemetry_stream
                                      finding  ingest_run  device_link  access_grant  access_audit
                                    │
          FastAPI /api/v1  ──►  OpenDriveAnnotate      /media/<asset>.mp4 (signed, remuxed on demand)
```

* **Recording** = one telemetry trip with every clip that starts inside its window, or a video-only
  session (case D). IDs are deterministic, so re-ingest never breaks annotation references.
* **Statuses, not zeros:** `gps_status`/`obd_status`/`imu_status` ∈ `summary_only | not_found | no_telemetry …`;
  case codes A–D ([ADR 0007](Docs/decisions/0007-status-vocabulary.md)).
* **Report, don't guess:** orphan trips, ambiguous matches, stubs, read errors, missing cameras and
  implausible dates become `finding` rows.

## Quick start (local, no Docker)

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows; use bin/activate elsewhere
pip install -e ".[dev]"                             # needs ffmpeg/ffprobe on PATH
cp .env.example .env                                # set the read-only roots and a data dir OUTSIDE the repo

# 1. profile the collection (aggregates only)
opendrivedb inspect --inventory <listing.csv> --sample 200

# 2. choose a small clean subset (participant=device:link_method:evidence)
opendrivedb subset suggest --name dev-subset-v1 --days 3 --link "<participant>=<device>:statistical_time_match:z=…"

# 3. index it, check it, serve it
opendrivedb ingest --subset <data_dir>/subsets/dev-subset-v1.yaml
opendrivedb findings
opendrivedb verify
opendrivedb access grant annotate-service --scope media:view --hours 720
opendrivedb serve                                   # http://127.0.0.1:8100/docs
```

Try everything on synthetic data first:

```bash
python scripts/make_synthetic_dataset.py data/synthetic
ODDB_VIDEO_ROOT=data/synthetic/videos ODDB_TELEMETRY_ROOT=data/synthetic/telemetry ODDB_MIN_VIDEO_BYTES=100 \
  opendrivedb ingest --subset data/synthetic/subset.yaml
python -m pytest -q                                 # 14 tests: cases A–D, findings, idempotency, integrity, API, access
```

With Docker: set `VIDEO_ROOT`, `TELEMETRY_ROOT`, `DATA_DIR` and run `docker compose up` (PostgreSQL + API;
dataset mounted read-only).

## API (selection; full OpenAPI at `/docs`)

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/recordings` | Filters: `participant, case, kind, gps_status, obd_status, imu_status, camera, local_date, started_after/before, min/max_duration, bbox, near=lat,lon,m, has_findings`; cursor pages |
| `GET /api/v1/recordings/{id}` | Clips (offset on the trip timeline), per-camera assets, findings, device link |
| `GET /api/v1/recordings/{id}/telemetry` | Trip summary (endpoints, OBD/IMU stats) with explicit statuses |
| `GET /api/v1/recordings/{id}/route.geojson`, `POST /api/v1/search/spatial` | Endpoints for maps; polygon search |
| `GET /api/v1/clips/{id}/media/{road\|driver}?kind=mp4\|jpg` | Signed, expiring URL (needs `media:view` grant) |
| `POST /api/v1/exports` | Manifest of originals with sha256 + signed URLs (Range/resume) for granted recordings |
| `GET /api/v1/stats`, `/participants`, `/findings`, `/runs` | Aggregates and data quality |

## Configuration

All settings are environment variables with prefix `ODDB_` (see [.env.example](.env.example) and
`src/opendrivedb/config.py`). Notable: `ODDB_DERIVED_MEDIA` (off by default, [ADR 0006](Docs/decisions/0006-derived-media.md)),
`ODDB_KEEP_STREET_ADDRESS` (off), `ODDB_KEEP_AUDIO` (off), `ODDB_DEVICE_TIMEZONE` (America/New_York).

## Documentation

| File | Purpose |
|---|---|
| [BUILD-SPEC.md](BUILD-SPEC.md) | Full build specification and phase gates |
| [Docs/phase1-findings.md](Docs/phase1-findings.md) | What the data really contains; open questions |
| [Docs/data-profile.md](Docs/data-profile.md) | Generated aggregate profile |
| [Docs/decisions/](Docs/decisions/) | ADRs 0001–0007 |
| [Docs/requirements.md](Docs/requirements.md), [Docs/data-model.md](Docs/data-model.md) | W1 requirements and conceptual model |
| [ROADMAP.md](ROADMAP.md), [notes/](notes/) | Milestones, questions, work log |

## License

Open-source distribution is intended; the license is still undecided (BUILD-SPEC Q8). No `LICENSE` file
has been added yet.
