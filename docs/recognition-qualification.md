# Recognition qualification framework

This optional offline framework records labeled recognition evidence without changing
camera capture, the web application, MQTT, or the live occupancy FSM. A dataset is a
directory containing `manifest.jsonl` and, when frames are saved, `images/`.

## Dataset workflow

Use `QualificationRecorder` to append immutable samples. Give every sample a stable
camera and slot ID, ISO-8601 timestamp, scenario, and human label. `record_frame`
accepts uint8 grayscale or BGR NumPy frames, writes a collision-resistant image name
atomically, then appends its JSONL record under a lock. Metadata-only samples can be
appended when an image is unavailable. Camera source URLs and RTSP credentials are
not fields in this schema and must never be recorded.

Read and summarize a dataset with:

```text
python -m tunglam_apriltag.qualification summary DATASET --json
```

Replay full AprilTag detection only on saved image records that have an
`expected_tag_id`. The default missing-tag result is `UNKNOWN`; request the explicit
`--missing-tag-policy occupied` only for a separately justified offline experiment.
Replay can write a distinct manifest with `--output-manifest replay.jsonl` and never
overwrites the source.

## Labeling and safety rules

`EMPTY` ground truth means the expected empty-slot tag is physically visible under
the approved scene definition. `OCCUPIED` means a pallet/load blocks that condition.
Use `UNKNOWN` whenever a reviewer cannot establish truth (occlusion, camera fault,
ambiguous timing, or incomplete evidence). Record notes and scenario instead of
guessing.

The core safety measure is `false_empty`: truth `OCCUPIED`, prediction `EMPTY`.
`false_occupied` is truth `EMPTY`, prediction `OCCUPIED`. Reports also show unknown
and fault predictions, wrong-tag accepted count, decisive-only accuracy, and
per-camera/per-slot plus latency percentiles. The default release gate requires zero
false-empty and zero accepted wrong-tag samples. These are descriptive dataset
results, not a claim of statistical certainty.

**Bad images or no evidence must never be interpreted as evidence that a slot is
occupied.** In particular, replay defaults missing tags to `UNKNOWN`, not `OCCUPIED`.

## Phase 2 live qualification and image quality

Phase 2 adds `ImageQualityGate`-style diagnostic evidence through the pure
`assess_image_quality` function and the optional `LiveQualificationTap`. The quality
result is `GOOD`, `DEGRADED`, or `BAD` with numeric mean luma, contrast standard
deviation, Laplacian-variance sharpness, highlight and dark clipping fractions, and
optional frozen-frame evidence. Its immutable `ImageQualityThresholds` defaults are
conservative commissioning defaults: poor images are flagged for review rather than
silently accepted. A malformed input returns `BAD` with `malformed_frame`; it does
not raise into recognition.

Visual frozen-frame detection in `LiveQualificationTap` is **off by default**. A
static warehouse scene is not proof that an RTSP transport has frozen. Enable
`frozen_detection_enabled` only after commissioning its delta and consecutive-frame
thresholds for a specific camera, or explicitly supply a `FrozenFrameTracker` for a
controlled diagnostic experiment. The pure `ImageQualityGate` also accepts a tracker
only when its caller chooses to provide one.

`LiveQualificationTap` is disabled by default and has no integration with the
camera worker, detection pipeline, or occupancy FSM in this phase. When deliberately
enabled with a `QualificationRecorder`, it evaluates the supplied frame/ROI and
recognition/state snapshots, then copies accepted frames into a bounded queue. A
dedicated writer persists frames and JSONL samples. The producer never waits for disk:
rate-limited or full-queue records are dropped and exposed through counters; `close()`
stops acceptance, drains already accepted work, and joins that writer thread.

Live records default ground truth to `UNKNOWN`. They may retain prediction, detector
evidence, FSM snapshots, ROI, and image-quality metadata, but an observer must never
infer `EMPTY` or `OCCUPIED` ground truth from any of them.

**Safety invariant: `BAD` IMAGE is not `TAG MISSING`, and neither means
`OCCUPIED`.** Image quality is shadow/diagnostic-only in Phase 2. It must not be
wired to production state transitions, fault policy, MQTT, or alerts without a
separately reviewed safety change.

Recommended commissioning workflow:

1. Keep the tap disabled during normal service until a dataset location, retention
   policy, rate limit, and operator labeling process are approved.
