# Stage 7 — Native Linux image pipeline

## Objective and safety boundary

Stage 7 reduces the raw decoded-frame traffic crossing the FFmpeg/Python pipe
without changing occupancy semantics. Python continues to own configuration,
camera supervision, warehouse FSM, HTTP and MQTT. The commissioned matcher and
its absolute `matched_bits >= minimum_matched_bits` rule are unchanged.

The production default now keeps one shared BGR24 RTSP source per camera. This
restores immediate, continuous WebUI preview without creating another camera
session while recognition continues at the native source cadence. The GRAY8
path documented below remains available only through the explicit
`APRILTAG_RECOGNITION_TRANSPORT=gray8` benchmark/headless override.

In the production default, WebUI preview reuses the shared BGR24 recognition
frame. Explicit GRAY8 mode opens the older second, demand-driven BGR24 capture;
recognition, FSM and MQTT remain independent if that optional preview fails.

Preview capture follows the profile requested by viewers. `high` uses at most
1920 pixels and 15 FPS; `smooth` uses 1280 pixels and 10 FPS; `original` retains
native dimensions but is also capped at 15 FPS. The MJPEG
socket send buffer is bounded so a slow browser resumes from the newest encoded
frame rather than receiving seconds of queued stale frames.

Automatic RTSP mode no longer treats the persisted `fps` value as a 15 FPS
ceiling. FFmpeg accepts the source's native cadence up to a safe 60 FPS bound
and never duplicates frames from a slower source. A 20 FPS camera therefore
runs at 20 FPS and a 25 FPS camera at 25 FPS. Manual mode still enforces the
engineer's selected FPS. The adaptive AprilTag planner uses measured capture
FPS after startup; the lightweight commissioned bit matcher consumes the same
native-rate frames without changing its visibility or warehouse-state rules.

## Deterministic transport reduction

At 2304×1296 and 15 FPS:

| Transport | MiB/frame | MiB/s/camera |
| --- | ---: | ---: |
| BGR24 baseline | 8.543 | 128.145 |
| GRAY8 recognition | 2.848 | 42.715 |
| Reduction | 66.7% | 66.7% |

At 2560×1440, one real Ubuntu GRAY8 frame contained 3,686,400 bytes instead of
11,059,200 BGR24 bytes. Four cameras at 2304×1296@15 FPS therefore reduce the
steady recognition pipe estimate from about 512.6 MiB/s to 170.9 MiB/s while no
browser is viewing video.

Run the reproducible microbenchmark with:

```bash
python scripts/benchmark_partial_matcher.py \
  --width 2304 --height 1296 --fps 15 --iterations 100
```

Ubuntu i5-14600K checkpoint results:

| Operation | Latency |
| --- | ---: |
| BGR full-frame copy | 9.428 ms |
| GRAY full-frame copy | 0.943 ms |
| BGR-to-gray in OpenCV | 0.153 ms |
| Partial matcher from BGR | 0.508 ms |
| Partial matcher from GRAY | 0.451 ms |
| Full AprilTag detector | 13.040 ms |

The benchmark shows that the stateful matcher itself is not the 500–600 MiB/s
bottleneck. Moving it wholesale to new C++ code at this point would add
equivalence risk for little gain. FFmpeg grayscale output and the existing
OpenCV C++ kernels perform the suitable native preprocessing while eliminating
the dominant raw transport. A libavcodec-owned capture bridge remains a later
option only if profiling still shows pipe/copy pressure after this checkpoint.

## Equivalence and real-camera validation

- 403 automated tests passed on Windows, including BGR/GRAY equivalence for a
  clear tag and 20%, 30% and 90% occlusion.
- The compared fields include `visible`, matched/readable/mismatched/unknown
  bits, cell readings and visibility score.
- Ubuntu VAAPI produced five valid 2560×1440 GRAY8 frames.
- The independent color preview produced three valid 2304×1296 BGR frames from
  `camera-vp` and shut down after its client was removed.
- Thirty real GRAY8 frames were evaluated against all ten commissioned
  `camera-vp` views. Every view was visible in 30/30 frames. The lowest observed
  matched-bit count was 25, above the configured threshold of 18.

These checks do not replace the production soak test. Deployment must still
compare processing FPS, reconnect count, RAM and warehouse transitions before
the checkpoint is accepted.

## Ubuntu pilot deployment result

Commit `15fdd71` was installed as a Linux wheel and the native detector extension
was rebuilt successfully. During the initial 6.5-minute production observation:

- all four enabled cameras stayed `online` with zero reconnects;
- processing FPS stayed between 14.6 and 15.4 FPS after warm-up;
- all four steady recognition FFmpeg processes reported `gray8`;
- opening `camera-vp` preview added exactly one BGR24 process, and closing the
  viewer returned the process set to four GRAY8 sources;
- warehouse state stayed at ten `EMPTY`, zero `OCCUPIED`, zero `UNKNOWN` and
  zero `FAULT`;
- MQTT remained enabled/running, reached 83 published messages and reported no
  error;
- service memory ranged from about 816 to 882 MB. The increase near the
  five-minute mark coincided with periodic reference maintenance and then
  remained stable. The old snapshot was about 1.19 GiB, but that comparison is
  indicative rather than controlled because the earlier snapshot had active
  preview clients.

The pre-deployment source backup is retained on the Ubuntu appliance, and the
BGR24 environment override remains the first rollback action. A 24–72 hour soak
is still required before declaring long-term memory/reconnect acceptance.

## Selection, telemetry and rollback

Explicit GRAY8 selection requires all of:

- Linux;
- an RTSP source handled by FFmpeg;
- configured detector mode `bit_match`.

Operational metrics expose:

- stable `capture_fps` and `processing_fps` values smoothed across completed
  one-second windows for operator display and adaptive planning;
- raw `capture_fps_sample` and `processing_fps_sample` window values for
  diagnosing RTSP burst/gap behaviour without making the WebUI number jump;
- `recognition_pixel_format`;
- `recognition_transport_reason`;
- `recognition_transport_mib_s`;
- `capture_fps_limit`;
- existing `frame_bytes`, capture/processing FPS and reconnect counters.

The stable shared-preview default is selected with:

```ini
APRILTAG_RECOGNITION_TRANSPORT=bgr24
```

or by removing the override/setting it to `auto`. Explicitly set `gray8` only
for a controlled headless or transport benchmark. Invalid values and unsupported
pipelines fail safe to BGR24.
