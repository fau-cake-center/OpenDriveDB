"""Index schema (BUILD-SPEC §7.1, adapted to Phase 1 findings; see Docs/decisions/0007-status-vocabulary.md).

Portable SQLAlchemy 2 models: SQLite for a laptop/dev instance, PostgreSQL for a lab server. PostGIS is not
required for v1 because the telemetry has trip endpoints only (no routes); spatial filters use the
endpoint bounding box columns, which are indexed.
"""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Status vocabulary for gps/obd/imu (Docs/decisions/0007-status-vocabulary.md)
#   summary_only   per-trip summary exists (endpoints / sensor stats), no time series
#   present        time series exists (not produced by any v1 parser)
#   not_found      the linked device has a trip but this signal has no observations
#   no_telemetry   no trip could be matched to this video (or the driver has no linked device)
#   ambiguous      more than one trip matched; nothing attached
#   unreadable     source exists but could not be parsed
STATUSES = ("present", "summary_only", "not_found", "no_telemetry", "ambiguous", "unreadable")


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def stable_id(kind: str, key: str) -> str:
    """Deterministic IDs so re-ingest keeps recording/clip IDs stable for downstream annotation tools."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"opendrivedb:{kind}:{key}"))


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSON, list: JSON}


class IngestRun(Base):
    __tablename__ = "ingest_run"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    mode: Mapped[str] = mapped_column(String(32))
    subset_name: Mapped[str | None] = mapped_column(String(128))
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    integrity_before: Mapped[str | None] = mapped_column(String(64))
    integrity_after: Mapped[str | None] = mapped_column(String(64))
    ok: Mapped[bool | None] = mapped_column(Boolean)


class SourceFile(Base):
    __tablename__ = "source_file"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    storage_uri: Mapped[str] = mapped_column(Text, unique=True)
    rel_path: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(Integer)
    mtime: Mapped[float] = mapped_column(Float)
    sha256: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # video | telemetry | other
    first_seen_run: Mapped[str | None] = mapped_column(ForeignKey("ingest_run.id"))
    last_verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    readable: Mapped[bool | None] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text)
    probe_json: Mapped[dict | None] = mapped_column(JSON)


class DeviceLink(Base):
    """Participant folder <-> telemetry device. Kept as evidence, not as fact."""
    __tablename__ = "device_link"
    __table_args__ = (UniqueConstraint("driver_ref", "device_callname"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    driver_ref: Mapped[str] = mapped_column(String(64), index=True)
    device_callname: Mapped[str] = mapped_column(String(64))
    method: Mapped[str | None] = mapped_column(String(64))
    evidence: Mapped[str | None] = mapped_column(Text)
    subset_name: Mapped[str | None] = mapped_column(String(128))


class Recording(Base):
    __tablename__ = "recording"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    external_key: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # trip | video_session
    participant_ref: Mapped[str] = mapped_column(String(64), index=True)
    device_callname: Mapped[str | None] = mapped_column(String(64))
    trip_id: Mapped[int | None] = mapped_column(Integer, index=True)
    subset_name: Mapped[str | None] = mapped_column(String(128))

    started_at_raw: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    time_basis: Mapped[str | None] = mapped_column(String(64))
    local_date: Mapped[str | None] = mapped_column(String(10), index=True)
    duration_s: Mapped[float | None] = mapped_column(Float)
    video_s: Mapped[float | None] = mapped_column(Float)  # sum of clip durations (coverage)
    clip_count: Mapped[int] = mapped_column(Integer, default=0)
    distance_mi: Mapped[float | None] = mapped_column(Float)

    gps_status: Mapped[str] = mapped_column(String(16))
    obd_status: Mapped[str] = mapped_column(String(16))
    imu_status: Mapped[str] = mapped_column(String(16))
    case_code: Mapped[str] = mapped_column(String(1), index=True)

    start_lat: Mapped[float | None] = mapped_column(Float)
    start_lon: Mapped[float | None] = mapped_column(Float)
    end_lat: Mapped[float | None] = mapped_column(Float)
    end_lon: Mapped[float | None] = mapped_column(Float)
    min_lat: Mapped[float | None] = mapped_column(Float)
    min_lon: Mapped[float | None] = mapped_column(Float)
    max_lat: Mapped[float | None] = mapped_column(Float)
    max_lon: Mapped[float | None] = mapped_column(Float)
    places: Mapped[dict | None] = mapped_column(JSON)

    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    clips: Mapped[list[Clip]] = relationship(back_populates="recording", order_by="Clip.started_at")
    streams: Mapped[list[TelemetryStream]] = relationship(back_populates="recording")

    __table_args__ = (Index("ix_recording_bbox", "min_lat", "max_lat", "min_lon", "max_lon"),)


class Clip(Base):
    """One moment recorded by the multi-camera rig (one file per camera)."""
    __tablename__ = "clip"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    clip_key: Mapped[str] = mapped_column(String(200), unique=True)
    recording_id: Mapped[str | None] = mapped_column(ForeignKey("recording.id"), index=True)
    participant_ref: Mapped[str] = mapped_column(String(64), index=True)
    date_raw: Mapped[str] = mapped_column(String(10))
    started_at_raw: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    time_basis: Mapped[str | None] = mapped_column(String(64))
    date_plausible: Mapped[bool] = mapped_column(Boolean)
    duration_s: Mapped[float | None] = mapped_column(Float)
    offset_s: Mapped[float | None] = mapped_column(Float)  # from recording start
    match_status: Mapped[str] = mapped_column(String(16))  # matched | unmatched | ambiguous
    cameras: Mapped[list] = mapped_column(JSON, default=list)

    recording: Mapped[Recording | None] = relationship(back_populates="clips")
    assets: Mapped[list[VideoAsset]] = relationship(back_populates="clip")


class VideoAsset(Base):
    __tablename__ = "video_asset"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    clip_id: Mapped[str] = mapped_column(ForeignKey("clip.id"), index=True)
    source_file_id: Mapped[str] = mapped_column(ForeignKey("source_file.id"))
    camera: Mapped[str] = mapped_column(String(16), index=True)  # road | driver | unknown
    channel: Mapped[str] = mapped_column(String(4))
    container: Mapped[str | None] = mapped_column(String(32))
    codec: Mapped[str | None] = mapped_column(String(32))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    fps: Mapped[float | None] = mapped_column(Float)
    duration_s: Mapped[float | None] = mapped_column(Float)
    header_duration_s: Mapped[float | None] = mapped_column(Float)
    trailing_bad_packets: Mapped[int | None] = mapped_column(Integer)
    readable: Mapped[bool] = mapped_column(Boolean)
    has_overlay: Mapped[bool | None] = mapped_column(Boolean)

    clip: Mapped[Clip] = relationship(back_populates="assets")
    source_file: Mapped[SourceFile] = relationship()


class TelemetryStream(Base):
    __tablename__ = "telemetry_stream"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    recording_id: Mapped[str] = mapped_column(ForeignKey("recording.id"), index=True)
    source_file_id: Mapped[str | None] = mapped_column(ForeignKey("source_file.id"))
    kind: Mapped[str] = mapped_column(String(16))     # trip_summary
    origin: Mapped[str] = mapped_column(String(32))   # separate_file | embedded_stream | overlay_ocr
    parser: Mapped[str] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(String(16))
    fields: Mapped[list] = mapped_column(JSON, default=list)
    sample_count: Mapped[int | None] = mapped_column(Integer)
    time_basis: Mapped[str | None] = mapped_column(String(64))
    offset_to_video_s: Mapped[float | None] = mapped_column(Float)
    alignment_method: Mapped[str | None] = mapped_column(String(64))
    alignment_confidence: Mapped[float | None] = mapped_column(Float)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)

    recording: Mapped[Recording] = relationship(back_populates="streams")


class Finding(Base):
    __tablename__ = "finding"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("ingest_run.id"))
    severity: Mapped[str] = mapped_column(String(8))  # info | warn | error
    code: Mapped[str] = mapped_column(String(40), index=True)
    source_file_id: Mapped[str | None] = mapped_column(ForeignKey("source_file.id"))
    recording_id: Mapped[str | None] = mapped_column(String(36))
    clip_id: Mapped[str | None] = mapped_column(String(36))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DerivedAsset(Base):
    __tablename__ = "derived_asset"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    video_asset_id: Mapped[str] = mapped_column(ForeignKey("video_asset.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # mp4_proxy | thumbnail
    uri: Mapped[str] = mapped_column(Text)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (UniqueConstraint("video_asset_id", "kind"),)


# ---- access (kept apart from record metadata; BUILD-SPEC §2 rule 6) -------------------------------
class AccessGrant(Base):
    __tablename__ = "access_grant"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    subject: Mapped[str] = mapped_column(String(128), index=True)
    scope: Mapped[str] = mapped_column(String(128))  # dataset:full | recording:<id> | media:view
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    granted_by: Mapped[str] = mapped_column(String(128))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AccessAudit(Base):
    __tablename__ = "access_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subject: Mapped[str | None] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(32))
    target: Mapped[str | None] = mapped_column(Text)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
    ip: Mapped[str | None] = mapped_column(String(64))
    ok: Mapped[bool] = mapped_column(Boolean)


class ExportJob(Base):
    __tablename__ = "export_job"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    subject: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    recording_ids: Mapped[list] = mapped_column(JSON, default=list)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)