2. Enable it briefly for a representative set of each camera/slot and collect clear,
   blur, glare, dark, occlusion, and transition cases.
3. Review the recorded `UNKNOWN` samples, assign operator-controlled ground truth
   only where physically verified, and inspect quality distributions per camera.
4. Tune a separate trial threshold set offline and replay/evaluate it. Do not promote
   quality status into the FSM as part of this phase.

## Phase 3 operator-controlled live commissioning

Phase 3 is explicitly opt-in: set `APRILTAG_QUALIFICATION_ENABLED=1` when starting
the WebUI. It is disabled by default and cannot write samples until enabled. The
default dataset is `data/qualification/live`; the status API exposes only
dataset-relative image paths, never absolute paths, source URLs, or credentials.

An authenticated operator selects an enabled camera, one of its enabled assigned
slots, and an explicit `EMPTY`, `OCCUPIED`, or `UNKNOWN` ground-truth label. That
payload alone supplies ground truth. Current FSM state, detector/bit-match evidence,
geometry, and ROI image quality are diagnostic metadata only.

The capture uses the immutable processed JPEG and conservatively rejects missing,
undecodable, or older-than-two-second frames. It saves the full frame for consistent
context while assessing the assigned slot ROI, recording frame sequence/timing/age
and ROI bounds. Frozen-content detection remains off. This never changes the
warehouse FSM, MQTT, outputs, configuration, or camera worker.

## Phase 4 real-site qualification readiness

Phase 4 is currently **partial**. Physical `OCCUPIED`, occlusion, and soak
qualification remains pending; no absence-of-tag, image-quality, geometry, or
recorder diagnostic is allowed to stand in for that physical evidence.

Use the [site qualification procedure](site-qualification-procedure.md) for the
required warehouse matrix, safety/performance gates, and soak evidence. The intended
workflow is: capture operator-labeled samples, audit coverage, replay offline, then
compare results and tune only in a later separately reviewed change. Phase 4 does not
alter detector thresholds or production FSM behavior.

```text
python -m tunglam_apriltag.qualification audit DATASET --json
python -m tunglam_apriltag.qualification replay DATASET --output-manifest replay.jsonl --json
```

The audit preserves labels exactly as captured and reports any absent documented
scenario labels; it does not infer labels from images or detector metadata. It reads
both schema v1 and v2 manifests. Its legacy `release_gate_metrics.release_gate` is a
safety sub-gate only (zero false EMPTY and wrong-tag acceptance); it is not overall
site readiness. `qualification_readiness_gate` additionally requires at least one
operator-labeled EMPTY and OCCUPIED sample and all documented minimum scenarios.

## Phase 5 passive event recorder

Phase 5 adds an opt-in (`APRILTAG_EVENT_RECORDER_ENABLED=1`) JSONL diagnostic
recorder at `data/event-recorder.jsonl`. It is disabled by default. The data flow is
existing confirmed slot-history callback or camera-supervisor health callback ->
non-blocking queue -> recorder writer thread -> append-only JSONL. Successful
operator-triggered qualification capture also emits an event only after its existing
image and manifest write has completed.

Each schema-v1 event has `event_id`, epoch `timestamp`, `event_type`, optional
camera/slot/state/reason/tag and detector fields, geometry/image-quality/camera-health
snapshots, and sanitized arbitrary `metadata`. Supported categories are
`SLOT_STATE_TRANSITION`, `CAMERA_STATE_CHANGE`, `CAMERA_FAULT`, `GEOMETRY_EVENT`, and
`QUALIFICATION_CAPTURE`; geometry events are API-ready but are not yet wired, because
the available geometry path is recognition-time and this phase must remain passive.

The writer thread is the only component that opens the event file. It fsyncs each
JSONL append and deterministically retains the newest records within 7 days, 10,000
records, and 64 MiB by default. Queue capacity is 256; full queues drop the new
diagnostic and increment a counter rather than blocking a camera/FSM callback.
Retention failures (including read, temporary-write, fsync, replacement, and
best-effort temporary-file cleanup failures) are contained on the writer thread and
reported by `summary().retention_failures`; they never block a camera/FSM callback.
`summary()` and `query()` are read-only Python APIs. Shutdown stops acceptance and
uses a bounded join.

