# Live Monitor 8080 — viewer/operator and camera-admin release

Candidate code: isolated Live-only release at
`/home/aubot/warehouse-live-roles-release-20261026/src`.

## Access model

| Operation | Viewer/operator password | Admin password |
| --- | --- | --- |
| Watch, select Live cameras, layout and playback quality | Yes | Yes |
| PTZ pan/tilt/zoom/stop on authorized configured Live camera | Yes | Yes |
| Inspect RTSP URL, username, password | No | Never echoed by API or UI |
| Add/edit/delete Live camera, FPS, ONVIF and enable/disable | No | Yes |
| Enable/disable global Live engine | No | Yes |

Viewer can unlock an administrator session with the second password, then lock
admin without ending the viewer session. Admin session lifetime is server-side,
and both UI and API recheck privileges. Camera connection fields remain masked;
a blank source during edit preserves the existing RTSP URL/secret. Credential
sources are never logged or returned by the administration endpoints.

A camera save is validated, serialized to the dedicated Live TOML with bounded
backups, and reconciles worker instances without restarting the Warehouse
service. An optimistic revision protects against two simultaneous editors.
If the worker apply fails, the old config is restored. In-flight PTZ is stopped
before removing/retargeting a camera.

## Safe rollout

Preflight as `aubot`, without sudo:

```bash
bash /home/aubot/warehouse-live-roles-release-20261026/deploy/live-roles-cutover-root.sh --check
```

Apply requires an interactive administrator authorization on Ubuntu Vision PC:

```bash
sudo bash /home/aubot/warehouse-live-roles-release-20261026/deploy/live-roles-cutover-root.sh --apply
```

It checks the exact currently deployed Live override, Live/Warehouse
readiness and pure-Live config ownership, backs up the Live override and
`live.toml` under `/home/aubot/deploy-backups/pre-live-roles-*`, then changes
only the Live code path and restarts only Live 8080. If health fails, it rolls
the Live override back automatically. It refuses a changed/unknown baseline.

Rollback command with the exact backup path printed by apply:

```bash
sudo bash /home/aubot/warehouse-live-roles-release-20261026/deploy/live-roles-cutover-root.sh --rollback /home/aubot/deploy-backups/pre-live-roles-YYYYMMDDTHHMMSSZ
```

Rollback restores prior Live code but intentionally never overwrites a
subsequently modified Live camera config automatically. A raw config backup containing camera credentials is stored root-only
(mode 0600) if manual data recovery is required; do not share it.

## Physical acceptance (before considering release complete)

1. Viewer login on port 8080: see 3 Live cameras, select/hide/show, PTZ move and STOP work; cannot access settings or power controls.
2. Wrong second password cannot elevate; correct password reveals management.
3. Admin can inspect safe metadata, edit a designated test camera, and save a reversible change. Camera RTSP password is never returned to the browser.
4. Try disabling/re-enabling only an approved test Live camera; healthy streams remain responsive and camera worker status updates.
5. Lock admin: viewer playback and PTZ keep working, all admin controls disappear.
6. Warehouse port 8081 retains its 2 recognition cameras, 25 slots, SQLite, and MQTT; no Warehouse restart.
7. Soak test Live browser stream FPS/latency and camera/PTZ response on actual hardware. **Improvement of low FPS is a separate performance task** and is not guaranteed by this permission release.

Code-level verification: `pytest -q`, `node --test tests/js/*.test.mjs`,
`git diff --check`. Production config and services are not modified until
the explicit cutover.
