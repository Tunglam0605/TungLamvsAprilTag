# Separate Live Monitor and Warehouse Vision — Design (2026-10-23)

## Intent
One GitHub repository produces two **independent processes**, configurations, WebUIs, health endpoints, and systemd units. The goal is to operate warehouse recognition 24/7 without having preview/PTZ failures or unnecessary live-camera decode consume its workers, and vice versa. The approved final URL allocation on the Ubuntu Vision PC is **Live Monitor :8080**, **Warehouse Vision :8081**.

## Existing system
The production `tunglam-apriltag.service` currently owns port 8080. A single `WebUiApplication` and `CameraMonitorManager` compose warehouse/AprilTag, RTSP preview, PTZ, MQTT, settings and sessions. `CameraConfig.role` distinguishes `warehouse_vision` from `live_monitor`, but does not isolate process failure or resources. Current deployment includes warehouse cameras `fasd` and `getahgeta` and live cameras `camera-xuong-3/4/5`. There are 25 warehouse slots. Preserve these exact camera identities and slot bindings at cutover.

## Approved approach and alternatives
- **Selected:** one repository, a shared in-process `camera_core` package, two applications and two systemd units. Allows independent lifecycle/release while keeping one versioned transport implementation.
- Rejected: two GitHub repositories, as the user explicitly wants one repo and shared maintenance.
- Rejected: one process with role-specific WebUI pages/toggles, because a stuck decoder/worker and process crash can still affect both roles.

## Runtime boundaries
- `camera_core` owns transport/open/read/release, watchdog, health, latest-only preview, reconnect and shared immutable camera metadata. It starts no global threads or RTSP sessions on import.
- `live_monitor` owns ONLY live-role camera configs, RTSP workers, MJPEG/web previews, camera directory, ONVIF PTZ, role/session authentication and its admin runtime switch. There is **no AprilTag detector, slot state engine, warehouse history or MQTT publisher** in its application lifecycle.
- `warehouse_vision` owns ONLY warehouse-role cameras, AprilTag/bit-match, ROI and commissioning, slot fusion, history and MQTT/FMS. It has no PTZ controls, no live-role workers.
- The two apps have different config paths, log/history paths, credentials/session namespaces and listener ports. A camera ID must belong to exactly one app. No cross-process Python object, mutable singleton or implicit IPC.
- Proposed Python entrypoints: `tunglam-live-webui` and `tunglam-warehouse-webui`. Keep legacy `tunglam-apriltag-webui` as a temporary compatible command only until the controlled cutover.

## Separate on/off controls
There are **two tiers**:
1. Admin WebUI engine switch, separately persisted for each app: `STARTING`, `RUNNING`, `STOPPING`, `STOPPED`, `FAILED`. WebUI and authenticated configuration remain accessible while its worker engine is stopped. Stop is idempotent and releases FFmpeg pipes/processes, RTSP sockets, worker threads and preview subscriptions. Live stop invokes best-effort PTZ Stop before teardown. Start is idempotent and only constructs the app's own camera workers. State changes are serialized; no overlapping start/stop.
2. Independent systemd units `tunglam-live.service` and `tunglam-warehouse.service` for fully stopping the web process, auto-restart and boot enablement.

A stopped warehouse engine must never publish stale `EMPTY`/`OCCUPIED` as fresh evidence. The existing MQTT/FMS message schema must remain compatible; explicit offline/maintenance signaling, including retained-topic semantics, requires a tested contract with the FMS receiver before changing production topics. A stopped live engine must not leave PTZ motion active.

## Performance and failure containment
Each camera has exactly one capture owner and bounded latest-frame queues. No browser client creates an independent recognition RTSP connection. Separate camera counts, FPS, frame age, decoder faults, reconnects, CPU/RSS metrics, and worker state. Hardware HEVC/VAAPI capability is preserved; do not force software decoding. A camera/network outage is isolated to its app and must not destabilize the other. GPU/CPU resources are shared physically, so process separation is isolation, not an unlimited throughput guarantee.

## API and WebUI
Different HTML bundles with only role-relevant pages; no misleading camera-role dropdown. Authentication and CSRF protection apply to settings, PTZ and engine state mutations. GET status reports desired/actual state, timestamp and current resource counts. Switch POST/PUT actions are admin-only, validated, idempotent and return observable transition state.

## Non-goals
No redesign of slot occupancy/FSM/ROI/MQTT schemas, no camera password migration into Git, no model/algorithm replacement, no claim to repair unreachable camera 5 or broker disconnect merely by splitting the apps.

## Delivery and migration
1. Establish isolated branch and reproducible local/staging tests. Record production service hash/config and backup warehouse state; never commit runtime secrets.
2. Extract shared capture contract under characterization tests, without changing legacy behavior.
3. Add independent Live Monitor app and UI; test on temporary port **18080**, initially with engine OFF or dedicated non-production fixture so no double RTSP session with production.
4. Add Warehouse Vision app and UI; test on **18081** using replay/fixture or non-owning shadow evidence only. Verify 25 slots, health/fail-safe behavior, state/history persistence and MQTT contract.
5. Verify isolated stop/start, service crash/restart, authentication, resource release, PTZ stop, no stale states, 2/3 camera ownership, CPU/RSS, and rollback. Do not run camera-intensive concurrent soak while production owns the cameras.
6. Controlled cutover: migrate warehouse 8080 to 8081 first; verify behavior and persisted data; then release 8080 and start Live Monitor. Keep original unit/config and exact rollback steps until acceptance. Operations changing live ports/services require a separate explicit maintenance-window go-ahead.

## Acceptance
- Only live camera IDs appear in Live UI; only warehouse camera IDs contribute evidence to the warehouse app.
- Turning one engine OFF leaves the other processing and WebUI reachable. Resources of the stopped engine return to a bounded idle baseline.
- PTZ commands cannot target warehouse cameras, and unauthenticated users cannot change engine state.
- Warehouse FSM/ROI/MQTT outputs and persisted history are regression-compatible for identical replay input.
- Starting/stopping repeatedly creates no orphan ffmpeg processes or duplicated capture workers.
- Old 8080 warehouse remains in place until an authorized switch; failure has an executable rollback.
