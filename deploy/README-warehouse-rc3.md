# Warehouse WebUI RC3 — real-camera acceptance (2026-10-26)

This release stages the consolidated Warehouse UI on top of the **currently active** Python source overlay. It intentionally does not deploy the feature branch's newer Live Monitor backend. It changes neither the camera TOML, SQLite files, MQTT integration nor Live service.

## Verified inputs

- Candidate source: `/home/aubot/warehouse-webui-rc3-20261026/src`
- Active production source: `/home/aubot/warehouse-opt-7839e97/src`
- Current release / Python environment: `/home/aubot/TungLamvsAprilTag-split-current`
- Verified backup: `/home/aubot/deploy-backups/warehouse-webui-20261026-hWFZZFSx`
- Credentials staging: `deploy/.env` (mode 0600, ignored by Git).
- Existing systemd 99-senior-rc override and root-only `/etc/tunglam-apriltag/webui.env` are **not modified**.
- Backup includes both SQLite online snapshots (quick_check OK), adaptive-empty-references.json, event recorder, active source, base release src/config and service unit/drop-in. The 315 MB virtual environment is retained in the unchanged original release and is not duplicated.

## Operator commands on Ubuntu Vision PC

Read-only preflight:

```bash
bash /home/aubot/TungLamvsAprilTag-warehouse-opt-20261024/deploy/warehouse-rc3-cutover-root.sh --check
```

Expected: `WAREHOUSE_RC3_PREFLIGHT_OK`.

Owner-authorized production cutover:

```bash
sudo bash /home/aubot/TungLamvsAprilTag-warehouse-opt-20261024/deploy/warehouse-rc3-cutover-root.sh --apply
```

This adds **one later-order Warehouse-only** systemd drop-in, installs the two requested access codes in a separate root-only 0600 file, daemon-reloads and restarts **only** `tunglam-warehouse-vision.service`, then checks HTTP and both roles. Failure triggers automatic rollback of the new drop-in and environment file without touching runtime data.

Warehouse acceptance URL: `http://aubot-tech.local:8081/`.

If physical-camera, 25-slot grid, camera-shift warning, adaptive alignment, history images or MQTT evidence is wrong, run:

```bash
sudo bash /home/aubot/TungLamvsAprilTag-warehouse-opt-20261024/deploy/warehouse-rc3-rollback-root.sh
```

Expected: `WAREHOUSE_RC3_ROLLBACK_OK`.

## Outstanding acceptance evidence

- Viewer can log in, read the 25-slot grid/camera views/history, but cannot change settings via API.
- Admin can log in and view configuration; no camera settings need to be written merely to test this build.
- The two existing recognition cameras remain online with correct roles and no second capture process.
- Runtime drift warning and compensating ROI alignment still behave independently.
- MQTT payload format, deduplication, engine uptime and camera-frame age remain stable.
- Live 8080 PTZ joystick remains operable for Viewer (no Live cutover).
- No JavaScript console errors on desktop/mobile.

Previously run: Python Warehouse-targeted suite 719 passed, 6 skipped; Node.js 30 passed. New Live tests require an unrelated newer Live source and are excluded from the Warehouse-targeted suite; this is documented, not hidden.
