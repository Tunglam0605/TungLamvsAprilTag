# Senior refactor RC2 — supervised real-hardware trial

Candidate: `/home/aubot/TungLamvsAprilTag-senior-rc2-20261024`.
The release worktree is detached at a tested Git commit and **does not include**
runtime credentials, camera config, MQTT persistence or Warehouse SQLite files.

## What switches

- `tunglam-live-monitor.service` (HTTP :8080, 3 Live cameras): Python package
  imports point to the candidate release.
- `tunglam-warehouse-vision.service` (HTTP :8081, 2 AprilTag cameras): Python
  package imports point to the same candidate release.
- Both units keep the existing Python virtual environment, ExecStart arguments,
  config paths and WorkingDirectory. The existing data symlink is not replaced.
- Only the new exact drop-in `99-senior-rc.conf` is installed for each unit.
  The prior Live `90-warehouse-themed-live.conf` remains installed underneath.

## Prerequisites and preflight (no restart)

Run on Ubuntu Vision PC:

```bash
bash /home/aubot/TungLamvsAprilTag-senior-rc2-20261024/deploy/senior-rc2-cutover-root.sh --check
```

All candidate tests and Ruff must pass. Ensure the camera/MQTT operator is
present for the maintenance window. Notify downstream consumers of an intended
Warehouse restart. Do not use this runbook to force an unverified release.

## Supervised cutover

```bash
sudo bash /home/aubot/TungLamvsAprilTag-senior-rc2-20261024/deploy/senior-rc2-cutover-root.sh --apply
```

The script confirms existing ports/units, creates a private timestamped
pre-cutover backup of the two runtime SQLite databases with online SQLite
backup + quick-check, and copies the two config TOML files. It then installs
candidate-only drop-ins and restarts Live then Warehouse. If restart or local
HTTP availability fails, it removes only the installed candidate drop-ins and
restarts both original services. It **never restores old DB snapshots over
newer runtime data automatically**.

A successful HTTP/systemd check confirms process startup only; it does not
prove all RTSP cameras, PTZ, occupancy states or MQTT consumers.

## Mandatory post-cutover acceptance

1. Read systemd process states and camera status: 3 Live, 2 Warehouse.
2. Verify Live grid/single view and independent color-preview freshness.
3. Physically confirm ONVIF movement **and stop** on a supported camera, with
   the operator supervising the camera's current view. No blind remote movement.
4. Confirm Warehouse grid: 5 rows, 5 columns, 25 unchanged slot IDs, stable
   evidence/timeouts and no spurious EMPTY transitions.
5. Verify MQTT downstream consumer receives expected topics/state changes with
   no repeated state flood. Reconcile any transition around restart.
6. Run a sustained monitoring soak, record per-camera FPS/frame age/latency,
   RSS/CPU, service restart counters and client disconnect recovery.
7. Compare metrics to the pre-cutover baseline, and record pass/fail with time
   and Git commit ID. Only then approve release as production baseline.

## Revert code only

```bash
sudo bash /home/aubot/TungLamvsAprilTag-senior-rc2-20261024/deploy/senior-rc2-rollback-root.sh
```

Rollback verifies the drop-ins match the known candidate, removes only those
files, reloads systemd and restarts both original unit definitions. Historical
data/config/backup remains unchanged. If an unexpected drop-in was modified,
rollback refuses to erase it and needs manual inspection.

**Known field diagnostics before release:** ONVIF capabilities were advertised
by camera-xuong-3; camera-xuong-4 succeeded intermittently, and camera-xuong-5
ONVIF was unreachable at its configured port during the observation. Physical
PTZ and consumer-side MQTT acceptance were not performed by the refactor tests.

## RC2 additional checks

RC2 includes bounded retry-on-transport-error for outgoing MQTT and additive `mqtt_retry_count` / `last_mqtt_retry_at` output diagnostics. QoS 1 can yield at-least-once duplicates if the PUBACK is lost; downstream consumers must tolerate duplicates.

Before accepting RC2, verify live downstream MQTT delivery, retry-counter trend and no repeated alert/status flood for unchanged warehouse slots. Camera 5 RTSP port 554 and ONVIF may be unreachable because of network/device configuration: do not claim a successful camera test from HTTP startup alone. Do not move physical PTZ without an operator watching and ready to stop it.

**Do not run the old `senior-rc-cutover-root.sh`: that script deploys the previous RC1 commit, not RC2.**
