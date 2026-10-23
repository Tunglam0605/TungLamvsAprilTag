# Live Warehouse-style UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship Warehouse-styled Live :8080 and safe shared PTZ controls without affecting Warehouse :8081.

**Architecture:** The existing Live HTTP server serves an explicit subset of shared Warehouse assets. Live frontend adapts its own API and camera states into `CameraStreams`; `PtzControls` retains `PtzMotion` sequencing and capability gating.

**Tech Stack:** Python stdlib HTTP server, pytest, existing ES modules/CSS, browser smoke.

**Spec:** docs/superpowers/specs/2026-10-23-live-monitor-ui-design.md

## Global Constraints
- Stage separately, never mutate production until tests complete; preserve rollback.
- Live 3 RTSP/PTZ, Warehouse 2 AprilTag/25 slots/MQTT; no cross-role reads/writes.
- No secrets to logs; keep original independent Live auth/role behavior.
- Reuse app.css, CameraStreams, PtzControls and PtzMotion, preserving Warehouse defaults.

## Review Focus
- Offline camera never breaks working previews or falsely enables PTZ.
- Pointer release during in-flight MOVE delivers STOP afterwards.
- Expired Live session never redirects to Warehouse login page.
- Unsupported zoom (camera 4), unreachable camera 5 show disabled/unavailable.
- Unknown/traversal asset requests return 404 without exposing files.

---

### Task 1: Live HTML and safe shared asset delivery

**Files:** Modify `runtime/live_web.py`, `runtime/live_page.py`; create `web_assets/live-monitor.html`, `web_assets/live-monitor.css`; add `tests/test_live_ui.py`.

**Interfaces:** GET / renders Live shell; GET /assets/<explicit whitelist> serves packaged, cache-safe CSS/JS/logo. Existing API routes and auth unchanged.

- [ ] Write failing HTTP integration tests for AUBOT shell, shared app CSS/JS, unknown asset blocked and API protected.
- [ ] Run focused tests; expect RED on missing static endpoint.
- [ ] Implement template/asset allowlist and responsive Live shell.
- [ ] Run focused tests; expect GREEN.
- [ ] Commit task.

### Task 2: Shared camera/PTZ browser adaptation

**Files:** Modify `web_assets/camera-stream.js` to inject `ptzRequest`; create `web_assets/live-monitor.js`; adjust `ptz-controls.js` only for proven bug; extend `tests/test_live_ui.py`.

**Interfaces:** GET /api/status, /api/cameras, /api/cameras/<id>/ptz/capabilities; POST move/stop; `CameraStreams({getConfig,text,onOpenCamera,ptzRequest})`.

- [ ] Add failing contract test demonstrating missing shared PTZ injection/static frontend module.
- [ ] Run focused test; expect RED.
- [ ] Implement Live same-origin adapter, state synchronization, cards, PTZ errors and page lifecycle stop.
- [ ] Run tests and browser smoke; expect GREEN, no Warehouse behavior change.
- [ ] Commit task.

### Task 3: Verification and safe activation

**Files:** Create `deploy/README-live-ui-upgrade.md`; test existing PTZ and Live routes.

- [ ] Run full pytest suite, JS parse/browser smoke, verify unchanged Warehouse API.
- [ ] Run isolated localhost demo with test login; inspect layout and state.
- [ ] Prepare new release/cutover or record explicit privileges blocker. Never restart Warehouse.
- [ ] Confirm actual process/HTTP health after any Live switch. Physical PTZ movement requires explicit observation, not only 200.
