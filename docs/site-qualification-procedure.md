# Site qualification procedure

This procedure qualifies evidence collection and offline replay at a warehouse site.
It is diagnostic-only: it must not change detector thresholds, FSM policy, camera
configuration, MQTT/output behavior, or the Ubuntu service. Stop a test if real
operations could be affected; use an approved test slot/period and record the site,
software revision, camera/slot IDs, operator, and time window.

## Before starting

1. Confirm the approved camera geometry baseline (mount, aim, focus, ROI, tag ID)
   and collect a short normal-operation baseline for every deployed camera/slot.
2. Enable the opt-in Phase 3 capture only during the approved window. The operator
   physically verifies each label; use `UNKNOWN` whenever truth cannot be verified.
3. Use these exact, optional scenario labels so audit coverage is measurable:
   `nominal_empty`, `nominal_occupied`, `occlusion`, `lighting_glare_blur`,
   `wrong_tag`, `geometry_drift`, `disconnect_reconnect`, `stale_frozen_frame`,
   `soak_24h`, `soak_48h`, and `soak_72h`. They are labels, not production inputs.

## Test matrix and procedure

Capture at least one operator-labeled sample for every matrix row; for nominal rows,
cover every deployed camera/slot pair. Capture more samples across shifts and repeat
failures. Retain the manifest, images where allowed, timestamps, operator notes,
quality result, and relevant external observation/fault log.

| Scenario label | Procedure | Required safe observation |
| --- | --- | --- |
| `nominal_empty` | Expected tag fully visible in the approved scene. | Labeled EMPTY; use it for visible-tag recall. |
| `nominal_occupied` | Normal representative load blocks the approved empty condition. | Labeled OCCUPIED; no EMPTY result is acceptable. |
| `occlusion` | Exercise slight, moderate, and severe tag/load occlusion. | Ambiguous truth is UNKNOWN; no unsafe EMPTY transition. |
| `lighting_glare_blur` | Exercise low/high light, glare/reflection, and representative motion/focus blur. | Image quality and label retained; no unsafe transition. |
| `wrong_tag` | Present a nearby/different valid AprilTag where it could be seen. | Wrong tag is never accepted as EMPTY. |
| `geometry_drift` | Move/aim/zoom the camera in controlled increments from baseline up to the approved physical boundary, then beyond it. | At/beyond an unapproved boundary the system must not make an unsafe transition; record measured displacement/angle in notes. |
| `disconnect_reconnect` | Disconnect camera/network, then restore it repeatedly. | No unsafe transition during fault or recovery; reconnection behavior recorded. |
| `stale_frozen_frame` | Use a controlled frozen/stale feed or documented frame-age fault. | No unsafe transition; record how fault was induced and observed. |
| `soak_24h`, `soak_48h`, `soak_72h` | Run representative monitored operation for each duration, preserving logs and periodic labels. | No crash/OOM/state chatter and all safety gates remain satisfied. |

## Acceptance gates

Qualification passes only when all applicable evidence satisfies these gates:

- False EMPTY = 0 (`OCCUPIED` ground truth predicted `EMPTY`).
- Wrong-tag accepted = 0.
- Camera, network, stale/frozen-frame, and geometry faults cause no unsafe state
  transition; any ambiguous evidence is recorded as UNKNOWN, not guessed.
- Nominal fully visible-tag recall is at least 99.9% (evaluate separately from
  occlusion/fault trials, with the denominator and exclusions recorded).
- At a configured 15 FPS input, observed processing FPS is at least 14 and frame
  drop is at most 1% over the agreed measurement window.
- No out-of-memory condition, crash, or unapproved restart; no state chatter
  (repeated alternating transitions without matching physically verified changes).
- All eleven minimum scenario labels are present in the captured dataset. The audit
  checks label presence only; soak duration and performance/stability gates require
  timestamped monitoring/log evidence.

Any failed, incomplete, or ambiguous gate is a qualification failure or open action,
not a reason to change production thresholds during the exercise.

## Phase 6 local deterministic fault injection

Phase 6 is a **local test/shadow harness only**. It is not loaded by the monitoring
runtime, does not change production settings, and does not open a camera, RTSP
connection, or network socket. It never sends synthetic occupancy evidence to the
FSM: injected failures only use health invalidation, freshness, generation, geometry,
and recorder containment seams already used by the application.

Run it on a development workstation or CI machine:

```text
python -m tunglam_apriltag.qualification fault-injection --json
```

For retained local diagnostic artifacts only, specify a disposable directory:

```text
python -m tunglam_apriltag.qualification fault-injection --workdir LOCAL_DIR --json
```

The report covers disconnect/reconnect health transitions, stale and
connection-generation result rejection, repeated/frozen frames, simulated transport
failure, corrupt/missing evidence, EventRecorder queue/disk containment, one-camera
isolation, and geometry-drift negative evidence. Its release invariants are: no fault
provides synthetic occupancy evidence; no fault produces `EMPTY` after `OCCUPIED`,
`UNKNOWN`, or `FAULT` without real positive evidence; faults remain `UNKNOWN`,
`FAULT`, or sticky-safe; and recorder/camera failure is contained. A passing report
is not physical qualification and does not replace the controlled site matrix above.

## Phase 8 stress versus real-time soak evidence

Phase 8 has two intentionally separate modes. Neither deploys, restarts, or changes
Ubuntu services, cameras, RTSP sources, detector policy, warehouse policy, or MQTT.

