# Warehouse Vision / Live Monitor — architecture evolution (2026-10-24)

## Purpose and invariants

Incrementally improve maintainability and 24/7 operational safety without rewriting the
already-deployed image-recognition algorithms, 25-slot state machine or MQTT contracts.

**Deployment baseline:** two independently supervised systemd services:
- Live Monitor (:8080): 3 RTSP cameras, demand-driven color preview and ONVIF PTZ.
- Warehouse Vision (:8081): 2 RTSP/AprilTag cameras, 5 x 5 slots, occupancy FSM,
  evidence/history and MQTT integration.
- The legacy combined service is disabled. Live and Warehouse have independent sessions
  and camera ownership. No cross-role configuration persistence.
- Existing deployment **must not be modified by an unqualified refactor**.

## Present data flow

```mermaid
flowchart TD
    L["Live HTTP :8080"] --> LS["LiveMonitorService"]
    LS --> LM["CameraMonitorManager — live cameras"]
    LM --> LV["Low-rate liveness capture"]
    LM --> LP["On-demand color preview"]
    LS --> PTZ["ONVIF PTZ controller"]
    W["Warehouse HTTP :8081"] --> WA["WebUiApplication"]
    WA --> WM["CameraMonitorManager — warehouse cameras"]
    WM --> DET["AprilTag / bit-match evidence"]
    DET --> FSM["SlotStateEngine — 25 slots"]
    FSM --> MQTT["OutputPublisher — MQTT/FMS"]
    WA --> DB["SQLite audit/history"]
```

A Live worker currently uses a grayscale liveness RTSP session and, when watched, an
additional color RTSP session. Both processes reuse the general camera manager. Therefore
the two roles are isolated at process/service level but **not yet independent implementations**.
The 2+3 camera count is the configured baseline, not evidence that every RTSP endpoint
was healthy during this audit.

## Reviewed findings, in order of engineering priority

| Priority | Finding | Production risk | Action |
|---|---|---|---|
| P0 | Watchdog-created `CameraWorker` lost `_adaptive_reference_store` that initial start received. | Persisted adaptive bit-match references could be unavailable after worker reconnect. | Fixed in *development only*, with red/green regression. |
| P1 | Importing Live CLI transitively imported Warehouse `WebUiApplication` through `webui.py` to obtain token helper. | Startup coupling, dependency load and testing complexity. | Fixed in *development only*: `web/auth_config.py` is dependency-light and legacy symbol re-exported. |
| P1 | `camera/manager.py` has ~2,400 lines covering worker capture, processing, telemetry and manager orchestration. | High change blast radius, difficult concurrency reasoning. | Separate roles in small behavior-preserving PRs; maintain compatibility exports. |
| P1 | `web/application.py` has ~2,500 lines covering auth, persistence, warehouse fusion, output and history coordination. | Lock-order risk, configuration transaction regression. | Extract application services around existing locks and methods; no FSM rewrite. |
| P1 | Live video on-demand may use a second RTSP session beside liveness. | Camera connection limits, bandwidth, decode cost and divergent health/preview status. | Benchmark camera 3/4/5 first; evaluate single shared capture vs dual-demand capture. |
| P1 | `ThreadingHTTPServer` accepts long-lived MJPEG/SSE connections with no explicit application-level client cap. | Many tabs can increase threads, file descriptors, network I/O. | Add bounds, per-camera subscriber telemetry and graceful release tests. |
| P1 | `fps` on Live status derives from liveness processing, not the on-demand color presentation cadence. | Operators can misinterpret streaming performance. | Publish distinct `health_fps`, `preview_fps`, `frame_age_ms` with timestamps, backward-compatible. |
| P2 | Warehouse HTTP and Live HTTP duplicate request validation, headers and authentication adapters. | Security fixes could diverge. | Share small stateless HTTP policy utilities, not role-specific session stores. |
| P2 | Large frontend modules (`camera-detail.js` ~2,460 lines; `warehouse.js` ~1,275). | More UI regression when editing PTZ/ROI/history. | Split by focused UI controllers, keep one camera-stream/PTZ implementation. |

## Target responsibilities

```text
runtime/
  live_main.py           # CLI + compose live dependencies only
  warehouse_main.py      # CLI + compose warehouse dependencies only
web/
  auth_config.py         # shared pure environment credential validation
  security.py            # session policy, role scopes stay independent
  http_policy.py         # future header/body validation, no business rules
live/
  service.py             # Live-only orchestration and camera projection
  ptz_safety.py          # move/stop ownership, deadlines and stop-on-close
camera/
  capture.py             # source lifecycle, latest-frame ownership
  preview.py             # bounded subscriber/JPEG queue
  health.py              # stale, frozen and reconnect policy
  recognition.py         # warehouse-only AprilTag/bit-match execution
  supervisor.py          # restart and adaptive performance
  manager.py             # compatibility facade during migration
warehouse/
  state_engine.py        # pure occupancy behavior remains authoritative
  observations.py        # evidence validation and fusion
  application_service.py # transactional business coordination
integrations/
  mqtt.py                # existing FMS output contract, extracted only if needed
```

