# Vision PC split deployment handoff (2026-10-23)

Status: **staged, not yet cut over**. The existing production service is untouched.

## Verified source and rollback

- Production at staging time: commit `bb4f925bd064ef16bb09d124e6b25896734e8f98`.
- New source: GitHub PR #16, commit `3d85f8bf44c83b032cb52d3e73d9fad5749d9ad3`.
- New release: `/home/aubot/TungLamvsAprilTag-split-20261023-1535`.
- New active-release selector (prepared): `/home/aubot/TungLamvsAprilTag-split-current`.
- Latest old-version backup: `/home/aubot/deploy-backups/pre-split-20261023-1535`. Verified compressed archives and SQLite online snapshots. Do not remove it.
- Old service and source symlink are unchanged for rollback: `tunglam-apriltag.service`, `/opt/tunglam-apriltag`.

## Smoke test already performed (engines OFF)

- Live Monitor `127.0.0.1:18080`: HTTP 200, 3 Live cameras, authenticated status, engine STOPPED.
- Warehouse `127.0.0.1:18081`: authenticated HTTP, 25 slots, engine STOPPED.
- Old production `127.0.0.1:8080`: HTTP 200.
- Generated `config/live.toml` contains 3 cameras, no warehouse slots, MQTT disabled.
- Generated `config/warehouse.toml` contains 2 cameras, 25 warehouse slots, MQTT enabled.
- Both new unit files pass `systemd-analyze verify`.
- Service units reuse existing root-only `/etc/tunglam-apriltag/webui.env` without copying credentials.
- Both new units are configured with `--auto-start` to resume capture on boot.
- All release `data` symlinks point to the shared persistent data directory. Never run legacy and Warehouse recognition engines concurrently.

## Planned maintenance cutover

Before running, coordinate the downstream MQTT/FMS consumer's behavior for temporary stale or unknown slot states. Stop any temporary smoke servers, allow a short camera interruption, and have local access for emergency rollback.

Execute **on the Vision PC**, from an administrator terminal:

```bash
sudo bash /home/aubot/TungLamvsAprilTag-split-current/deploy/cutover-root.sh
```

The script validates the verified backup and active old service, installs new units, stops/disables the old service, starts the two split services, checks HTTP health, and automatically attempts a service-level rollback if a step fails. It does not delete historical files.

## Immediate manual rollback if real-camera/MQTT validation fails

```bash
sudo systemctl disable --now tunglam-warehouse-vision.service tunglam-live-monitor.service
sudo systemctl enable --now tunglam-apriltag.service
```

Then check the 8080 legacy UI and MQTT consumer. The old production release and backup remain available.

## Validation after cutover

1. Visit `http://192.168.1.160:8080/`: 3 Live/PTZ cameras only, each smooth.
2. Visit `http://192.168.1.160:8081/`: 2 recognition cameras, 25 warehouse slots.
3. Confirm admin start/stop control is isolated to the associated engine.
4. Observe per-camera fps, frame age, processing latency and CPU/network load for >= 15 minutes.
5. Verify MQTT publishes once per genuine state transition and the consumer handles offline/stale states.
6. Confirm both services auto-recover after a controlled reboot (only at a later approved maintenance time).

Do not delete older backups until both real-camera and MQTT acceptance tests pass.
