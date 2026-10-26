# Warehouse WebUI RC3 Real-Camera Deployment Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Test the consolidated Warehouse WebUI on the two actual production recognition cameras with a verified rollback.

**Architecture:** Clone the *active* PYTHONPATH overlay, overlay only Warehouse WebUI assets, stage a root-only environment credential override and systemd drop-in, restart Warehouse 8081 once. Existing data/config and Live 8080 stay in place.

**Tech Stack:** Python 3.12, ES modules, systemd, SQLite online backup.

**Spec:** `docs/superpowers/specs/2026-10-26-warehouse-webui-rc3-real-camera-design.md`

## Global Constraints
- No production SQLite writes or reset; all databases backed up consistently.
- 1231 Viewer and 123123 Admin are user-requested, scoped to Warehouse.
- Preserve extra camera/processing optimizations in `warehouse-opt-7839e97/src`.
- Root changes only with user approval; RWMCP Linux sudo remains disabled.

## Review Focus
1. Active PYTHONPATH override must not load stale source after deployment.
2. DB WAL snapshots must be restorable and healthy.
3. New code must not change detection/MQTT or Live assets.
4. Incorrect role/credentials must be rejected at backend, not just hidden in UI.
5. Failed start/API/recognition must have exact rollback command and untouched backup.

### Task 1 — Backup exact production inputs
- [ ] Record active unit, paths and checksums.
- [ ] Create a dated 0700 directory in `/home/aubot/deploy-backups`.
- [ ] Copy source release, active PYTHONPATH overlay, unit + drop-in and TOML; snapshot SQLite via online backup.
- [ ] Verify all SQLite quick_check and recovery assets.

### Task 2 — Build isolated RC3 source
- [ ] Copy active overlay into a new RC3 directory.
- [ ] Overlay only changed Warehouse WebUI assets from the feature branch.
- [ ] Confirm untouched Python, Live and camera sources match the active overlay.
- [ ] Test JS syntax, Python suite with RC3 PYTHONPATH, Node suite, WebUI role and camera ownership.

### Task 3 — Root-approved cutover
- [ ] Prepare, inspect and dry-run an explicit root cutover/rollback script.
- [ ] Ask the owner to execute/approve the root-only change of a new drop-in and root-only 1231/123123 token override.
- [ ] Restart only Warehouse 8081 once.
- [ ] Test Viewer/Admin auth, camera frames, 25-slot states, historical images, MQTT health, and 8080 isolation.
- [ ] Roll back automatically or stop if validation fails; keep original symlink/config/DB intact.

### Task 4 — Handoff
- [ ] Record URL, release SHA, backup path, service state, verification numbers and remaining risks.
- [ ] Do not declare a successful cutover before real runtime checks.
