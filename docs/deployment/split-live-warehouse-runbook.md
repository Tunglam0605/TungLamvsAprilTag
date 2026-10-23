# Runbook: split Live Monitor / Warehouse Vision

## Scope and safety

- One Git repository, **two processes**, two isolated camera ownership sets.
- `8080`: Live Monitor, RTSP preview + ONVIF PTZ. No AprilTag slot state and no MQTT.
- `8081`: Warehouse Vision, AprilTag/bit matching + slot state/history + MQTT/FMS.
- Both HTTP servers can stay online while their separate capture/publisher engine is OFF.
- No migration command in this runbook stops, restarts or modifies the legacy
  `tunglam-apriltag.service`. Do not use its writable production directory as
  the staging checkout.
- Port `8080` is already used by the legacy combined service on the Vision PC.
  **Never run the new 8080 service until a maintenance cutover is approved.**

## Staging, without affecting production

1. Check out `feature/split-live-warehouse-20261023` in an isolated, separately
   owned directory, e.g. `/opt/tunglam-apriltag-split` (not the current symlink).
2. Install Python requirements in a new local `.venv`. Keep credentials out
   of Git; place the existing operator/admin tokens in an owner-restricted
   `EnvironmentFile` or systemd service environment. Variables:
   `APRILTAG_WEBUI_TOKEN` and `APRILTAG_CAMERA_ADMIN_TOKEN` (must be distinct).
3. Make a verified, permission-preserving **copy** of the combined monitoring
   config into the isolated staging tree. Never edit the original config.
4. From the staging project directory, inspect the dry run:

   ```bash
   python -m tunglam_apriltag.runtime.split_config \
     --source config/monitoring.toml --output-dir config
   ```

5. Review camera roles and slot assignments. Create the two files only when
   both targets are absent and role validation succeeds:

   ```bash
   python -m tunglam_apriltag.runtime.split_config \
     --source config/monitoring.toml --output-dir config --write
   ```

6. Start a **staging HTTP port pair** so the combined production server can
   continue running:

   ```bash
   python -m tunglam_apriltag.runtime.live_main --config config/live.toml --port 18080
   python -m tunglam_apriltag.runtime.warehouse_main --config config/warehouse.toml --port 18081
   ```

   The commands above start WebUIs but **do not open camera streams** by
   default. The administrator can enable one engine at a time. For zero
   RTSP interference with the legacy process, use mock cameras during the
   first tests; only enable real capture during an approved testing window.

7. Verify without credentials in logs: authenticated status, engine transitions,
   role segregation, PTZ stop/release, watchdog/stale status, CPU/RAM/FD/thread
   counts, reconnects, camera frame age, detection FPS, MQTT cadence, and
   retention semantics. Make sure live camera capture does not create detector
   or MQTT workers, and warehouse does not claim any live camera.

## Controlled cutover (requires maintenance approval)

1. Record current legacy service config, release identity, unit, ports,
   process IDs and a verified backup/snapshot of warehouse history DB files.
2. Establish the FMS safety behavior for an engine stop. **Never leave a
   retained `EMPTY` state authoritative indefinitely** when the warehouse
   engine is OFF; consumers should treat stale telemetry as UNKNOWN/INVALID.
3. Verify `8081` is available. Stop the old combined service only in the
   agreed maintenance window. Start the two new services from the isolated
   staging directory with final ports `8080` / `8081`.
4. Enable camera processing engines individually after checking camera
   ownership and open RTSP sessions. Track low FPS, frame age and MQTT churn.
5. A failed validation calls for **rollback to the original unit and its
   untouched config/data**. Do not delete either data tree or overwrite the
   combined configuration during the rollback.

## Service-level controls

Once the staged units are installed and the port cutover is approved:

```bash
sudo systemctl start tunglam-live-monitor.service
sudo systemctl stop tunglam-live-monitor.service
sudo systemctl start tunglam-warehouse-vision.service
sudo systemctl stop tunglam-warehouse-vision.service
sudo systemctl status tunglam-live-monitor.service tunglam-warehouse-vision.service
```

The WebUI engine switches provide a second level of control: process stays
online for login and status, but camera and publisher workers are released.
Only an authenticated administrator may change engine state.

## Current limitations / pre-cutover gates

- Engine OFF is not yet persisted across process restarts. The supplied
  service units start with engine OFF intentionally; use admin activation
  after restart until a durable desired-state policy is approved.
- Existing warehouse interface retains its historically combined navigation;
  it should receive a role-only UI cleanup after behavioral regression testing.
- Camera stream smoothness and ONVIF latency require measurement on real
  hardware; API unit tests alone cannot certify real-time performance.
- The warehouse MQTT stale/offline contract and history DB transfer must be
  verified with downstream FMS before production cutover.
