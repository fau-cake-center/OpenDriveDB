# Working on OpenDriveDB

Follow BUILD-SPEC.md. Work one phase at a time. Stop at every 🛑 gate and report before continuing.

- Originals are read-only: access the dataset only through `opendrivedb.storage.LocalReadOnlyStorage`.
- Never commit research data, participant IDs, device callnames, coordinates, addresses, frames or
  derived media. Subset manifests, `.env`, databases and derived media live in `ODDB_DATA_DIR` (outside the repo).
- Tests use the synthetic generator (`scripts/make_synthetic_dataset.py`) only.
- Missing telemetry is an explicit status, never 0. Record findings instead of guessing.
- Run `python -m pytest -q` before committing.
