# AUBOT Vision Live UI – isolated rollout and rollback

## What changes
- Live Monitor at port **8080** reuses the Warehouse visual language, camera grid/cards, fullscreen and shared PTZ widget.
- Original Warehouse at **8081** remains on its existing code, with its 2 AprilTag cameras, 25 slots and MQTT consumer untouched.
- Live operator/admin cookies and config remain separate. PTZ commands use the existing Live ONVIF backend.

## Deployment boundary
The release is staged in `/home/aubot/TungLamvsAprilTag-liveui-release-20261023`.
The original code and `/home/aubot/deploy-backups/pre-split-20261023-1535` remain intact.
The Live-only systemd drop-in overrides PYTHONPATH and ExecStart; no Warehouse unit is edited.
The existing Live config is read in place. No credential or user data is copied to the release.

## Activate (from Vision PC terminal after test completion)
```bash
sudo bash /home/aubot/TungLamvsAprilTag-liveui-release-20261023/deploy/upgrade-live-ui-root.sh
```
The script backs up the original Live unit, checks Warehouse before/after, restarts only Live and automatically restores Live on failed health checks.

## Roll back
```bash
sudo bash /home/aubot/TungLamvsAprilTag-liveui-release-20261023/deploy/rollback-live-ui-root.sh
```
This removes only the known Live-specific drop-in and restarts only the Live service.

## Acceptance checklist
1. `http://192.168.1.160:8080/` uses the AUBOT Vision theme; grid and single-view/next-prev work.
2. The three Live cameras show distinct status; unavailable camera 5 does not block others.
3. PTZ panel is shown only for a configured Live camera with an active stream; actual pan/tilt must be observed while holding an arrow and confirmed stopped on release. Camera 4 has no zoom; camera 5 unavailable.
4. Operator cannot toggle the Live engine. Warehouse `http://192.168.1.160:8081/` still runs 2 AprilTag cameras, retains 25 slots, and MQTT consumer has no behavior change.
5. Observe logs/latency in sustained usage; physical PTZ movement and camera 5 recovery cannot be certified by unit tests alone.
