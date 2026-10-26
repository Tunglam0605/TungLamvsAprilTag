# Warehouse WebUI RC3: real-camera acceptance cutover — 2026-10-26

## Decision and constraints
User authorized real-camera testing, backup of the running production release, and Viewer/Admin access codes 1231/123123. Only Warehouse 8081 may change; Live 8080 must not restart. Short LAN access codes are an explicit user trade-off; preserve backend RBAC.

## Observed runtime and selected approach
The running Warehouse system service has WorkingDirectory and config via `TungLamvsAprilTag-split-current` (release `TungLamvsAprilTag-split-20261023-1535`), but a root-managed `99-senior-rc.conf` override points PYTHONPATH at `/home/aubot/warehouse-opt-7839e97/src`. This active overlay contains extra camera/frame-rate code absent from the nominal release, so the active overlay—not the old release nor the UI development tree—is the base for RC3.

Selected: copy that overlay to an immutable, user-owned RC3 directory, replace only the nine WebUI assets changed by `feature/warehouse-webui-consolidation-20261026`, run regression tests, then use a separately approved root operation to add a later-order service drop-in pointing to RC3 and a separate root-only EnvironmentFile containing the two requested codes. Keep original symlink, source, config, data and root secrets unchanged. Restart only `tunglam-warehouse-vision.service` once after staging and backup. Reverse by removing the new drop-in and restarting the same service.

Rejected:
- Repoint only the release symlink: the PYTHONPATH override would continue loading the old active source.
- Start a second processing service with the two production RTSP cameras: duplicate capture and MQTT traffic could affect the 24/7 pipeline.
- Replace the active root-owned overlay in place: rollback and atomicity would be compromised.

## Safety and validation
- Back up exact running release, active source overlay, service unit/drop-in, runtime TOML and transaction-consistent SQLite snapshots. Do not read or print the root-owned credentials file. Never mutate the production database.
- Stage RC3 in a new directory, not in the current release. Keep non-WebUI Python files byte-identical to the active overlay.
- Check WebUI assets and API ownership, 25-slot schema, cameras, drift/auto-compensation statuses, history, and Live PTZ regressions.
- Root-level deployment must be expressly approved through owner action because RWMCP's Linux sudo gate is unavailable. No attempts to bypass it.
- Cutover must preserve MQTT and camera roles, run bounded HTTP/smoke checks, record rollback triggers, and avoid touching Live.
