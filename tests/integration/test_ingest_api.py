from collections import Counter

from fastapi.testclient import TestClient
from sqlalchemy import select

from opendrivedb import access
from opendrivedb.db.models import Clip, Finding, Recording, TelemetryStream
from opendrivedb.ingest import run_ingest, verify
from opendrivedb.storage import LocalReadOnlyStorage
from opendrivedb.subset import load_subset


def test_ingest_cases_and_findings(ingested):
    settings, db, run = ingested
    assert run.ok, "integrity fingerprint changed during ingest"
    recs = db.scalars(select(Recording)).all()
    assert Counter(r.case_code for r in recs) == {"A": 1, "B": 1, "C": 1, "D": 3}
    codes = Counter(f.code for f in db.scalars(select(Finding).where(Finding.run_id == run.id)))
    assert codes["ORPHAN_TELEMETRY"] == 1
    assert codes["AMBIGUOUS_MATCH"] == 1
    assert codes["STUB_FILE"] == 1
    assert codes["MISSING_CAMERA"] == 1
    assert codes["NO_DEVICE_LINK"] == 1
    a = next(r for r in recs if r.case_code == "A")
    assert a.clip_count == 2 and a.imu_status == "summary_only"
    b = next(r for r in recs if r.case_code == "B")
    assert b.obd_status == "not_found"
    c = next(r for r in recs if r.case_code == "C")
    assert c.gps_status == "not_found" and c.start_lat is None  # missing is NULL, never 0


def test_street_address_dropped_by_default(ingested):
    _, db, _ = ingested
    for r in db.scalars(select(Recording)).all():
        assert not any(k.endswith("street") for k in (r.places or {}))


def test_missing_sensors_are_null_not_zero(ingested):
    _, db, _ = ingested
    for st in db.scalars(select(TelemetryStream)).all():
        sensors = st.summary["sensors"]
        assert sensors["engine_load"] is None  # no observations anywhere in the fixture
        for fam in sensors.values():
            if fam:
                for metric, stats in fam.items():
                    if metric != "_observations":
                        assert stats["n"] not in (0, None)


def test_reingest_is_idempotent_and_ids_stable(ingested, synthetic):
    settings, db, run = ingested
    ids = sorted(r.id for r in db.scalars(select(Recording)))
    run2 = run_ingest(settings, load_subset(synthetic / "subset.yaml"), db, log=lambda *_: None)
    assert run2.stats.get("files_probed", 0) == 0 and run2.stats["files_cached"] == run.stats["files_selected"]
    assert sorted(r.id for r in db.scalars(select(Recording))) == ids
    assert verify(db, LocalReadOnlyStorage(settings.video_root), log=lambda *_: None).get("drift", 0) == 0


def test_api_end_to_end(ingested):
    from opendrivedb.api.app import create_app

    settings, db, _ = ingested
    client = TestClient(create_app(settings))
    H = {"Authorization": "Bearer tok-alice-0123456789ab"}
    assert client.get("/api/v1/recordings").status_code == 401
    page = client.get("/api/v1/recordings", headers=H).json()
    assert page["total"] == 6
    assert client.get("/api/v1/recordings", params={"case": "D"}, headers=H).json()["total"] == 3
    assert client.get("/api/v1/recordings", params={"obd_status": "not_found"}, headers=H).json()["total"] == 1
    near = client.get("/api/v1/recordings", params={"near": "26.0,-80.0,500"}, headers=H).json()
    assert near["total"] == 1
    rid = next(r["id"] for r in page["items"] if r["case_code"] == "A")
    det = client.get(f"/api/v1/recordings/{rid}", headers=H).json()
    assert len(det["clips"]) == 2 and {a["camera"] for a in det["clips"][0]["assets"]} == {"road", "driver"}
    tel = client.get(f"/api/v1/recordings/{rid}/telemetry", headers=H).json()
    assert tel["summary"]["sensors"]["rpm"]["rpm"]["mean"] == 1800.0
    d = next(r for r in page["items"] if r["case_code"] == "D")
    tel_d = client.get(f"/api/v1/recordings/{d['id']}/telemetry", headers=H).json()
    assert tel_d["summary"] is None and tel_d["gps_status"] == "no_telemetry"
    stats = client.get("/api/v1/stats", headers=H).json()
    assert stats["by_case"] == {"A": 1, "B": 1, "C": 1, "D": 3}

    clip_id = det["clips"][0]["id"]
    # media needs a grant
    assert client.get(f"/api/v1/clips/{clip_id}/media/road", headers=H).status_code == 403
    g = access.grant(db, "alice", "media:view", 1, "test")
    m = client.get(f"/api/v1/clips/{clip_id}/media/road", headers=H).json()
    path = m["url"].split("testserver", 1)[1]
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and len(r.content) > 1000
    assert client.get(path.replace("sig=", "sig=x")).status_code == 403
    access.revoke(db, g.id)
    assert client.get(f"/api/v1/clips/{clip_id}/media/road", headers=H).status_code == 403

    # exports need dataset or recording scope; downloads support Range
    assert client.post("/api/v1/exports", json={"recording_ids": [rid]}, headers=H).status_code == 403
    access.grant(db, "alice", f"recording:{rid}", 1, "test")
    ex = client.post("/api/v1/exports", json={"recording_ids": [rid]}, headers=H).json()
    assert len(ex["files"]) == 4
    f0 = ex["files"][0]
    url = f0["url"].split("testserver", 1)[1]
    part = client.get(url, headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100
    import hashlib
    full = client.get(url).content
    assert hashlib.sha256(full).hexdigest() == f0["sha256"]


def test_ambiguous_clip_kept_unattached(ingested):
    _, db, _ = ingested
    amb = db.scalars(select(Clip).where(Clip.match_status == "ambiguous")).all()
    assert len(amb) == 1 and amb[0].recording_id is None


def test_transient_read_errors_are_retried(settings, synthetic, monkeypatch):
    import opendrivedb.ingest as ing
    from opendrivedb.db import session_for

    monkeypatch.setattr(ing.time, "sleep", lambda s: None)
    real = LocalReadOnlyStorage(settings.video_root)
    fails = {"SYN001/Video/2024-01-10/T090000000100.asf": 1, "SYN001/Video/2024-01-10/T110000000100.asf": 99}

    class Flaky(LocalReadOnlyStorage):
        def open(self, rel_path, mode="rb"):
            if fails.get(rel_path, 0) > 0:
                fails[rel_path] -= 1
                raise OSError(22, "Invalid argument")
            return real.open(rel_path, mode)

    db = session_for(settings.resolved_database_url())
    run = run_ingest(settings, load_subset(synthetic / "subset.yaml"), db, Flaky(settings.video_root),
                     log=lambda *_: None)
    codes = Counter(f.code for f in db.scalars(select(Finding).where(Finding.run_id == run.id)))
    assert codes["READ_ERROR"] == 1          # the persistent one is recorded, the transient one recovered
    assert run.stats["clips"] == 8           # the failing road file leaves its clip with the driver camera
