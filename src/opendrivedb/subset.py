"""Subset manifests: the explicit, reviewable list of what an instance indexes and serves.

A manifest is YAML kept *outside* the repo (it names participant folders and device IDs):

```yaml
name: dev-subset-v1
created: 2026-11-27
selection: "clean days: both cameras for every clip, no stub files, every trip that day has video"
drivers:
  - driver: "D001"
    device_callname: "TMU000"          # telemetry device; omit if unknown (video-only)
    link_method: statistical_time_match # how driver<->device was established
    link_evidence: "z=42.9"
    camera_map: {"0": driver, "1": road} # optional per-driver override
    days: ["2023-08-05", "2023-08-22"]
```
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .layout import DEFAULT_CAMERA_MAP


@dataclass
class SubsetDriver:
    driver: str
    days: list[str]
    device_callname: str | None = None
    link_method: str | None = None
    link_evidence: str | None = None
    camera_map: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_CAMERA_MAP))


@dataclass
class Subset:
    name: str
    drivers: list[SubsetDriver]
    selection: str = ""
    created: str = ""

    def driver(self, driver_id: str) -> SubsetDriver | None:
        return next((d for d in self.drivers if d.driver == driver_id), None)

    def to_yaml(self) -> str:
        doc = {
            "name": self.name,
            "created": self.created or dt.date.today().isoformat(),
            "selection": self.selection,
            "drivers": [
                {k: v for k, v in d.__dict__.items() if v not in (None, [], {})} for d in self.drivers
            ],
        }
        return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def load_subset(path: Path) -> Subset:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    drivers = []
    for d in raw.get("drivers", []):
        cam = {str(k): str(v) for k, v in (d.get("camera_map") or DEFAULT_CAMERA_MAP).items()}
        drivers.append(
            SubsetDriver(
                driver=str(d["driver"]),
                days=[str(x) for x in d.get("days", [])],
                device_callname=d.get("device_callname"),
                link_method=d.get("link_method"),
                link_evidence=None if d.get("link_evidence") is None else str(d.get("link_evidence")),
                camera_map=cam,
            )
        )
    return Subset(
        name=str(raw.get("name", Path(path).stem)),
        drivers=drivers,
        selection=str(raw.get("selection", "")),
        created=str(raw.get("created", "")),
    )