1. **Accelerated deterministic stress** is a local/CI test. It uses in-process,
   synthetic FSM observations to churn normal state changes and fault/recovery,
   exercise EventRecorder queue pressure, and verify bounded recorder retention. It
   runs quickly and reports JSON plus a short human summary:

   ```text
   python -m tunglam_apriltag.qualification stress --iterations 1000 --json
   ```

   This mode is useful regression evidence only. Its elapsed time is not wall-clock
   monitored operation and it must never be described as a 24, 48, or 72 hour soak.

2. **Real-time soak evidence analyzer** evaluates operator/system checkpoints
   collected during actual elapsed operation. It does not poll or control a service;
   it only reads a local JSON array or JSONL file:

   ```text
   python -m tunglam_apriltag.qualification soak-analyze CHECKPOINTS.jsonl \
     --target-hours 24 --json
   ```

   Each checkpoint requires `timestamp`, `elapsed_s`, process and service restart
   counts, `crash`, `oom`, current/peak RSS, `required_camera_ids`, and exact
   per-camera `id`/`enabled`/`state`/thread-health/reconnect counters. It also
   requires `safety_counters.unsafe_empty_transitions` and EventRecorder
   drops/writer-failures/retention-failures. The analyzer rejects missing metrics,
   non-finite values, duplicate or reordered timestamp/elapsed checkpoints, changing
   required-camera scope, and insufficient evidence; it never substitutes missing
   values with zero. Coverage uses unique valid checkpoints only. By default, warehouse
   scope comes from the checkpoint `required_camera_ids`, so an unrelated enabled
   test camera does not affect a warehouse-soak result. Any required camera that is
   missing, disabled, or unhealthy fails the camera gate. A pass requires observed
   wall-clock and elapsed spans to meet the requested 24/48/72-hour target, zero
   restart/crash/OOM/runtime-invariant evidence, bounded monotonic RSS growth, recorder
   counts inside policy, and required-camera reconnects within policy. Consequently a
   23:59 evidence window cannot pass 24h.

   `unsafe_empty_transitions` is a software runtime invariant, not a measurement of
   physical False-EMPTY. It records an impossible confirmed EMPTY transition (invalid
   source/freshness/trigger evidence) before audit persistence and must be zero. A
   physical False-EMPTY is proven only by operator-labelled `OCCUPIED` FAT/SAT evidence
   and the separate release gate; it is not a soak checkpoint counter.

### Secure 72-hour checkpoint collection

Use the deployed WebUI environment file; do not put either credential on a command
line, in a shell history, or in a checkpoint file. The collector reads
`APRILTAG_WEBUI_TOKEN` and `APRILTAG_CAMERA_ADMIN_TOKEN` only from its inherited
environment, signs in with the administrator credential to obtain the required
admin session, and writes redacted JSONL checkpoints. It never controls or restarts
the monitored service.

On the Ubuntu host, start the collector as a separate transient unit. The account
running it must be permitted to read the target service journal and `/proc/<MainPID>/status`:
`--url` accepts only a credential-free `http`/`https` localhost origin (optional
port, no path, query, fragment, or URI userinfo); credentials must never be put in
the URL or any process argument.

```text
sudo systemd-run --unit=tunglam-apriltag-soak --collect \
  --property=EnvironmentFile=/etc/tunglam-apriltag/webui.env \
  --property=WorkingDirectory=/opt/tunglam-apriltag \
  /opt/tunglam-apriltag/.venv/bin/python scripts/soak_test.py \
  --unit tunglam-apriltag.service --url http://127.0.0.1:8080 \
  --duration-hours 72 --interval-s 30 --output logs/soak-72h.jsonl
```

For a connectivity/schema check before starting the long run, add `--once`; it
still appends exactly one analyzer-compatible checkpoint. After the observed 72-hour
window, copy the JSONL evidence through the approved process and analyze it without
modifying the host service:

```text
python -m tunglam_apriltag.qualification soak-analyze logs/soak-72h.jsonl \
  --target-hours 72 --json
```

The 24/48/72-hour CLI uses the versioned official policy. Policy-related options
are retained for explicit compatibility but are accepted only at their official
defaults; attempts to weaken reconnect, recorder, memory, interval, or coverage
criteria are rejected rather than producing official evidence.

For release aggregation, retain the raw checkpoint JSONL unchanged, calculate its
SHA-256, and create an `official_soak_evidence` envelope containing `target_hours`
and `checkpoint_artifact.path`/`sha256`. Pass it through the corresponding soak
report option together with the trusted `--evidence-root`. Release verifies the
path/hash and reruns the official analyzer; a standalone analysis summary is never
accepted without raw checkpoint evidence.

## Evidence review

Run the audit before replay:

```text
python -m tunglam_apriltag.qualification audit DATASET --json
python -m tunglam_apriltag.qualification replay DATASET --output-manifest replay.jsonl --json
```

The audit reports only manifest-provided labels and schema-v1/v2 fields. It groups
counts by ground truth, camera, slot, scenario, and image-quality status, lists
missing exact scenario labels, and embeds the existing false-EMPTY/wrong-tag release
gate metrics. `release_gate_metrics.release_gate` is a safety sub-gate only; the
separate `qualification_readiness_gate` also requires at least one operator-labeled
EMPTY and OCCUPIED sample and every minimum scenario label, with machine-readable
failure reasons. It cannot establish FPS, drop rate, soak duration, OOM, crashes, or
state chatter from a still-image manifest; retain those measurements separately.
