# Warehouse-monitor architecture

## Runtime boundary

```text
Web/API
  -> WebUiApplication
    -> CameraMonitorManager + warehouse services
      -> camera sources / MQTT output
```

`warehouse` never imports `web`. HTTP, HTML and static assets do not contain
camera lifecycle or occupancy rules.

```text
camera/
  base.py             source contract
  source.py           OpenCV one-shot source
  ffmpeg_rtsp.py      FFmpeg RTSP one-shot source
  factory.py          source selection
  health.py           stale/frozen-frame evaluation
  models.py           camera config and snapshots
  manager.py          worker lifecycle, recognition and camera coordination
  preview.py          demand-driven MJPEG scheduling and evidence encoding
  detection_diagnostics.py
                      pure detector, bit-match and geometry projections
  reference_relocation.py
                      safe periodic full-frame reference scan

warehouse/
  models.py           physical slot grid
  slot_observer.py    EMPTY / OCCUPIED / UNKNOWN / FAULT evaluation

web/
  application.py      authenticated application service
  output_projection.py
                      pure WAREHOUSE_STATUS/ALERTS contract projection
  http.py             HTTP and MJPEG adapter
  security.py         session and rate-limit policy
  assets.py           allow-listed package assets
```

`CameraWorker` owns reconnect. Camera sources only open, read once and release;
there is no nested RTSP reconnect loop. `release()` is idempotent. FFmpeg source
termination closes its pipe so worker shutdown can unblock a read.
The FFmpeg rawvideo pipe is drained by one bounded reader per source. A frame
watchdog converts a live-but-silent FFmpeg process into an end-of-stream result,
terminates that process and returns control to the worker's independent retry
loop. This prevents a blocking pipe read from suppressing reconnect forever.

The production default is one BGR24 RTSP source per camera. Recognition and
WebUI preview share its latest frame, so opening a browser never creates a
second camera session or waits for another keyframe. Recognition may consume
the native 20/25 FPS cadence while the MJPEG presentation layer is capped at
15 FPS. `APRILTAG_RECOGNITION_TRANSPORT=gray8` explicitly enables the earlier
GRAY8 plus demand-driven color-preview experiment for controlled headless or
transport benchmarks; it is not the production default.

The camera package keeps coordination separate from low-rate presentation and
maintenance work. `CameraPreviewMixin` owns latest-only preview queues, client
accounting and JPEG profiles; it does not own capture or recognition state.
`detection_diagnostics.py` converts immutable recognition evidence into debug
payloads without mutating matchers. `reference_relocation.py` consumes fresh
full-frame samples through a narrow frame-provider protocol and only returns
relocation proposals; `CameraMonitorManager` remains responsible for telemetry
and the application remains responsible for the serialized config transaction.
Compatibility exports stay available from `camera.manager` while downstream
callers migrate, so this module split does not change the public Python or HTTP
contracts.

The application owns output sequence increments, runtime locking and MQTT
publisher lifecycle. `web/output_projection.py` receives an already selected
runtime snapshot and produces the two immutable FMS dictionaries. It has no
camera lifecycle, configuration persistence or broker side effects. This keeps
`WAREHOUSE_STATUS_V1` and `WAREHOUSE_ALERTS_V1` testable as contract projections
while the existing `WebUiApplication` methods remain compatibility wrappers.

The full AprilTag hot path uses one CPython C++ extension on both supported
platforms. It resolves `apriltag.dll` through Win32 on Windows and
`libapriltag.so` through `dlopen` on Linux, then calls the same compact ABI while
the GIL is released. Linux editable installs build the extension through
`setup.py`; initialization failures retain the pupil-apriltags ctypes backend as
an explicit compatibility fallback. Detector telemetry reports `cpp` or
`python-ctypes`, so deployment validation does not infer the backend from CPU
usage.

## Slot state contract

