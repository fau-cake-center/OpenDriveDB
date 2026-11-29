# ADR 0007: Status vocabulary and case codes

Status: proposed (gate), 2026-11-27

`gps_status`, `obd_status`, `imu_status` on every recording (BUILD-SPEC §2 rule 3: missing means missing):

| Status | Meaning |
|---|---|
| `present` | point-level series exists (no v1 parser produces this) |
| `summary_only` | the matched trip has endpoints (GPS) / sensor summary stats (OBD, IMU) |
| `not_found` | a trip matched, but this signal has no observations for it |
| `no_telemetry` | no trip matched the video, or the participant has no device link |
| `ambiguous` | reserved; ambiguous clips are not attached to any recording |
| `unreadable` | source exists but failed to parse |

Case code: A = GPS and OBD, B = GPS only, C = OBD only, D = neither (`summary_only`/`present` count as
available). Schema adaptation vs BUILD-SPEC §7.1: added `clip` (multi-camera moment), `device_link`,
`imu_status`, endpoint/bbox columns instead of `route` geography, `export_job`; `access_*` tables are kept
separate from record tables (no shared columns).