This tree is a **target ownership map**, not a directive to create files with empty
classes or duplicate implementations. A module should be extracted only when a testable
responsibility boundary exists. Maintain public Python symbols and HTTP/MQTT payloads
while moving callers gradually.

## Refactor sequence (narrow changes with quality gates)

1. **Safety and import boundary (in development).**
   - Preserve adaptive reference store during reconnect; regression must fail pre-fix.
   - Live CLI must not import Warehouse application at module import time.
   - Preserve legacy `webui_access_tokens` API and independent service config.
   - Run targeted tests, all Python tests and Ruff for touched files.
2. **Characterization tests and telemetry.**
   - Freeze slot transition, fault-to-UNKNOWN/FAULT, seven-day evidence and MQTT
     publication semantics. Snapshot representative FMS payloads.
   - Record 5-camera performance baseline: RTSP sessions, capture/preview FPS, p50/p95
     frame age, CPU, RSS, reconnect count, open file descriptors.
   - Explicitly verify STOP follows any in-flight MOVE, including logout, tab closure,
     engine stop and camera/network failure.
3. **Camera split.**
   - Isolate source lifecycle and health supervisor before any recognition changes.
   - Use a per-camera latest-frame buffer, bounded delivery and no unbounded backlog.
   - Compare single shared Live RTSP source against dual-demand source on real camera
     hardware; choose from CPU, latency, stream stability and camera session limits.
4. **Warehouse application split.**
   - Keep one serialized config transaction owner and define lock order.
   - Move query projections and audit handlers into stateless services first.
   - Preserve FSM, MQTT topic and payload byte/semantic contracts, and history DB schema.
5. **Web and operational hardening.**
   - Separate route dispatch, authorization and streaming transport.
   - Add MJPEG/SSE connection limits, drop-oldest backpressure and stale-stream counters.
   - Reduce frontend bundles by concern, without duplicating CameraStreams or PTZ.
6. **Release and acceptance.**
   - Stage in a versioned directory, run tests and shadow/isolated smoke.
   - Run real-camera/PTZ and consumer-side MQTT acceptance before production cutover.
   - Deploy one service at a time with immediate rollback script; keep Warehouse
     availability uninterrupted during Live-only deployments.

## Acceptance checklist

- [ ] Full unit/integration tests green, no newly skipped tests, touched modules lint clean.
- [ ] 3 Live and 2 warehouse cameras independently managed; RTSP recovery tested.
- [ ] 25 mapped slots preserved; stale/offline camera never causes false occupancy.
- [ ] MQTT `status/json`, `status/bits`, `alerts/json` change/heartbeat behavior
      and downstream consumer verified, including a short network outage.
- [ ] PTZ pan/tilt moves physically for capable cameras; STOP on release/blur/stop
      verified on-device; unsupported models fail visibly and safely.
- [ ] Latency and CPU/RSS/FD measurements compared with the recorded baseline;
      no unbounded growth in a 24-hour soak.
- [ ] Restart, config reload, power recovery and rollback tested with real services.
- [ ] Releases and versioned assets have a traceable commit/hash and explicit owner.

## Current stage

Stage 1 (development branch `feature/live-ui-warehouse`, commit `3072983`):
reconnect retains adaptive reference dependencies; Live CLI auth imports no
Warehouse application module. The legacy auth API remains available.

Stage 2 (development branch only, behavior-preserving extraction):
- `camera/status_projection.py` projects the existing status JSON contract from
  captured config/snapshot/health/performance inputs without touching workers.
- `CameraMonitorManager._make_worker()` is now the single worker construction
  path for both startup and watchdog restarts. Durable adaptive references,
  detector allocations, processing policies and callbacks follow both paths.
- `tests/test_camera_manager_decomposition.py` characterizes response fields,
  credential redaction, no-worker projection and factory dependencies.
- The full test suite reports **669 passed, 6 skipped**; full Python-source
  Ruff check and `git diff --check` passed before committing this stage.

Stage 3A (development branch only, capture/processing policy isolation):
- `camera/capture_policy.py` owns liveness-vs-recognition source options and
  the non-queued FPS publication gate. Each source connection owns a fresh
  `CaptureOutputPacer` so reconnect never inherits the old frame deadline.
- `camera/processing_rate.py` owns the per-processing-loop FPS rate window,
  retaining the existing one-second samples and EWMA coefficient.
- Shared/external preview selection continues to be owned by CameraWorker;
  duplicated color-preview constructor paths for Live and grayscale Warehouse
  cameras were collapsed without adding any RTSP connections.
- New focused tests cover Live grayscale source settings, Warehouse BGR/gray
  settings, jitter/early skips, backend-capped sources, reconnect pacing,
  and independent processing rate windows. Legacy capture/supervision/
  preview tests remain mandatory quality gates.

Stage 3B (development branch only, bounded frame ownership):
- `camera/frame_mailbox.py` owns the one-slot newest-frame handoff,
  condition wakeups, calibration copies and capture-finished signal.
- `CameraWorker` retains source-session generation ownership, frame health
  and detector callbacks; reconnection clears the mailbox under the same
  generation lock. Preview's `_frame_ready` and `_latest_frame` compatibility
  aliases remain while callers are migrated.