Every camera worker forwards every detected tag. Explicit slot registry views
and their ROIs determine which observations may influence a warehouse cell.
The relation is many-to-many: a slot may have zero or several camera views,
while one camera may own at most one ROI view for a given slot. Commissioning
one camera replaces only that camera's views and preserves all other cameras.
Deleting a camera follows the same ownership boundary: the client submits the
new camera collection and removes only views whose `camera_id` matches the
deleted camera in the same configuration transaction. Slot identity, tag IDs
and every other camera's views remain unchanged, so registry validation never
observes a dangling camera reference.
Full-frame scan may propose ROIs automatically. A manually drawn ROI with a
visible tag can be verified inside its crop. If goods hide the tag, the operator
may instead mark the expected tag boundary and assign a slot. The server derives
the family codeword and Tag ID from warehouse configuration and persists the
reference as `PENDING_VERIFICATION`; operators never type code bits.

Pending manual references are deliberately excluded from the per-slot healthy
view quorum and emit no occupancy evidence. A low-rate clean AprilTag decode
must confirm the expected ID and stable geometry before the worker marks the
view `RUNTIME_VERIFIED`. This allows installation behind current goods without
turning an unverified matcher miss into an `OCCUPIED` decision.

The processing stage supports two evidence producers without changing worker
ownership or warehouse fusion. `apriltag` retains full quad detection and ID
decode. Commissioned `bit_match` views cache family codewords, normalized scan
corners, homographies and sample indices, then emit directly associated slot
visibility evidence. Both paths feed `SlotObservation`; the existing
`SlotStateEngine` first validates finite monotonic capture/processing timestamps,
cross-checks declared frame age against their measured delta, and enforces the
configured age limit before buffering any observation. Invalid or stale evidence
is removed and fails safe before the FSM. The engine then lets fresh positive
evidence from any healthy camera win and requires fresh missing evidence from
every relevant healthy camera before the occupancy FSM may confirm `OCCUPIED`.

The configured detector mode is authoritative. A `bit_match` worker evaluates
the commissioned references it has and does not silently switch to `apriltag`;
assigned views that still lack a reference emit no evidence until commissioned.
For commissioned views, presence is the explicit absolute rule
`matched_bits >= bit_match_minimum_matched_bits` (default 18). The composite
confidence score remains diagnostic telemetry and does not gate presence.

The matcher also keeps a per-view translation offset for small camera vibration.
An aligned frame performs one cached perspective warp. When matched evidence is
lost, it searches two local 3x3 neighborhoods (bounded to 20% of the tag edge),
accepts only a material improvement, and reuses that offset on later frames.
Degraded-but-still-visible evidence is checked only every eight frames, avoiding
a continuous search when a tag is genuinely occluded. The runtime offset moves
only the live overlay and sampler; commissioned reference corners remain intact.
A clean observation also seeds a compact image template. If the printed marker
is later moved farther away, native OpenCV correlation relocates it anywhere
inside the same fixed ROI and the bit sampler verifies the candidate. Neither
the configured ROI nor the commissioned reference is rewritten at runtime.

### Geometry safety guard

Every commissioned `bit_match` view also owns a diagnostic-only
`GeometryGuard`. The high-rate bit matcher remains the occupancy evidence
producer. Once per second, a one-thread AprilTag detector independently measures
four clean corners (`Hamming == 0`) and compares them with the immutable
commissioning reference. Translation, rotation, scale, similarity residual and
ROI coverage are normalized by the reference tag edge so the same policy works
across camera resolutions.

Geometry states use confirmation hysteresis: `UNVERIFIED`, `OK`, `SUSPECT`,
`CHANGED` and `UNVERIFIABLE`. A missing full-detector result is
`UNVERIFIABLE`, not proof of displacement, because real goods can occlude the
tag. Only a confirmed `CHANGED` measurement blocks later negative bit evidence.
The affected camera/slot view is invalidated; another healthy view may still
confirm `EMPTY`, otherwise the slot becomes `FAULT`. Geometry can never create
`OCCUPIED`. Positive bit evidence is left unchanged.

