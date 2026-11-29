from __future__ import annotations

import hashlib
import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not on PATH")


def _load_generator():
    spec = importlib.util.spec_from_file_location("make_synth", ROOT / "scripts" / "make_synthetic_dataset.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["make_synth"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def synthetic(tmp_path_factory) -> Path:
    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg not available")
    out = tmp_path_factory.mktemp("synthetic")
    return _load_generator().build(out / "ds")


def tree_hashes(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def assert_originals_unchanged(synthetic):
    before = tree_hashes(synthetic / "videos"), tree_hashes(synthetic / "telemetry")
    yield
    after = tree_hashes(synthetic / "videos"), tree_hashes(synthetic / "telemetry")
    assert before == after, "originals changed!"


@pytest.fixture
def settings(synthetic, tmp_path):
    from opendrivedb.config import Settings

    return Settings(
        video_root=synthetic / "videos", telemetry_root=synthetic / "telemetry",
        data_dir=tmp_path / "data", database_url=f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}",
        derived_media=True, min_video_bytes=100, api_tokens="tok-alice-0123456789ab=alice,tok-bob-0123456789abcd=bob", signing_key="test-key",
        _env_file=None,
    )


@pytest.fixture
def ingested(settings, synthetic, assert_originals_unchanged):
    from opendrivedb.db import session_for
    from opendrivedb.ingest import run_ingest
    from opendrivedb.subset import load_subset

    db = session_for(settings.resolved_database_url())
    run = run_ingest(settings, load_subset(synthetic / "subset.yaml"), db, workers=2, log=lambda *_: None)
    return settings, db, run