- New tests cover overwrite/drop-oldest, session clear, copy isolation,
  stop/finish wakeups and worker alias compatibility.
- Full test suite: **682 passed, 6 skipped**; full Python Ruff clean.
  No runtime config, source capture timing or production service was changed.

Stage 4A (development branch only, stateless operator projections):
- `web/operator_projection.py` owns the allow-lists for operator configuration
  and public camera/warehouse status; `WebUiApplication` retains the legacy
  `project_status` interface and the admin diagnostic response identity.
- Security regression tests reject leaked RTSP credentials, detector references,
  MQTT secrets and nested debug geometry from operator responses.
- Full tests: **685 passed, 6 skipped**; Python Ruff clean.
  Warehouse FSM, MQTT contracts, persistence and runtime services remain intact.

**Not yet accepted in production:** the planned five-camera performance
baseline, physical PTZ stop/move validation, 25-slot state and consumer-side
MQTT acceptance, 24-hour soak and coordinated failover/rollback exercise.
No production service, live camera configuration, warehouse slot database or
MQTT consumer was changed by these three development refactor stages.
JavaScript was not modified; Node.js is unavailable on the Vision PC shell
for additional JS checks.

## Stage 4B — monitoring projections (2026-10-24)

- `web.monitoring_projection` owns pure allowlisted camera health and metrics
  views; the HTTP application collects camera snapshots and lock-protected
  safety counters, then delegates camera payload formatting.
- The age calculation is clock-clamped and retains the existing public metrics
  schema and processing-FPS fallback. A compatibility `_age_ms` wrapper remains
  in `application.py` so legacy callers are unaffected.
- Security tests verify camera RTSP URLs and reference paths cannot leak through
  the health or operational-metrics projections; no camera I/O happens here.
- RED tests observed before implementation; 111 targeted tests then **688 passed,
  6 skipped** in the full suite; Python Ruff and `git diff --check` clean.
- Stage 4B remains **development-only**; the production service and runtime
  configuration have not been changed. Physical ONVIF PTZ, real 5-camera
  performance, 25-slot state, MQTT consumer and 24-hour soak acceptance remain
  release gates rather than assumed passes.

## Stage 5 — bounded ONVIF discovery and transient failure recovery (2026-10-24)

- ONVIF capability lookup now uses one discovery lock **per camera**: multiple
  Live browser sessions coalesce cold-cache discovery for the same camera but
  different cameras remain independent.
- Transient `onvif_unavailable` is cached for five seconds instead of the
  successful 30-second TTL; a temporarily slow or offline camera can recover
  without retaining an old failure. Failed-authentication and other stable
  failures retain the longer TTL to avoid credential retry storms.
- Cache expiry starts when discovery finishes, not before multiple SOAP steps.
- TDD covers transient recovery, same-camera concurrent discovery and
  authentication backoff. Physical movement was **not** triggered.
- Read-only ONVIF probe of the current Live config: camera-xuong-3 advertised
  pan/tilt and zoom; camera-xuong-4 succeeded on one subsequent retry after an
  earlier unavailable result; camera-xuong-5 could not reach ONVIF on its
  configured port. This is a diagnostic snapshot, **not a PTZ move acceptance**.
- Production services remained untouched: port 8080 HTTP 200, port 8081 HTTP
  302 (login redirect), both systemd units active at last observation.

## Stage 6 — self-healing demand-driven color preview (2026-10-24)

- Dedicated live-color preview capture now uses bounded exponential retries
  (1, 2, 4, 8, then max 16 seconds) after successive errors instead of fixed
  one-second retries. First successful frame or disappearance of viewers resets
  the backoff.
- Identical camera failure warnings are throttled to once per 60 seconds
  while the preview remains unavailable, reducing log growth during 24/7 use.
- The wait is interruptible through the existing client-change/shutdown wake
  event. Source construction failures are now caught by the same retry policy,
  rather than terminating the preview supervisor thread permanently.
- New tests cover delay cap, log throttling and recovery from source factory
  failure; original demand-only capture test remains unchanged.
- This is development-only; log reduction for the deployed camera-xuong-5 will
  take effect **only after qualified release cutover**, not immediately.

## Stage 7A — bounded Live MJPEG admissions (2026-10-24)

- New `web.preview_stream_limit.PreviewStreamLimiter` provides camera-scoped,
  thread-safe lease accounting. Live MJPEG permits four parallel viewers per
  camera; a fifth receives HTTP 429 without adding a preview subscription.
- All paths return the admission slot, including failed stream registration,
  connection errors and normal closure. Camera A's limit does not block B.
- Service-side preview demand accounting and Warehouse recognition/MQTT are
  unchanged. HTTP admission is distinct from RTSP source ownership; this
  prevents unbounded MJPEG client fan-out without adding camera decode streams.
- RED/GREEN tests include 20 parallel admissions and a real HTTP handler with
  four blocked registrations plus a rejected fifth request.
- Warehouse HTTP streaming still needs its own bounded admission review; this
  limit currently covers only Live's isolated :8080 handler.
