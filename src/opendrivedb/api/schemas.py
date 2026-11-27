from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class VideoAssetOut(_M):
    id: str
    camera: str
    channel: str
    codec: str | None
    width: int | None
    height: int | None
    fps: float | None
    duration_s: float | None
    header_duration_s: float | None = Field(None, description="Container claim; unreliable, kept for provenance")
    trailing_bad_packets: int | None


class ClipOut(_M):
    id: str
    clip_key: str
    recording_id: str | None
    participant_ref: str
    started_at_raw: str
    started_at: dt.datetime | None
    time_basis: str | None
    date_plausible: bool
    duration_s: float | None
    offset_s: float | None = Field(None, description="Seconds from recording start (negative = before trip start)")
    match_status: str
    cameras: list[str]
    assets: list[VideoAssetOut] = []


class Point(BaseModel):
    lat: float
    lon: float


class RecordingOut(_M):
    id: str
    external_key: str
    kind: str
    participant_ref: str
    device_callname: str | None
    trip_id: int | None
    subset_name: str | None
    started_at_raw: str | None
    started_at: dt.datetime | None
    ended_at: dt.datetime | None
    time_basis: str | None
    local_date: str | None
    duration_s: float | None
    video_s: float | None
    clip_count: int
    distance_mi: float | None
    gps_status: str
    obd_status: str
    imu_status: str
    case_code: str
    start: Point | None = None
    end: Point | None = None
    places: dict | None = None


class TelemetryOut(BaseModel):
    recording_id: str
    gps_status: str
    obd_status: str
    imu_status: str
    kind: str | None = None
    origin: str | None = None
    parser: str | None = None
    parser_version: str | None = None
    time_basis: str | None = None
    offset_to_video_s: float | None = None
    alignment_method: str | None = None
    summary: dict[str, Any] | None = None
    note: str


class FindingOut(_M):
    id: str
    run_id: str | None
    severity: str
    code: str
    source_file_id: str | None
    recording_id: str | None
    clip_id: str | None
    detail: dict
    created_at: dt.datetime


class RecordingDetail(RecordingOut):
    clips: list[ClipOut]
    findings: list[FindingOut]
    device_link: dict | None = None


class Page(BaseModel):
    items: list[RecordingOut]
    next_cursor: str | None
    total: int


class MediaUrl(BaseModel):
    url: str
    expires_at: int
    camera: str
    duration_s: float | None


class ExportRequest(BaseModel):
    recording_ids: list[str]
    hours: float = 24


class ExportFile(BaseModel):
    source_file_id: str
    rel_path: str
    size_bytes: int
    sha256: str | None
    camera: str | None
    url: str


class ExportOut(BaseModel):
    id: str
    expires_at: dt.datetime
    recordings: list[str]
    files: list[ExportFile]
    note: str
