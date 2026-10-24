# Warehouse Optimization — Shadow Acceptance Runbook

Branch: `feature/warehouse-opt-adaptive-shadow-20261024`

Base: `fd6c728ff7ee9776917841132f020f2af5f777df`

Worktree: `/home/aubot/TungLamvsAprilTag-warehouse-opt-20261024`

## Scope and safety

This branch is a code-only optimization candidate. **It has NOT been deployed.**
Do not point the RC2 production services at this development worktree.
Do not restart `tunglam-warehouse-vision.service` or `tunglam-live-monitor.service`
as part of reading or validating this branch. Do not mutate live camera, SQLite,
adaptive-cache, MQTT, or 25-slot configurations.

This branch preserves default `bit_match_adaptive_mode = "assist"` for backwards
compatibility. The optional `"shadow"` mode still learns and measures adaptive
reference similarity, but its adaptive-only match cannot change the binary
visible/missing decision used by warehouse slot state and MQTT.

## Completed offline verification

- Previous RC2 baseline: 708 passed, 6 skipped.
- Branch: 720 passed, 6 skipped (Python venv pytest).
- Ruff: pass.
- Git diff whitespace check: pass.
- New tests: lazy diagnostics, adaptive shadow voting, config round trip,
  async cache writer and failure handling, legacy parameter compatibility,
  preview/history projection.

## Preparing a supervised field candidate

1. Verify the exact Git commit and clean branch after handoff.
2. Back up the current **real** config, camera setup, SQLite and adaptive JSON;
   verify those backups independently. Leave production untouched until a
   supervised cutover is authorized.
3. In an isolated staging config only, set
   `bit_match_adaptive_mode = "shadow"` for one warehouse-recognition camera.
   Repeat with the other camera only after observing the first.
4. Do not enable shadow on live cameras, where warehouse recognition is unused.
5. Check the decision-vs-candidate evidence per slot:
   `visible`, `visibility_source`, `adaptive_shadow_match`,
   `adaptive_reference_ready`, `adaptive_reference_samples`, and
   `empty_reference_similarity`.
6. Compare actual slot occupancy for the configured 25 positions with the WebUI,
   stored transitions, and the MQTT consumer. Include lighting changes,
   partial occlusion, camera disconnection/reconnect, and stable periods.
7. Record per-camera FPS, frame age, processing age, CPU/memory, stale frame
   count, MQTT duplicate state changes, and one uninterrupted soak period.
8. Only after acceptance, consider an explicitly authorized code-only release.
   Keep previous release and verified snapshots for rollback.

## Field stop conditions

- Any false-EMPTY state or unexpected outbound MQTT transition.
- A camera stops producing fresh frames or does not recover from RTSP reconnect.
- Slot status oscillates without real occupancy changes.
- Adaptive persistence failures, unexpected restart loops, high frame age,
  UI/API failures, or divergence between MQTT and visible warehouse state.

When a stop condition appears, pause the candidate assessment, capture logs and
evidence, and return to the previously accepted RC2 release using its documented
rollback procedure. Do not delete caches or overwrite datasets to hide the fault.

## Deferred / explicitly out of scope

- Pruning old live adaptive cache entries.
- Changing 25-slot configuration, camera ROI, or per-camera detector thresholds.
- Production cutover, new systemd overrides, or altering MQTT side effects.
- Automatically promoting shadow candidates into occupancy decisions.
