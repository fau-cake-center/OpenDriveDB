# ADR 0001: Technology stack

Status: accepted (dev), 2026-11-27

Python ≥ 3.10 (3.12 recommended), FastAPI + Pydantic v2, SQLAlchemy 2, Typer CLI, pyarrow/pandas for parquet,
ffprobe/ffmpeg via subprocess (read-only on originals).

Deviation from BUILD-SPEC §4: **SQLite is the default database** and PostGIS is not required for v1.
Reason: the only spatial data are trip endpoints (no routes), so bbox/near/polygon filters on indexed
lat/lon columns are enough, and the team must run it on a personal or lab computer (D07) where Docker is
not always running. The models are portable; set `ODDB_DATABASE_URL=postgresql+psycopg://…` for a server
(docker-compose provides PostgreSQL). Revisit PostGIS when point-level GPS exists (ADR 0003). Alembic
migrations are planned before the first PostgreSQL deployment; until then `create_all` builds the schema.
