"""All paths and environment-dependent settings live here (env prefix ``ODDB_``).

Nothing in the code base hard-codes a dataset location. Defaults point at a per-user data directory
*outside* the repository so that databases, caches and derived media can never be committed by accident.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    return Path.home() / "OpenDriveData"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ODDB_", env_file=".env", extra="ignore")

    # --- sources (read-only) -------------------------------------------------------------------------
    video_root: Path | None = Field(None, description="Root holding <driver>/Video/<YYYY-MM-DD>/T*.asf")
    telemetry_root: Path | None = Field(None, description="Folder with the trip-level parquet files")
    inventory_csv: Path | None = Field(
        None, description="Optional pre-built listing (driver,date,file,bytes) to avoid walking a slow share"
    )

    # --- local working area (never inside the repo) --------------------------------------------------
    data_dir: Path = Field(default_factory=_default_data_dir)
    database_url: str | None = None
    subset_file: Path | None = Field(None, description="YAML subset manifest; ingest only touches what it lists")

    # --- time basis ---------------------------------------------------------------------------------
    device_timezone: str = Field(
        "America/New_York",
        description="Assumed zone of the dashcam clock in folder/file names. Recorded as the method on every "
        "normalised timestamp; raw values are always kept.",
    )

    # --- association --------------------------------------------------------------------------------
    match_slop_before_s: int = 300
    match_slop_after_s: int = 60
    video_session_gap_s: int = 300

    # --- media --------------------------------------------------------------------------------------
    derived_media: bool = Field(
        False,
        description="Allow browser-playable MP4 remuxes/thumbnails in derived_dir (BUILD-SPEC Q3). Off by default.",
    )
    derived_dir: Path | None = None
    keep_audio: bool = Field(False, description="Cabin audio is dropped from derived media unless enabled")
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    min_video_bytes: int = 1_000_000

    # --- privacy ------------------------------------------------------------------------------------
    keep_street_address: bool = Field(
        False, description="Trip start/end street, house number and ZIP are dropped at ingest unless enabled"
    )

    # --- access -------------------------------------------------------------------------------------
    api_tokens: str = Field(
        "", description="Dev auth provider: comma list of token=subject. Empty = no API access."
    )
    auth_provider: str = "static"
    signing_key: str = Field("", description="HMAC key for signed media URLs (>= 32 random chars); random per process if unset")
    signed_url_ttl_s: int = 900
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.data_dir / 'opendrivedb.sqlite').as_posix()}"

    def resolved_derived_dir(self) -> Path:
        return self.derived_dir or (self.data_dir / "derived")


@lru_cache
def get_settings() -> Settings:
    return Settings()
