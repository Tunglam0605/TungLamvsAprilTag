# Warehouse Vision Senior RC2 — design

## Intent
Ship the previously verified MQTT transport recovery (base commit `4125b16`) as a separately versioned candidate for supervised real-hardware testing, while preserving the rolled-back production baseline and all warehouse data.

## Constraints and non-goals
- Two existing systemd services: `tunglam-live-monitor.service` (:8080) and `tunglam-warehouse-vision.service` (:8081).
- Never copy, replace or restore active SQLite, camera TOML, credentials, RTSP links or MQTT configuration during a code-only cutover.
- RC2 is an immutable clean Git worktree at `/home/aubot/TungLamvsAprilTag-senior-rc2-20261024` with no business config inside.
- Keep the old RC and old rollback scripts intact. Use one distinct, explicitly named RC2 release contract and guarded rollback.
- An HTTP 200/302 and active systemd service prove startup, *not* camera/PTZ/slot/MQTT acceptance.
- No unsupervised physical PTZ movement, no synthetic occupancy or FMS status on production topics.

## Approaches
1. Reuse old RC path and overwrite it: lowest command count but destroys provenance and may confuse rollback. Rejected.
2. Create an immutable RC2 with its own scripts and code-path override: preserves current baseline and supports exact cutover/rollback. Selected.
3. Parallel camera pipelines on alternate ports: risks competing RTSP readers and conflicting MQTT client IDs. Rejected.

## Release flow
1. Verify development commit and clean staged release assets.
2. Materialize the new clean RC2 worktree.
3. Run Bash syntax, package tests, full Python regression and non-mutating `--check`.
4. During an operator-supervised maintenance window, back up production SQLite/config, install *only* two exact code-path drop-ins, restart both existing units sequentially, and test HTTP/systemd. On failure, remove only our matching drop-ins and restart original units.
5. Manually accept 3 Live streams, 2 warehouse cameras, 25 slots, physical PTZ stop, downstream MQTT and soak; rollback code-only if rejected.

## Tradeoffs and acceptance
The code-level reconnect retries one transport failure but can duplicate a QoS 1 publish if the PUBACK is lost, as the MQTT contract permits. Root-cause analysis of broker disconnections and camera 5 RTSP connectivity remains a field acceptance item. Do not label RC2 production-stable on software tests alone.
