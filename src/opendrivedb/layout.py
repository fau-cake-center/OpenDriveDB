"""Naming rules of the dashcam collection, as found in Phase 1 (Docs/decisions/0002-recording-identity.md).

Layout:  ``<driver>/Video/<YYYY-MM-DD>/T<HHMMSS>000<C>00.asf``

* ``<driver>`` is a pseudonymous participant folder (some are combined IDs such as ``1003_1004``).
* ``<C>`` is the camera channel. 0 = driver-facing, 1 = road-facing by default; channels 2/3 are
  auxiliary and ignored. Per-driver overrides exist (one driver has its cameras swapped), so the mapping
  is data, never inferred from the filename alone.
* The date/time in the path comes from the device clock (not trustworthy: some clips carry RTC-reset years).
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

CLIP_RE = re.compile(r"^T(?P<hms>\d{6})(?P<mid>\d{3})(?P<ch>\d)(?P<tail>\d{2})\.asf$", re.IGNORECASE)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DEFAULT_CAMERA_MAP: dict[str, str] = {"0": "driver", "1": "road"}

# Device clock values outside this window are RTC resets, not real dates. They are *kept* and flagged.
PLAUSIBLE_FROM = dt.date(2018, 1, 1)
PLAUSIBLE_TO = dt.date(2026, 12, 31)


@dataclass(frozen=True)
class ClipName:
    driver: str
    date: str          # YYYY-MM-DD as in folder (raw)
    file: str
    hms: str           # HHMMSS as in file (raw)
    channel: str

    @property
    def clip_key(self) -> str:
        """Identity of one moment across cameras: driver/date/T<HHMMSS>."""
        return f"{self.driver}/{self.date}/T{self.hms}"

    @property
    def rel_path(self) -> str:
        return f"{self.driver}/Video/{self.date}/{self.file}"

    @property
    def started_at_raw(self) -> str:
        return f"{self.date} {self.hms[:2]}:{self.hms[2:4]}:{self.hms[4:]}"

    def local_datetime(self) -> dt.datetime | None:
        try:
            return dt.datetime.strptime(self.date + self.hms, "%Y-%m-%d%H%M%S")
        except ValueError:
            return None

    def date_plausible(self) -> bool:
        d = self.local_datetime()
        return d is not None and PLAUSIBLE_FROM <= d.date() <= PLAUSIBLE_TO


def parse_clip(driver: str, date: str, file: str) -> ClipName | None:
    m = CLIP_RE.match(file)
    if not m or not DATE_RE.match(date):
        return None
    return ClipName(driver=driver, date=date, file=file, hms=m["hms"], channel=m["ch"])


def parse_rel_path(rel_path: str) -> ClipName | None:
    parts = rel_path.replace("\\", "/").split("/")
    if len(parts) != 4 or parts[1].lower() != "video":
        return None
    return parse_clip(parts[0], parts[2], parts[3])
