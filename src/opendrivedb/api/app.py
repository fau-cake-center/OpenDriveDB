"""OpenDriveDB REST API (``/api/v1``; OpenAPI docs at ``/docs``)."""

import base64
import datetime as dt
import math
from collections import Counter
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from .. import access, media
from ..config import Settings, get_settings
from ..db import session_for
from ..db.models import (
    Clip,
    DeviceLink,
    ExportJob,
    Finding,
    IngestRun,
    Recording,
    SourceFile,
    VideoAsset,
)
from ..storage import LocalReadOnlyStorage
from . import schemas as S

API_VERSION = "0.1.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    signing_key = access.effective_signing_key(settings.signing_key)
    app = FastAPI(
        title="OpenDriveDB",
        version=API_VERSION,
        description="Index, query and stream two-camera driving video with trip-level telemetry. "
        "Missing data is reported with explicit statuses, never as zeros.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"], allow_headers=["*"], expose_headers=["Content-Range", "Accept-Ranges"],
    )
    provider = access.provider_from_settings(settings.auth_provider, settings.api_tokens)
    db_url = settings.resolved_database_url()

    def get_db() -> Iterator[Session]:
        s = session_for(db_url)
        try:
            yield s
        finally:
            s.close()

    def subject(authorization: Annotated[str | None, Header()] = None) -> access.Subject:
        try:
            return provider.authenticate(authorization)
        except access.AuthError as e:
            raise HTTPException(401, str(e), headers={"WWW-Authenticate": "Bearer"}) from e

    DB = Annotated[Session, Depends(get_db)]
    Sub = Annotated[access.Subject, Depends(subject)]

    def storage() -> LocalReadOnlyStorage:
        if not settings.video_root:
            raise HTTPException(503, "video root not configured")
        return LocalReadOnlyStorage(settings.video_root)

    def rec_out(r: Recording) -> S.RecordingOut:
        o = S.RecordingOut.model_validate(r)
        if r.start_lat is not None and r.start_lon is not None:
            o.start = S.Point(lat=r.start_lat, lon=r.start_lon)
        if r.end_lat is not None and r.end_lon is not None:
            o.end = S.Point(lat=r.end_lat, lon=r.end_lon)
        return o

    # ---------------------------------------------------------------------------------------------
    @app.get("/health", tags=["meta"])
    def health(db: DB):
        db.execute(select(1))
        return {"status": "ok", "version": API_VERSION, "derived_media": settings.derived_media}

    @app.get("/api/v1/stats", tags=["query"])
    def stats(db: DB, _: Sub):
        recs = db.scalars(select(Recording)).all()
        clips = db.scalar(select(func.count()).select_from(Clip)) or 0
        cams = Counter(c for (c,) in db.execute(select(VideoAsset.camera)).all())
        hours = sum((r.video_s or 0) for r in recs) / 3600
        hist = Counter()
        for r in recs:
            m = (r.duration_s or 0) / 60
            hist["<10 min" if m < 10 else "10-30 min" if m < 30 else "30-60 min" if m < 60 else ">=60 min"] += 1
        last = db.scalars(select(IngestRun).order_by(IngestRun.started_at.desc()).limit(1)).first()
        return {
            "recordings": len(recs),
            "participants": len({r.participant_ref for r in recs}),
            "clips": clips,
            "video_hours": round(hours, 2),
            "by_case": dict(Counter(r.case_code for r in recs)),
            "by_kind": dict(Counter(r.kind for r in recs)),
            "by_gps_status": dict(Counter(r.gps_status for r in recs)),
            "by_obd_status": dict(Counter(r.obd_status for r in recs)),
            "by_imu_status": dict(Counter(r.imu_status for r in recs)),
            "video_assets_by_camera": dict(cams),
            "duration_histogram": dict(hist),
            "subsets": sorted({r.subset_name for r in recs if r.subset_name}),
            "last_run": None if last is None else {"id": last.id, "started_at": last.started_at, "ok": last.ok,
                                                   "stats": last.stats},
        }

    @app.get("/api/v1/participants", tags=["query"])
    def participants(db: DB, _: Sub):
        rows = db.execute(
            select(Recording.participant_ref, func.count(Recording.id), func.sum(Recording.video_s),
                   func.min(Recording.local_date), func.max(Recording.local_date))
            .group_by(Recording.participant_ref).order_by(Recording.participant_ref)
        ).all()
        links = {d.driver_ref: d for d in db.scalars(select(DeviceLink)).all()}
        return [
            {"participant_ref": p, "recordings": n, "video_hours": round((v or 0) / 3600, 2),
             "first_date": a, "last_date": b,
             "device_callname": links[p].device_callname if p in links else None,
             "link_method": links[p].method if p in links else None}
            for p, n, v, a, b in rows
        ]

    @app.get("/api/v1/recordings", response_model=S.Page, tags=["query"])
    def list_recordings(
        db: DB, _: Sub,
        participant: str | None = None,
        case: Annotated[list[str] | None, Query(description="A, B, C, D")] = None,
        kind: str | None = Query(None, description="trip | video_session"),
        gps_status: str | None = None, obd_status: str | None = None, imu_status: str | None = None,
        camera: str | None = Query(None, description="only recordings with a clip from this camera"),
        local_date: str | None = None,
        started_after: dt.datetime | None = None, started_before: dt.datetime | None = None,
        min_duration: float | None = None, max_duration: float | None = None,
        bbox: str | None = Query(None, description="min_lon,min_lat,max_lon,max_lat (trip endpoints)"),
        near: str | None = Query(None, description="lat,lon,radius_m (trip endpoints)"),
        has_findings: bool | None = None,
        limit: int = Query(50, ge=1, le=500), cursor: str | None = None,
    ):
        q = select(Recording)
        if participant:
            q = q.where(Recording.participant_ref == participant)
        if case:
            q = q.where(Recording.case_code.in_([c.upper() for c in case]))
        for col, val in ((Recording.kind, kind), (Recording.gps_status, gps_status),
                         (Recording.obd_status, obd_status), (Recording.imu_status, imu_status),
                         (Recording.local_date, local_date)):
            if val:
                q = q.where(col == val)
        if started_after:
            q = q.where(Recording.started_at >= started_after)
        if started_before:
            q = q.where(Recording.started_at < started_before)
        if min_duration is not None:
            q = q.where(Recording.duration_s >= min_duration)
        if max_duration is not None:
            q = q.where(Recording.duration_s <= max_duration)
        if camera:
            q = q.where(Recording.id.in_(
                select(Clip.recording_id).join(VideoAsset, VideoAsset.clip_id == Clip.id)
                .where(VideoAsset.camera == camera)))
        if bbox:
            try:
                x0, y0, x1, y1 = (float(v) for v in bbox.split(","))
            except ValueError as e:
                raise HTTPException(422, "bbox must be min_lon,min_lat,max_lon,max_lat") from e
            q = q.where(Recording.max_lat >= y0, Recording.min_lat <= y1,
                        Recording.max_lon >= x0, Recording.min_lon <= x1)
        near_pt = None
        if near:
            try:
                lat, lon, rad = (float(v) for v in near.split(","))
            except ValueError as e:
                raise HTTPException(422, "near must be lat,lon,radius_m") from e
            dlat = rad / 111_320
            dlon = rad / (111_320 * max(math.cos(math.radians(lat)), 1e-6))
            q = q.where(Recording.max_lat >= lat - dlat, Recording.min_lat <= lat + dlat,
                        Recording.max_lon >= lon - dlon, Recording.min_lon <= lon + dlon)
            near_pt = (lat, lon, rad)
        if has_findings is not None:
            sub = select(Finding.recording_id).where(Finding.recording_id.is_not(None))
            q = q.where(Recording.id.in_(sub) if has_findings else Recording.id.not_in(sub))
        q = q.order_by(Recording.started_at.is_(None), Recording.started_at, Recording.id)
        rows = db.scalars(q).all()
        if near_pt:
            rows = [r for r in rows if _near(r, *near_pt)]
        offset = int(base64.urlsafe_b64decode(cursor.encode()).decode()) if cursor else 0
        page = rows[offset: offset + limit]
        nxt = offset + limit
        return S.Page(items=[rec_out(r) for r in page], total=len(rows),
                      next_cursor=base64.urlsafe_b64encode(str(nxt).encode()).decode() if nxt < len(rows) else None)

    def _load(db: Session, rid: str) -> Recording:
        r = db.scalars(select(Recording).where(Recording.id == rid)
                       .options(selectinload(Recording.clips).selectinload(Clip.assets),
                                selectinload(Recording.streams))).first()
        if r is None:
            raise HTTPException(404, "recording not found")
        return r

    @app.get("/api/v1/recordings/{rid}", response_model=S.RecordingDetail, tags=["query"])
    def get_recording(rid: str, db: DB, _: Sub):
        r = _load(db, rid)
        clip_ids = [c.id for c in r.clips]
        fs = db.scalars(select(Finding).where(or_(Finding.recording_id == rid, Finding.clip_id.in_(clip_ids)))
                        .order_by(Finding.created_at.desc())).all()
        link = db.scalars(select(DeviceLink).where(DeviceLink.driver_ref == r.participant_ref)).first()
        base = rec_out(r).model_dump()
        return S.RecordingDetail(
            **base,
            clips=[S.ClipOut.model_validate(c) for c in r.clips],
            findings=[S.FindingOut.model_validate(f) for f in fs],
            device_link=None if link is None else {"device_callname": link.device_callname,
                                                   "method": link.method, "evidence": link.evidence},
        )

    @app.get("/api/v1/recordings/{rid}/telemetry", response_model=S.TelemetryOut, tags=["query"])
    def telemetry(rid: str, db: DB, _: Sub):
        r = _load(db, rid)
        st = next((s for s in r.streams if s.kind == "trip_summary"), None)
        if st is None:
            return S.TelemetryOut(recording_id=rid, gps_status=r.gps_status, obd_status=r.obd_status,
                                  imu_status=r.imu_status,
                                  note="No telemetry is linked to this recording. Nothing is imputed.")
        return S.TelemetryOut(
            recording_id=rid, gps_status=r.gps_status, obd_status=r.obd_status, imu_status=r.imu_status,
            kind=st.kind, origin=st.origin, parser=st.parser, parser_version=st.parser_version,
            time_basis=st.time_basis, offset_to_video_s=st.offset_to_video_s,
            alignment_method=st.alignment_method, summary=st.summary,
            note="Trip-level summary only (one row per trip). There is no GPS trace or OBD time series in "
                 "the source; null means the signal was not observed, not zero.",
        )

    @app.get("/api/v1/recordings/{rid}/route.geojson", tags=["query"])
    def route(rid: str, db: DB, _: Sub):
        r = _load(db, rid)
        feats = []
        for role, lat, lon in (("start", r.start_lat, r.start_lon), ("end", r.end_lat, r.end_lon)):
            if lat is not None and lon is not None:
                feats.append({"type": "Feature", "properties": {"role": role},
                              "geometry": {"type": "Point", "coordinates": [lon, lat]}})
        return {"type": "FeatureCollection", "features": feats,
                "properties": {"recording_id": rid, "gps_status": r.gps_status,
                               "note": "endpoints only; no route trace in the source"}}

    @app.post("/api/v1/search/spatial", response_model=list[S.RecordingOut], tags=["query"])
    def spatial(body: dict, db: DB, _: Sub):
        geom = body.get("geometry", body)
        if geom.get("type") != "Polygon":
            raise HTTPException(422, "expected a GeoJSON Polygon")
        ring = geom["coordinates"][0]
        out = []
        for r in db.scalars(select(Recording).where(Recording.min_lat.is_not(None))).all():
            pts = [(r.start_lon, r.start_lat), (r.end_lon, r.end_lat)]
            if any(x is not None and y is not None and _in_poly(x, y, ring) for x, y in pts):
                out.append(rec_out(r))
        return out

    @app.get("/api/v1/clips/{cid}", response_model=S.ClipOut, tags=["query"])
    def get_clip(cid: str, db: DB, _: Sub):
        c = db.scalars(select(Clip).where(Clip.id == cid).options(selectinload(Clip.assets))).first()
        if c is None:
            raise HTTPException(404, "clip not found")
        return c

    @app.get("/api/v1/findings", response_model=list[S.FindingOut], tags=["quality"])
    def findings(db: DB, _: Sub, code: str | None = None, severity: str | None = None,
                 recording_id: str | None = None, latest_run_only: bool = True, limit: int = 500):
        q = select(Finding)
        if latest_run_only:
            last = db.scalars(select(IngestRun.id).where(IngestRun.mode == "ingest")
                              .order_by(IngestRun.started_at.desc()).limit(1)).first()
            if last:
                q = q.where(Finding.run_id == last)
        if code:
            q = q.where(Finding.code == code)
        if severity:
            q = q.where(Finding.severity == severity)
        if recording_id:
            q = q.where(Finding.recording_id == recording_id)
        return db.scalars(q.order_by(Finding.created_at.desc()).limit(limit)).all()

    @app.get("/api/v1/runs", tags=["quality"])
    def runs(db: DB, _: Sub):
        return [{"id": r.id, "mode": r.mode, "subset": r.subset_name, "started_at": r.started_at,
                 "finished_at": r.finished_at, "ok": r.ok, "stats": r.stats}
                for r in db.scalars(select(IngestRun).order_by(IngestRun.started_at.desc()).limit(50))]

    # ---- media -----------------------------------------------------------------------------------
    def _asset(db: Session, cid: str, camera: str) -> VideoAsset:
        a = db.scalars(select(VideoAsset).where(VideoAsset.clip_id == cid, VideoAsset.camera == camera)
                       .options(selectinload(VideoAsset.source_file))).first()
        if a is None:
            raise HTTPException(404, f"no {camera} video for clip")
        return a

    def _may_view(db: Session, sub: access.Subject, recording_id: str | None) -> bool:
        return access.has_access(db, sub.id, "media:view") or (
            recording_id is not None and access.has_access(db, sub.id, f"recording:{recording_id}"))

    @app.get("/api/v1/clips/{cid}/media/{camera}", response_model=S.MediaUrl, tags=["stream"])
    def media_url(cid: str, camera: str, request: Request, db: DB, sub: Sub,
                  kind: str = Query("mp4", pattern="^(mp4|jpg)$")):
        a = _asset(db, cid, camera)
        if not _may_view(db, sub, a.clip.recording_id):
            access.audit(db, sub.id, "media_url", a.id, request.client.host if request.client else None, False)
            raise HTTPException(403, "no media:view grant")
        if not settings.derived_media:
            raise HTTPException(409, "derived media disabled; browser playback unavailable (BUILD-SPEC Q3)")
        path = f"/media/{a.id}.{kind}"
        q = access.sign(signing_key, path, sub.id, settings.signed_url_ttl_s)
        access.audit(db, sub.id, "media_url", a.id, request.client.host if request.client else None, True)
        base = str(request.base_url).rstrip("/")
        return S.MediaUrl(url=f"{base}{path}?exp={q['exp']}&sub={q['sub']}&sig={q['sig']}",
                          expires_at=int(q["exp"]), camera=camera, duration_s=a.duration_s)

    @app.get("/media/{name}", tags=["stream"], include_in_schema=False)
    def media_file(name: str, exp: str, sub: str, sig: str, request: Request, db: DB):
        path = f"/media/{name}"
        if not access.verify_signature(signing_key, path, sub, exp, sig):
            raise HTTPException(403, "invalid or expired signature")
        asset_id, _, ext = name.rpartition(".")
        a = db.get(VideoAsset, asset_id)
        if a is None:
            raise HTTPException(404)
        src = storage().local_path(a.source_file.rel_path)
        try:
            if ext == "mp4":
                out = media.ensure_proxy(settings, a.id, src, a.duration_s)
                return FileResponse(out, media_type="video/mp4", headers={"Cache-Control": "private, max-age=600"})
            if ext == "jpg":
                out = media.ensure_thumbnail(settings, a.id, src, min(1.0, (a.duration_s or 2) / 2))
                return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})
        except media.DerivedMediaDisabled as e:
            raise HTTPException(409, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(502, f"media generation failed: {e}") from e
        raise HTTPException(404)

    # ---- export (R08) ----------------------------------------------------------------------------
    @app.post("/api/v1/exports", response_model=S.ExportOut, tags=["access"])
    def create_export(body: S.ExportRequest, request: Request, db: DB, sub: Sub):
        allowed = [rid for rid in body.recording_ids
                   if access.has_access(db, sub.id, "dataset:full")
                   or access.has_access(db, sub.id, f"recording:{rid}")]
        ip = request.client.host if request.client else None
        if not allowed:
            access.audit(db, sub.id, "export", ",".join(body.recording_ids)[:500], ip, False)
            raise HTTPException(403, "no grant covers the requested recordings")
        ttl = int(min(body.hours, 72) * 3600)
        job = ExportJob(subject=sub.id, recording_ids=allowed,
                        expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=ttl))
        db.add(job)
        db.flush()
        files: list[S.ExportFile] = []
        base = str(request.base_url).rstrip("/")
        assets = db.execute(
            select(VideoAsset, SourceFile).join(SourceFile, VideoAsset.source_file_id == SourceFile.id)
            .join(Clip, VideoAsset.clip_id == Clip.id).where(Clip.recording_id.in_(allowed))
        ).all()
        for a, sf in assets:
            path = f"/files/{sf.id}"
            q = access.sign(signing_key, path, sub.id, ttl)
            files.append(S.ExportFile(source_file_id=sf.id, rel_path=sf.rel_path, size_bytes=sf.size_bytes,
                                      sha256=sf.sha256, camera=a.camera,
                                      url=f"{base}{path}?exp={q['exp']}&sub={q['sub']}&sig={q['sig']}"))
        job.manifest = {"files": [f.model_dump() for f in files]}
        db.commit()
        access.audit(db, sub.id, "export", job.id, ip, True)
        return S.ExportOut(id=job.id, expires_at=job.expires_at, recordings=allowed, files=files,
                           note="Original files, byte-identical. Downloads support HTTP Range (resume). "
                                "Verify sha256 after download.")

    @app.get("/files/{sfid}", tags=["access"], include_in_schema=False)
    def original_file(sfid: str, exp: str, sub: str, sig: str, request: Request, db: DB):
        if not access.verify_signature(signing_key, f"/files/{sfid}", sub, exp, sig):
            raise HTTPException(403, "invalid or expired signature")
        sf = db.get(SourceFile, sfid)
        if sf is None or sf.kind != "video":
            raise HTTPException(404)
        access.audit(db, sub, "download", sf.rel_path, request.client.host if request.client else None, True)
        return FileResponse(storage().local_path(sf.rel_path), media_type="video/x-ms-asf",
                            filename=sf.rel_path.replace("/", "_"))

    return app


def _near(r: Recording, lat: float, lon: float, rad: float) -> bool:
    for la, lo in ((r.start_lat, r.start_lon), (r.end_lat, r.end_lon)):
        if la is None or lo is None:
            continue
        p1, p2 = math.radians(lat), math.radians(la)
        dp, dl = p2 - p1, math.radians(lo - lon)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        if 2 * 6_371_000 * math.asin(math.sqrt(a)) <= rad:
            return True
    return False


def _in_poly(x: float, y: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside
