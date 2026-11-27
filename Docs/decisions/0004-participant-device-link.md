# ADR 0004: Participant ↔ device links

Status: proposed (gate), 2026-11-27

There is no crosswalk between participant folders and telemetry device callnames. Links are inputs
(subset manifest: `device_callname`, `link_method`, `link_evidence`) and stored in `device_link` as
evidence, never as fact. The dev subset uses links from statistical time matching (share of a
participant's clip start times inside a device's trips vs. a 40-shift date-randomised null, z-score).
A participant without a link is indexed as video-only (`NO_DEVICE_LINK` finding). Replace with the
official crosswalk when the study team provides it; re-ingest keeps IDs stable.