No evidence JPEG is captured by Phase 5: existing slot-history evidence remains its
own bounded storage. This avoids introducing image encoding or filesystem work into a
recognition callback. A later phase may add an explicitly bounded writer-side evidence
source. Metadata keys resembling URLs, RTSP, passwords, tokens, sessions, cookies, or
credentials are redacted before persistence. Embedded free-form credentials are also
masked, including access/refresh-token, authorization/X-Authorization,
password/passwd/token/secret/credential/API-key assignments, bare Bearer/Basic
credentials, sensitive URL query values, and all URI userinfo. The recorder
never contains a decision input, threshold, or auto-tuning mechanism: it is
observation only. In particular,
`BAD` image != tag missing != occupied, and missing tag evidence alone is never proof
of occupancy.

For both full-AprilTag and bit-match observations, `frame_age_ms` is calculated
from the frame's monotonic capture timestamp to the monotonic decision timestamp.
It is never hard-coded to zero. Before evidence enters the fusion buffer or FSM,
the domain layer independently requires finite forward-moving timestamps, checks
the measured capture-to-processing delta and declared frame age against the policy,
and verifies both age representations agree within floating-point tolerance. Missing,
negative, NaN/Inf, reversed, inconsistent, future, or over-limit evidence is removed
and cannot advance either EMPTY or OCCUPIED confirmation. The unsafe runtime-invariant
counter remains defense-in-depth for any other impossible EMPTY transition.

## Scenario matrix

## Phase 7 offline shadow algorithm evaluation

Phase 7 compares recognition policies only from immutable qualification manifest
evidence. It has no import or call path into the camera manager, production
occupancy FSM, MQTT/FMS output, or configuration persistence. A report is a
recommendation for an operator to review; it never writes a winning threshold.

The generic `RecordedPredictionPolicy` evaluates predictions already present in
a v1 or v2 manifest. `FullAprilTagMarginPolicy` evaluates an alternate minimum
decision margin from stored expected/detected tag and margin evidence. When
partial-bit metadata exists, `PartialTagThresholdPolicy` can be evaluated as a
**metadata-only** candidate. It is not an authority to change the deployed
partial-tag matcher threshold.

Run a local comparison with separate qualification sessions where they are
available:

```text
python -m tunglam_apriltag.qualification shadow DATASET \
  --baseline-margin 35 --candidate-margin 25 --candidate-margin 45 \
  --tuning-session SESSION_A --validation-session SESSION_B --json
```

Without CLI session IDs, records may use `capture_metadata.cohort` (or
`qualification_cohort`) set to exactly `tuning` and `validation`. The report
contains overall and per-camera, per-slot, and per-scenario baseline/candidate
deltas. It treats a missing cohort, missing validation cohort, or overlapping
tuning/validation session as `INSUFFICIENT_EVIDENCE` rather than presenting the
result as validated.

Every candidate with `false_empty != 0` or `wrong_tag_accepted != 0` is
`REJECTED`. Among safe candidates, ranking deterministically minimizes
false-occupied, unknown, and fault predictions, then maximizes decisive
accuracy and coverage, and finally sorts by policy name. Only a safe candidate
with distinct cohort evidence is `ELIGIBLE_FOR_OPERATOR_REVIEW`.

### Remaining physical and data gaps

The current 10 `EMPTY` samples are not enough for final validation. They do not
establish occupied safety, wrong-nearby-tag behavior, occlusion/partial-tag
limits, lighting/blur robustness, transition timing, camera/slot coverage, or
an independent validation cohort. Collect operator-labeled `OCCUPIED` and
`EMPTY` evidence across the documented scenario matrix, retain session/cohort
IDs, keep tuning and validation capture sessions distinct, and perform the
physical/soak procedure before any separately reviewed production change.

Collect each case for every deployed camera/slot combination where practical:

| Scenario | Expected label | Evidence to retain |
| --- | --- | --- |
| Clear empty tag | EMPTY | full detector image and tag ID |
| Normal occupied pallet | OCCUPIED | representative load geometry |
| Partial occlusion / edge crop | UNKNOWN unless truth is verified | notes and visibility |
| Blur, glare, low contrast | UNKNOWN unless truth is verified | quality metadata |
| Wrong nearby tag | label physical truth | detected and expected IDs |
| Camera outage / corrupt image | UNKNOWN | fault metadata |
| Entry/exit transition | verified truth | transition latency in ms |
