# Live camera PTZ controls implementation plan

> Execute inline with executing-plans and test-driven-development. The user approved the design on 2026-10-09.

**Goal:** Let administrators enable PTZ for live cameras, then let authenticated operators steer enabled cameras using a joystick over the live preview.

**Architecture:** Extend the deployed version's existing ONVIF controller and live-monitor camera role. Persist an opt-in flag and ONVIF port, enforce them in the API, and use bounded ContinuousMove plus Stop. Develop against an isolated copy of `/opt/tunglam-apriltag`, because this repository's source predates the deployed live-monitor and ONVIF features. Preserve that baseline and deliver a reproducible deployment patch in this repository.

**Stack:** Python standard library, existing HTTP server, JavaScript modules, CSS, pytest and Node tests.

**Spec:** Approved chat design: checkbox in camera management, joystick on enabled live cameras, stop on release/route change/loss of focus, safe timeout and explicit connection errors. Crane `camera-xuong-5` has confirmed ONVIF pan/tilt support.

## Constraints

- PTZ defaults off and is restricted to enabled live-monitor cameras.
- Configuration requires camera administrator permission; movement requires an authenticated operator.
- Never expose camera credentials to the live UI or diagnostics.
- All moves have a camera-side two-second timeout; browser renewals are serialized.
- Back up touched production files and config before deployment; compare baseline hashes before replacing files.
- Do not overwrite local source with unrelated changes from the newer deployment.

## Tasks

- [x] Add failing tests for configuration round-trip/default-off, disabled PTZ rejection, nonfinite velocity rejection and serialized move/stop interaction.
- [x] Persist `ptz_enabled` and `onvif_port` in models, JSON and TOML. Validate live-only enablement and port 1–65535. Gate all PTZ API operations and include ONVIF protocol failures in safe HTTP errors.
- [x] Add checkbox and ONVIF port in the existing live-camera settings; preserve values on edits.
- [x] Add a focused joystick module with mouse/touch and keyboard controls. Probe capabilities only when opened, show errors, and stop on release, blur, hidden document, stream close and route change. Do not renew after failure.
- [x] Integrate joystick lifecycle with CameraStreams, preserve fullscreen/carousel behavior, and style accessible 44px controls.
- [x] Run existing ONVIF/config/camera-role/HTTP/security/frontend checks plus new behavior tests in a separate remote staging directory.
- [x] Review changed files, save the deployment patch and usage notes, back up production and deploy only touched files. Enable Crane PTZ without changing other camera settings and verify service/API/served HTML. Do not physically move the camera during automated verification.

Deployment note: package resolution revealed a separate runtime source symlink under `TungLamvsAprilTag-roi-commissioning-829ee0b`. Both source copies were updated and verified. Additional restarts were required to load the effective runtime source and clear the in-memory asset cache. No browser surface was connected, so actual rendering was not inspected; DOM-event tests and HTTP HTML/assets were verified.
