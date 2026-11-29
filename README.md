<div align="center">

# OpenDriveDB

**Read-only indexing, query and secure streaming for two-camera naturalistic driving video with trip telemetry**

[![CI](https://github.com/fau-cake-center/OpenDriveDB/actions/workflows/ci.yml/badge.svg)](https://github.com/fau-cake-center/OpenDriveDB/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![Database](https://img.shields.io/badge/SQLite%20%7C%20PostgreSQL-storage-336791?logo=postgresql&logoColor=white)
![Status](https://img.shields.io/badge/status-Phase%201%20gate-orange)

[Features](#features) ·
[Quick start](#quick-start) ·
[How it works](#how-it-works) ·
[API](#api) ·
[Data findings](Docs/phase1-findings.md) ·
[Security](SECURITY.md)

</div>

---

OpenDriveDB turns a large, messy collection of in-vehicle camera recordings into a **queryable, auditable dataset**.
It never modifies the originals. It indexes road-facing and driver-facing video, links each clip to its trip-level
telemetry, and records every data-quality problem as a finding rather than guessing. It then serves recordings
to authorised users through an API with short-lived signed video links.

It is Project 1 of the FAU CAKE NSF IUCRC project *Developing Open-Source Driving Video Datasets*. Its companion,
**[OpenDriveAnnotate](https://github.com/fau-cake-center/OpenDriveAnnotate)**, is a collaborative labelling tool that
uses only this API.

> [!IMPORTANT]
> **The software is open source; the research dataset is not.** Driver-facing video shows identifiable people and
> trip end points can reveal homes. This repository contains **no** video, telemetry, frames, participant or device
> IDs, coordinates, addresses, credentials or derived media, and it must stay that way. Everything here runs
> on the bundled **synthetic dataset**.

## Features

| | |
|---|---|
| 🔒 **Read-only by construction** | Originals are opened through a storage adapter that refuses writes; ingest records a sha256 per file and checks a fingerprint of the file set before and after |
| 🧩 **Subset-first ingest** | Index a small, reviewed subset (YAML manifest) instead of the full collection; idempotent and resumable, with retries for flaky network shares |
| 🔗 **Video ↔ telemetry association** | Clips are grouped into recordings by trip time window; ambiguous matches, orphan trips and video-only sessions are reported, not forced |
| 🏷️ **Explicit data states** | Every recording carries a completeness case (A–D) and per-signal statuses (`summary_only`, `not_found`, `no_telemetry`, …): missing is never 0 |
| 🩺 **Data-quality findings** | Stub files, unreadable clips, missing cameras, implausible device dates, wrong container durations and corrupt trailing timestamps become queryable findings |
| 🔎 **Query API** | Filter by participant, case, status, camera, date, duration, bounding box or distance; spatial search; cursor pagination; stable deterministic IDs |
| 🎞️ **Browser streaming** | Optional on-demand MP4 remux and thumbnails (feature-flagged), served through HMAC-signed, subject-bound, expiring URLs with HTTP Range |
| 🛂 **Access control and audit** | Pluggable authentication, expiring grants (`media:view`, per recording, full dataset); every media-link, export and download request is audited |
| 📦 **Audited export** | Export manifests list originals with sha256 and signed, resumable download links |
| 📊 **Collection profiling** | `inspect` writes an aggregate-only profile of the whole collection (counts, distributions, coverage) that is safe to publish |

## Quick start

### Prerequisites

* Python 3.10+
* `ffmpeg` / `ffprobe` on `PATH`
* Optional: Docker (for PostgreSQL)

### Try it on synthetic data (no research data needed)

```bash
git clone https://github.com/fau-cake-center/OpenDriveDB.git
cd OpenDriveDB
python -m venv .venv
source .venv/bin/activate                     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

python scripts/make_synthetic_dataset.py data/synthetic      # test-pattern video + invented IDs
export ODDB_VIDEO_ROOT=data/synthetic/videos \
       ODDB_TELEMETRY_ROOT=data/synthetic/telemetry \
       ODDB_DATA_DIR=data/synthetic/state \
       ODDB_MIN_VIDEO_BYTES=100
opendrivedb ingest --subset data/synthetic/subset.yaml
opendrivedb findings

python -m pytest -q                           # cases A–D, findings, idempotency, integrity, API, access
```

The synthetic scenario covers every case: a full trip (A), missing engine data (B), missing location (C), video
without a trip (D), an orphan trip, an ambiguous overlap, a stub file and a missing camera.

### Run it on the real collection

```bash
cp .env.example .env        # set the read-only roots and a data dir OUTSIDE the repository; generate secrets
```

```bash
# 1. profile the collection (aggregate counts only)
opendrivedb inspect --inventory <listing.csv> --sample 200

# 2. choose a small, clean subset (manifest is written to the data dir, never to the repo)
opendrivedb subset suggest --name dev-subset-v1 --days 3 \
  --link "<participant>=<device>:statistical_time_match:<evidence>"

# 3. index it, check it, serve it
opendrivedb ingest --subset <data_dir>/subsets/dev-subset-v1.yaml
opendrivedb findings
opendrivedb verify
opendrivedb access grant <subject> --scope media:view --hours 720
opendrivedb serve           # http://127.0.0.1:8100/docs
```

**Docker:** set `VIDEO_ROOT`, `TELEMETRY_ROOT`, `DATA_DIR` and `ODDB_PG_PASSWORD`, then run `docker compose up`.
This starts PostgreSQL plus the API, with the dataset mounted **read-only** and the API bound to `127.0.0.1`.

## How it works

```mermaid
flowchart LR
  V[("Video share<br/>participant/Video/date/*.asf<br/><i>read-only</i>")] --> M
  T[("Trip-level telemetry<br/>*.parquet<br/><i>read-only</i>")] --> M
  M["Subset manifest<br/>(YAML, outside repo)"] --> I
  I["opendrivedb ingest<br/>stat → sha256 → ffprobe<br/>→ trips → associate"] --> DB[("SQLite / PostgreSQL<br/>recordings · clips · assets<br/>findings · grants · audit")]
  DB --> API["FastAPI /api/v1"]
  API --> A["OpenDriveAnnotate"]
  API --> R["Researchers / scripts"]
  API -. signed, expiring .-> MED["/media remux (MP4)"]
```

* A **recording** is one telemetry trip together with every clip that starts inside its time window, or a
  video-only session (case D). IDs are deterministic (UUIDv5), so re-ingesting never breaks references held by
  annotation tools.
* **Completeness cases:** **A**, video + trip + location + engine data. **B / C**, trip with part of the
  telemetry missing. **D**, video only.
* **Report, don't guess:** anything that cannot be resolved with certainty becomes a `finding` row with evidence,
  for example a clip that fits two trips, or a device clock reset to 1970.

### Data model (simplified)

| Table | Holds |
|---|---|
| `recording` | Trip or video session: time window, time basis, case, per-signal status, endpoints |
| `clip` · `video_asset` | One clip moment and its road / driver files: codec, size, fps, valid duration, sha256 |
| `telemetry_stream` | Trip summary statistics (OBD / IMU) with explicit status and units as recorded |
| `device_link` | Participant ↔ device association, **with method and evidence** |
| `finding` | Data-quality issues per run, with severity and evidence |
| `ingest_run` | Provenance: subset, settings, statistics, integrity result |
| `access_grant` · `access_audit` | Who may see what, until when, and who did |

Design decisions are recorded as ADRs in [Docs/decisions/](Docs/decisions/), covering the stack, recording identity,
telemetry source, participant–device link, time basis, derived media and the status vocabulary.

## API

Full interactive documentation (OpenAPI) is at `http://127.0.0.1:8100/docs` while `opendrivedb serve` runs.

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/recordings` | Filter by `participant, case, kind, gps_status, obd_status, imu_status, camera, local_date, started_after/before, min/max_duration, bbox, near=lat,lon,m, has_findings`; cursor pages |
| `GET /api/v1/recordings/{id}` | Clips with their offset on the trip timeline, per-camera assets, findings, device link |
| `GET /api/v1/recordings/{id}/telemetry` | Trip summary (endpoints, OBD / IMU statistics) with explicit statuses |
| `GET /api/v1/recordings/{id}/route.geojson` · `POST /api/v1/search/spatial` | Endpoints for maps; polygon search |
| `GET /api/v1/clips/{id}/media/{road\|driver}?kind=mp4\|jpg` | Signed, expiring media URL (requires a `media:view` grant) |
| `POST /api/v1/exports` | Manifest of originals with sha256 and signed, resumable download links |
| `GET /api/v1/stats` · `/participants` · `/findings` · `/runs` | Aggregates, data quality and ingest provenance |

All requests need `Authorization: Bearer <token>`. Media and exports additionally need an unexpired grant.

## Command line

| Command | What it does |
|---|---|
| `opendrivedb inspect` | Profile the collection read-only; writes an aggregate-only Markdown report |
| `opendrivedb subset suggest` / `show` | Pick clean days per participant and write / display a subset manifest |
| `opendrivedb ingest` | Index the files of a subset manifest (idempotent, resumable) |
| `opendrivedb findings` | List data-quality findings of the latest run |
| `opendrivedb verify` | Re-hash indexed originals and report drift |
| `opendrivedb access grant` / `revoke` / `list` | Manage temporary, scoped access |
| `opendrivedb serve` | Run the API on `127.0.0.1:8100` |

## Configuration

All settings are environment variables with the prefix `ODDB_`, read from a local `.env` (see
[`.env.example`](.env.example) and `src/opendrivedb/config.py`).

| Variable | Default | Purpose |
|---|---|---|
| `ODDB_VIDEO_ROOT` · `ODDB_TELEMETRY_ROOT` | — | Read-only dataset roots |
| `ODDB_DATA_DIR` | `~/OpenDriveData` | Database, subsets, derived media, logs; **outside** the repository |
| `ODDB_DATABASE_URL` | SQLite in `ODDB_DATA_DIR` | e.g. `postgresql+psycopg://…` |
| `ODDB_API_TOKENS` | empty (no access) | Development auth: `token=subject,…`; ≥ 16 random characters each |
| `ODDB_SIGNING_KEY` | random per process | HMAC key for media URLs; ≥ 32 random characters |
| `ODDB_DERIVED_MEDIA` | `false` | Allow MP4 remux and thumbnails ([ADR 0006](Docs/decisions/0006-derived-media.md)) |
| `ODDB_KEEP_STREET_ADDRESS` | `false` | Keep trip street / house number / ZIP (dropped by default) |
| `ODDB_KEEP_AUDIO` | `false` | Keep cabin audio in derived media |
| `ODDB_DEVICE_TIMEZONE` | `America/New_York` | Time zone assumed for device-clock folder times |

Generate secrets with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Placeholder values such as
`change-me` are rejected.

## Project status

| Phase | State |
|---|---|
| 1 · Data inspection | Done: [findings](Docs/phase1-findings.md) and [aggregate profile](Docs/data-profile.md). 🛑 **Gate: ADRs 0002–0007 await PI review** |
| 2 · Foundation | Package, configuration, read-only storage, synthetic generator, Docker, CI |
| 3 · Ingest & index | Idempotent, resumable subset ingest; integrity fingerprint; `verify` |
| 4 · Query API | Recordings, filters, spatial, telemetry, findings, statistics |
| 5 · Streaming & access | On-demand remux (feature-flagged), signed URLs, grants, audit, export with Range resume |
| 6 · Release | Pending: license, citation, institutional SSO, release review |

## Documentation

| Document | Contents |
|---|---|
| [BUILD-SPEC.md](BUILD-SPEC.md) | Full build specification, rules and phase gates |
| [Docs/phase1-findings.md](Docs/phase1-findings.md) | What the collection really contains, and open questions |
| [Docs/data-profile.md](Docs/data-profile.md) | Generated aggregate profile of the collection |
| [Docs/decisions/](Docs/decisions/) | Architecture decision records 0001–0007 |
| [Docs/requirements.md](Docs/requirements.md) · [Docs/data-model.md](Docs/data-model.md) | Requirements and conceptual model |
| [ROADMAP.md](ROADMAP.md) · [notes/](notes/) | Milestones, open questions, work log |
| [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) | How to contribute safely; security controls and reporting |

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) first. In short:

* Use the synthetic generator for tests and examples, never real data.
* Keep the originals read-only: always go through `opendrivedb.storage`.
* Record missing data as a status and ambiguities as findings, never as guesses or zeros.
* Run `python -m pytest -q` and `ruff check src tests scripts`, and review `git status` before every commit.

## Acknowledgements

Developed at the FAU CAKE center under the NSF Industry–University Cooperative Research Centers (IUCRC) program,
as part of *Developing Open-Source Driving Video Datasets*.

## License

Open-source distribution is intended; the license is still being decided (BUILD-SPEC Q8). Until a `LICENSE` file is
added, all rights are reserved by the authors.