The verifier is deliberately fail-open for the processing pipeline: exceptions
are converted to `UNVERIFIABLE`, do not increment camera processing failures and
do not stop the high-rate matcher. The debug API/UI exposes verifier latency and
metrics separately from visibility confidence. Camera status aggregates only
`SUSPECT` and `CHANGED` slot alerts for the overview; an unverifiable sample is
not presented as proof that either the camera or tag moved.

### Periodic full-frame reference relocation

The application owns a low-rate maintenance thread controlled by
`reference_rescan_interval_s` (300 seconds by default). It asks each live worker
for several distinct copies of its latest raw frame, so the operation creates no
second RTSP session and never consumes a browser preview JPEG. A temporary
single-thread, full-quality detector scans each complete frame.

An assigned ID is eligible only when it is unique in every sample, has Hamming
zero, meets the camera decision-margin policy and its normalized corners form a
tight cross-frame cluster. Missing, duplicate or unstable IDs produce no update.
The candidate must also exceed the geometry guard's drift threshold (or replace
a pending manual reference), which prevents periodic writes caused by pixel
jitter. The new family-aware padded ROI and four corners are persisted in one
configuration transaction as an `ACTIVE` reference.

Each proposal carries its previous corners. Immediately before persistence the
application compares them with current configuration, so an operator edit made
while a scan was running always wins. Configuration saves are serialized. Only
workers whose bit-match view signature changed are restarted; camera capture,
warehouse state and MQTT remain independent if rescan itself fails. Camera
status exposes the last scan time, result and number of updated references.

After the configuration transaction succeeds, each applied proposal is written
to `data/reference-relocations.db`. The audit row stores camera/slot/Tag IDs,
old and new corners, timestamp and a compact JPEG captured before the update.
The image overlays the old quad in red and the confirmed new quad in green.
SQLite access is serialized independently of camera workers; audit failures are
logged but cannot roll back a valid camera configuration or stop monitoring.
Retention cleanup runs at startup, on every rescan cycle and on history access,
so metadata and image BLOBs older than seven days are never returned. The
camera-admin API returns paginated metadata and serves images by opaque event
ID; the WebUI lazy-loads images only when an operator expands one Tag ID's
history.

### Bounded per-slot occupancy history and two-sided debounce

`SlotOccupancyFsm` enforces a dual-sided 2.0s confirmation debounce filter for
warehouse slot transitions:
- `EMPTY` $\to$ `OCCUPIED`: requires tag absence continuously for `occupied_confirm_s = 2.0s`
  across all assigned cameras.
- `OCCUPIED` $\to$ `EMPTY`: requires stable tag detection continuously for `empty_confirm_s = 2.0s`.
  Any intermediate missing observation or optical jitter cancels the confirmation timer immediately
  and retains `OCCUPIED`.
- An inter-camera dwell debounce (`dwell_debounce_s = 1.0s`) prevents multi-camera oscillation.

`WebUiApplication` compares the slot FSM snapshot immediately before and after
each serialized observation vote. Only a newly confirmed stable `EMPTY` or
`OCCUPIED` value creates an audit event and qualifies for immediate MQTT publication;
candidate, unknown, fault and geometry states are intentionally excluded so camera
failure cannot become warehouse occupancy history.

Evidence capture is strictly synchronized with the confirmed transition moment via
`_capture_slot_evidence()`. To guarantee 100% evidence availability:
1. It first queries the camera whose frame completed the confirmation.
2. If that frame is unavailable or empty, it falls back to any other assigned camera for the slot.
3. If still unavailable, it falls back to any online camera in the system.
4. Camera workers unconditionally maintain `_latest_color_frame` across all incoming frames
   (converting grayscale to BGR if needed), ensuring snapshot availability even when no WebUI
   client is actively streaming MJPEG.

