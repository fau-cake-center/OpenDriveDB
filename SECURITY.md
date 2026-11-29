# Security — W1 draft

No application release exists and no supported-version policy, security response commitment, or dedicated reporting contact has been established. The official repository is not yet available. This document must be completed before a public release.

## Reporting a concern now

Do not post credentials, exploitable details, research videos, telemetry, or identifying dataset information in public issues or discussions. Use an existing private project communication channel to ask Carlos or the research lead for the appropriate security contact before sending sensitive details. No email address or GitHub private-reporting feature is claimed to be configured.

Once a private channel is confirmed, provide a minimal description, affected component/version if any, impact, and safe reproduction steps using synthetic data. Do not include live credentials or restricted files.

## Data and access boundaries

- Keep original data unchanged and in FAU-designated storage. Confirm permissions before making copies, especially on personal computers.
- Keep official data, private inspection reports, local credentials, and access links out of Git. Review staged changes even when ignore rules are present.
- Open-source code distribution does not grant dataset access or redistribution rights.
- Temporary authorization is intended. Existing requirements assign the authentication layer to FAU; the actual mechanism, expiry, revocation, resume behavior, and audit policy remain unresolved. Do not treat placeholder access logic as production security.
- If a secret is exposed, notify the responsible owner privately and arrange revocation/rotation; removing a file in a later commit alone does not remove exposure.

## Items to settle before release

Confirm a private reporting contact/process, responsible responders, supported versions, institutional data-handling requirements, authorization behavior and validation, and any logging/retention rules. These are pending decisions, not assurances that controls have been implemented.

## Controls implemented in the current code (feat/core-mvp)

These describe what the code does today; they are not yet an institutional security review.

- **Read-only originals:** the dataset is opened only through `LocalReadOnlyStorage`, which refuses writes; ingest
  records a sha256 per file and checks a size/mtime fingerprint of the selected files before and after the run. Docker mounts
  the dataset `:ro`.
- **No secrets in the repository:** `.env.example` contains empty values only. Tokens shorter than 16 characters or
  containing `change-me` are rejected; a missing or placeholder `ODDB_SIGNING_KEY` is replaced by a random
  per-process key. `docker-compose.yml` has no default database password.
- **Pluggable authentication:** `AuthProvider` protocol; the static token provider is for development, OIDC/SSO is a
  stub awaiting FAU's decision (BUILD-SPEC Q4).
- **Least privilege:** media and exports need an explicit, expiring grant (`opendrivedb access grant … --hours N`);
  every media-link, export and download request (allowed or denied) is written to `access_audit`.
- **Short-lived media links:** HMAC-signed URLs bound to the subject, default lifetime 15 minutes.
- **Privacy by default:** street, house number and ZIP are dropped at ingest; derived media (MP4/thumbnails) is off
  unless `ODDB_DERIVED_MEDIA=true`; audio is not kept by default; the API binds to `127.0.0.1`.
- **Data stays out of Git:** `.gitignore` excludes `.env`, databases, ASF/MP4, parquet, subsets, derived media, exports
  and inventories. Tests use only the synthetic generator.

## Deployment checklist

- [ ] Generate every secret: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
- [ ] Keep `ODDB_DATA_DIR` (database, subsets, derived media, logs) on FAU-approved storage outside the repository.
- [ ] Put TLS in front of the API before any access from another machine; do not expose it publicly.
- [ ] Issue grants with an expiry and revoke them when people leave (`opendrivedb access revoke`).
- [ ] Run `git status` before every commit; never commit inspection output that contains IDs or coordinates.
