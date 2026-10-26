# Live Monitor Two-Role Administration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete Live 8080 viewer/admin roles with viewer PTZ and admin-only durable camera configuration.

**Architecture:** Reuse existing operator/admin sessions. Keep camera configuration in an isolated Live-only validator/service, expose admin-gated API endpoints, and put the editor in a small dedicated frontend module. Preserve Warehouse 8081, RTSP workers not affected by edits, and the current Live release until approval for code-only cutover.

**Tech Stack:** Python 3.12, stdlib ThreadingHTTPServer, existing dataclasses/config persistence and camera manager; vanilla JS/CSS; pytest/node:test.

**Spec:** docs/superpowers/specs/2026-10-26-live-monitor-access-design.md

## Global Constraints
- Operator: video/layout/preview quality/PTZ allowed; camera source/credentials, worker/engine controls and CRUD denied.
- Admin: additional camera CRUD/settings and Live engine; never grant Warehouse, slots, MQTT or SQLite capabilities.
- Preserve existing `APRILTAG_WEBUI_TOKEN` and `APRILTAG_CAMERA_ADMIN_TOKEN`; never print tokens, RTSP URLs or credentials.
- Use `config/live.toml` (systemd points to split config), atomic config persistence/backups and live-scoped camera validation.
- Admin lock/timeout must clear editor and reject admin API server-side; auto polling remains safe.
- Code/test in isolated worktree; Live release 8080 and Warehouse 8081 stay unchanged until validated code-only cutover.

## Review Focus
- Stale admin session between editor opening and save: API 403; clear local secret state.
- Browser replays stale `revision`: API 409 without overwriting newer config.
- Existing source omitted in edit: preserve original; new camera without source: reject.
- Camera with invalid/duplicate ID, unexpected role or extra fields: reject without modifying config.
- Runtime worker replacement failure / disk error: recover last working config and report failure.

---

### Task 1: Live-only camera configuration contract
**Files:** Create `src/tunglam_apriltag/runtime/live_camera_settings.py`; create `tests/test_live_camera_settings.py`.

**Interfaces:**
- `public_admin_camera(camera: CameraConfig) -> dict` returns editable nonsecret metadata plus host hint, never full RTSP URI.
- `build_live_candidate(current: MonitoringConfig, cameras: object) -> MonitoringConfig` validates a full Live list, preserves existing secrets when source omitted and rejects unexpected roles/keys.

- [ ] Write failing tests for safe projection, adding/editing/disabling/deleting cameras, omitted source preservation, duplicate ID, non-Live role and unknown field.
- [ ] Run `PYTHONPATH=src python -m pytest tests/test_live_camera_settings.py -q`; confirm expected failures.
- [ ] Implement the pure candidate builder, preserving existing noncamera settings and validating through existing parser and role guard.
- [ ] Rerun tests and Ruff; commit contract + tests.

### Task 2: Transactional Live service and role-gated HTTP API
**Files:** Modify `runtime/live_monitor.py`, `runtime/live_main.py`, `runtime/live_web.py`, `tests/test_live_ui.py`; create `tests/test_live_camera_admin_service.py`.

**Interfaces:**
- `LiveMonitorService.admin_cameras() -> dict` returns `{revision, cameras}`.
- `LiveMonitorService.save_admin_cameras(cameras, expected_revision) -> dict` serializes save, persists config and replaces affected workers with rollback.
- GET `/api/me` reports viewer/admin; POST `/api/auth/admin/unlock` and `/lock` toggle admin role; GET/POST `/api/admin/cameras` require admin cookies.

- [ ] Add red tests: operator PTZ allowed; operator forbidden engine and admin config; direct admin login/unlock/lock/expiry; read safe config; save conflict and invalid payload; manager replacement and persistence rollback.
- [ ] Run focused pytest and confirm failures.
- [ ] Implement only these endpoints and service lifecycle; consistent 400/403/409/500 handling without secret echo.
- [ ] Rerun focused tests and Ruff; commit.

### Task 3: Viewer/Admin WebUI
**Files:** Create `web_assets/live-admin.js`, `tests/js/live-admin.test.mjs`; modify `web_assets/live-monitor.html`, `live-monitor.css`, `live-monitor.js`, `runtime/live_web.py`.

**Interfaces:**
- `LiveAdminPanel` receives `request` and owns editor DOM and draft configuration; supports `load()`, `save()`, `clear()`.
- Main Live controller wires admin unlock/lock with role badge; removes admin DOM and clears drafts when permission expires.
- Viewer selector/PTZ remain unchanged.

- [ ] Add failing JS tests for admin payload construction and cleanup; Python HTML/API asset whitelist IDs assertions.
- [ ] Run focused JS/Python tests for red.
- [ ] Implement responsive admin panel, masked source replacement, add/edit/delete/enable, role indicator and lock.
- [ ] Verify targeted suites and JS syntax; commit.

### Task 4: Full regression and isolated release preparation
**Files:** Update docs only if behavior differs; add Live-only cutover script based on prior safe deployment script with fresh baseline.

- [ ] Run all JavaScript test files, full Python suite, Ruff and Git diff check. Verify no credentials in diffs.
- [ ] Prepare immutable new Live release from exact feature commit; verify API/html hashes and import paths.
- [ ] Check Production Live + Warehouse preflight; require admin-approved sudo only for final Live 8080 switch.
- [ ] After cutover, verify both services and viewer/admin rights, camera/PTZ performance, backup and rollback.
