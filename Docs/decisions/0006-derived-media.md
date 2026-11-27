# ADR 0006: Derived media for browser playback

Status: accepted for the dev subset only; wider use needs PI/FAU approval (Q3)

Browsers cannot play ASF. Clips are already H.264, so OpenDriveDB **remuxes** (no re-encode) to MP4 on
first request: `ffmpeg -i <original> -map 0:v:0 -an -c:v copy -t <valid_duration> -movflags +faststart`.
* `-t` drops the corrupt trailing timestamps (otherwise players report a 3-hour duration).
* Cabin audio is dropped by default (`ODDB_KEEP_AUDIO=false`).
* Output goes to `ODDB_DERIVED_DIR` (outside the repo and the official storage), written atomically.
* Disabled unless `ODDB_DERIVED_MEDIA=true`; media URLs are HMAC-signed, expire after 15 min, and every
  request is audited. Thumbnails (`.jpg`, 320 px) follow the same rule.
