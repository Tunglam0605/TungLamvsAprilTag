# Live PTZ controls — deployed 2026-10-09

The user-approved feature is installed on `aubot@192.168.1.160`. Camera Crane (`camera-xuong-5`, `10.1.159.132`) has PTZ enabled on ONVIF port 80. All other cameras retain the default disabled flag. Operators can hold directional joystick buttons, or use the arrow keys while a joystick button has focus. Release, focus loss, hidden tab, stream close, route change and closing the joystick all request Stop. ContinuousMove uses a camera-side two-second timeout.

## Use

1. Refresh the WebUI, preferably Ctrl+F5.
2. Camera management → select a camera → select Giám sát Live → check **Cho phép điều khiển hướng quay (PTZ)** → save. Set ONVIF port if the camera uses a port other than 80. ONVIF credentials come from the RTSP source.
3. Overview → Camera Crane → start Live → open the **PTZ** corner button → hold an arrow and release to stop.

The current Crane ONVIF response supports pan/tilt, with no continuous zoom. Cameras without pan/tilt show a connection/support message and keep the directional buttons disabled.

## Source baseline and artifacts

The local main checkout predates the deployed live-monitor role and ONVIF backend. To avoid importing unrelated deployment changes into main, implementation was made in an isolated copy of the deployed source. `live-ptz.patch` contains only this feature's code and regression tests against that deployment baseline. `live-ptz-overlay.zip` contains 13 tested source files, a hash manifest, and the installer. No live configuration, credentials or tokens are included.

The deployment has two distinct roots:

- `/opt/tunglam-apriltag` resolves to `/home/aubot/TungLamvsAprilTag-live-grid-20260916095945`; this holds the service virtualenv and active `config/monitoring.toml`.
- The virtualenv's installed `tunglam_apriltag` package is a symlink to `/home/aubot/TungLamvsAprilTag-roi-commissioning-829ee0b/src/tunglam_apriltag`. This is the effective runtime source and WebUI assets root.

Both source copies were updated. The installer checks exact original file hashes, refuses unrelated changes, validates configuration semantics, and defaults to a dry run. Existing source permissions are preserved. Backups are private.

For another installation with this exact baseline, extract the overlay and verify the runtime source path before applying:

```bash
/opt/tunglam-apriltag/.venv/bin/python -c 'import pathlib,tunglam_apriltag.camera.models as m; print(pathlib.Path(m.__file__).resolve())'
python3 overlay/deploy_live_ptz.py --bundle overlay \
  --root /home/aubot/TungLamvsAprilTag-roi-commissioning-829ee0b \
  --config-root /opt/tunglam-apriltag --enable-camera camera-xuong-5
```

To apply after a successful dry run, stop the service briefly, repeat the command with `--apply`, then restart the service. Use the actual roots returned by that installation. The bundle is deliberately not reapplied to already-modified source.

## Validation

- 206 Python tests passed for PTZ/config persistence, camera roles, HTTP, permissions/security, WebUI and architecture.
- 8 Node behavior tests passed for command serialization, failure/Stop, renewal, pointer and keyboard release, blur, hidden tabs, disposal and route disconnect.
- 5 stdlib tests passed for the installer: dry run, backup/application, drift rejection, live-only enablement, separate configuration root.
- Production operator login, redacted configuration, PTZ checkbox HTML and all new assets returned HTTP 200. Crane capability discovery confirmed `available=true`, `pan_tilt=true`.
- All 13 effective runtime source hashes match the bundle. Service is `active/running`, with no automatic restarts. All five cameras were online at final verification.
- No physical move command was sent during verification. Browser rendering could not be inspected because no browser surface was connected; DOM-event tests and served HTML/assets were verified.

Connectivity subsequently recovered. Operator login and Crane PTZ discovery were reverified. Browser rendering still could not be inspected because no browser surface was connected.

## Follow-up: hide recognition settings for Live cameras

At 12:41 on 2026-10-09, the camera detail lifecycle was corrected so the `live_monitor` role hides automatic scanning, ROI editing, detection overlays, the AprilTag debug controls/panel and their diagnostic heading. Connection, live preview, PTZ and camera enable remain visible. The cause was `open()` overwriting role-based visibility after `fillForm()`. Visibility is now reapplied at the end of `updateControls()`, including language refresh; warehouse cameras retain their recognition controls. No camera configuration was changed by this follow-up.

Three additional Node lifecycle tests cover opening Live, switching roles and creating a new camera. The resulting 11 Node tests and 52 frontend/architecture checks passed. Both deployed source copies were hash-verified; HTTP served the updated JavaScript with the expected hash, and the service is active/running. Operator PTZ capabilities for Crane were reverified after restart.

`live-settings-followup.patch` records the incremental UI fix; the full `live-ptz.patch` and overlay also include it. Before the follow-up, `camera-detail.js` was copied into private `ptz-backups/live-settings-20261009-124112` directories under both source roots.

## Follow-up: operator joystick visibility

At 12:48 on 2026-10-09, a user screenshot showed an active Crane live stream without PTZ. The frontend's `projectOperatorConfig()` allowlist discarded `ptz_enabled` even though the server's operator configuration included it. The allowlist now retains this safe boolean, and the local operator downgrade capability fallback includes `camera.ptz`. Credentials, ONVIF port and debug fields remain redacted.

A regression test runs the real frontend operator projection followed by `CameraStreams.updatePtz()`: it failed with zero joystick instances before the fix and passed with one after; PTZ-disabled cameras still produce none. The resulting 12 Node behavior tests and 55 frontend/architecture/RBAC checks passed. Both source roots were backed up under `ptz-backups/operator-ptz-20261009-124808`. Served app.js was hash-verified after restart, and operator Crane configuration/capabilities returned successfully. The full overlay now contains 14 source files, including app.js.

The implementation follows ONVIF [ContinuousMove and Stop](https://www.onvif.org/ver20/ptz/wsdl/).

## Backups and rollback

The deployment backups are:

- `/home/aubot/TungLamvsAprilTag-live-grid-20260916095945/ptz-backups/20261009-121319` — first source copy plus the original active configuration.
- `/home/aubot/TungLamvsAprilTag-roi-commissioning-829ee0b/ptz-backups/20261009-121444` — effective runtime source.

Stop the service before restoring both sets. Each `restore-manifest.json` records the original files and newly added files; restore the saved original files and remove only the added files listed as `existed=false`, then restart. These backups contain private configuration; keep their directory permissions at 700. Future installer runs also record absolute target paths for configurations held under a separate root.