Audit encoding scales a copy to at most 1280 pixels wide at quality 76; it never changes the
detector frame. When an in-memory FSM starts after process restart or configuration
replacement, `SlotStateEngine.hydrate_initial_states()` seeds the FSM with the newest
retained state from SQLite. An equal value is a reconfirmation, not a physical transition,
and is therefore not inserted again.

`SlotStateHistory` stores metadata and optional JPEG evidence in
`data/warehouse-slot-history.db`. It enforces two independent bounds: seven
days and 1,000,000,000 bytes of retained event payload. Expired events are
deleted first; when the size bound is exceeded, events are deleted oldest-first.
Cleanup runs at initialization, on reads/writes and from the existing hourly
maintenance wake-up. The application catches audit failures after the FSM has
already accepted its evidence, preserving occupancy and MQTT availability.

The authenticated slot-history API paginates metadata and serves JPEGs through
opaque event IDs. The Warehouse Management view selects one slot at a time,
lazy-loads evidence images and refreshes the selected history when its runtime
state changes.

Camera overlay/debug visibility is server-owned configuration rather than a
browser-local preference. `draw_detections` and `debug_enabled` round-trip with
each camera record, so all engineering clients open with the same choices.
These fields are explicitly excluded from worker equality: saving either one
updates WebUI state without reconnecting RTSP, rebuilding a detector or
restarting any camera worker.

MQTT evaluates warehouse output every `interval_s`, but publishes `status/json`
and `status/bits` together only after a semantic state change or when the
configured `heartbeat_s` deadline expires. Sequence/timestamp changes alone do
not trigger a publish. This preserves low transition latency without repeating
an unchanged snapshot at camera-processing frequency.
`alerts/json` is edge-triggered: it publishes once at startup, then only when
an alert is raised, materially changes, or recovers. The `WAREHOUSE_ALERTS_V1`
payload names affected cameras, slots and Tag IDs. Recovery publishes one
`overall_status = "OK"` snapshot with an empty active `alerts` list plus
one-shot `resolved_alerts` records identifying exactly what recovered.
Confirmed geometry changes appear as `MISALIGNED` in WebUI and in the status
JSON's parallel `diagnostic_states`; the four-state occupancy `states` and
two-bit encoding remain backward compatible and cannot encode a geometry alarm
as occupied.

For a slot's assigned cameras:

```text
visible tag within timeout       -> EMPTY
previously visible, now missing  -> OCCUPIED
no previous valid observation    -> UNKNOWN
no healthy assigned camera       -> FAULT
```

`health.runtime_state` turns an apparently `online` camera into `stale` when
no newly received frame arrives within `camera_stale_after_s`. It can also
report `frozen` when advancing frames repeat their lightweight content
fingerprint beyond `camera_frozen_after_s`. Frozen detection is disabled by
default because a static warehouse scene can be legitimate. Either state leads
to `FAULT` if every relevant camera is unhealthy.

## Diagnostics boundary

`diagnostics/` contains calibration, pose estimation, pose filtering,
single-target tracking, TF and desktop rendering. The CLI diagnostic path may
use them; the production WebUI and warehouse path may not.

## WebUI guardrails

- `webui.py` remains CLI composition only.
- `web/application.py` has no HTTP or HTML markup.
- `web/http.py` owns routes and authorization checks.
- Static pages use external ES modules with one feature owner per module.
- `web_assets/roi-geometry.js` owns pure normalized ROI/quadrilateral math;
  `CameraDetail` keeps thin method adapters so editor behavior and call sites
  remain stable while canvas lifecycle stays in the feature controller.
- Destructive actions use the shared branded `<dialog>` instead of browser
  `confirm()`. It restores focus, supports Escape/backdrop cancellation and
  focuses the safe cancel action before the destructive action.
- Camera configuration requires the separate camera-admin authorization.
- No logs may include raw RTSP credentials; use `redact_camera_source`.
