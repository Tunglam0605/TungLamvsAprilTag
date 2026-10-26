# Warehouse WebUI Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** One operational Warehouse dashboard (metrics, 25-slot grid, alerts, slot evidence), streamlined camera/role forms and navigation, and lower-rate safe engine controls.

**Architecture:** Modify only shared Warehouse frontend modules, bilingual strings and regression tests. Do not alter existing recognition/relocation/MQTT dataflow or Live assets. Retain server-side role ownership validation and public/qualification endpoints pending dependency evidence.

**Tech Stack:** Python 3.12 backend tests, ES modules (Node 24 test runner), HTML/CSS, RWMCP isolated Git worktree.

**Spec:** `docs/superpowers/specs/2026-10-26-warehouse-webui-consolidation-design.md`

## Global Constraints

- Production symlink/services/runtime TOML/SQLite must remain untouched; no cutover without user approval.
- Viewer can view Warehouse cameras, slot history and evidence but may not configure or toggle engine.
- Live Viewer continues to control PTZ; Live shared source must not be changed.
- Preserve 2 camera recognition, 5x5 slots, auto relocation, misalignment alerts, status debounce, evidence and MQTT.
- Keep Vietnamese/English and mobile access.
- Work branch: `feature/warehouse-webui-consolidation-20261026` from `bbf1889`.
- Test runtime: `PYTHONPATH=src /home/aubot/TungLamvsAprilTag-split-current/.venv/bin/python -m pytest -q` and `/home/aubot/.local/node-v24.19.0-linux-x64/bin/node --test tests/js/*.test.mjs`.

## Review Focus

1. Malicious Warehouse `POST /api/config` creates `role=live_monitor` even when hidden controls are removed: backend must reject (existing + new role test).
2. User reopens a formerly privileged camera URL after admin lock: backend/API remain deny-by-default, no sensitive field render.
3. 25-slot matrix includes `MISALIGNED` while reference relocation remains active: dashboard warning reflects status only, never modifies it.
4. Browser hidden/foreground and network failure: engine GET does not overlap or confuse WebUI connection status.
5. Mobile account menu: logout remains reachable with exactly one visible action while language/theme controls remain.

---

### Task 1: Warehouse-only camera editor

**Files:**
- Modify: `src/tunglam_apriltag/web_assets/app.html`
- Modify: `src/tunglam_apriltag/web_assets/camera-detail.js`
- Test: `tests/test_web_architecture.py`

**Interfaces:** `CameraDetail.cameraFromForm()` always returns `role: "warehouse_vision"`, `ptz_enabled: false` and preserves safe pre-existing `onvif_port` as latent config. `fillForm` no longer reads role/PTZ DOM.

- [ ] Step 1: Add a failing architecture regression for Warehouse form missing role selector, PTZ/ONVIF sections, and cameraFromForm locked role; run selected pytest, expect FAIL.
- [ ] Step 2: Remove misleading HTML selectors and simplify camera-detail visibility and serialization; no backend role change.
- [ ] Step 3: Run selected tests, check backend ownership negative test; expect PASS.
- [ ] Step 4: Commit isolated camera-form change.

### Task 2: One grid, dashboard navigation, clean controls

**Files:**
- Modify: `src/tunglam_apriltag/web_assets/app.html`
- Modify: `src/tunglam_apriltag/web_assets/app.js`
- Modify: `src/tunglam_apriltag/web_assets/warehouse.js`
- Modify: `src/tunglam_apriltag/web_assets/app.css`
- Modify: `src/tunglam_apriltag/web_assets/i18n.js`
- Test: `tests/test_web_architecture.py`
- Test: `tests/js/warehouse-state.test.mjs` or a focused new test as appropriate.

**Interfaces:** `#/warehouse` is default; `#/overview` is camera-view-only. One `warehouseGrid` and existing `selectSlot/loadSlotHistory` are authoritative. `warehouseAlerts` from `status.warehouse.matrix` presents MISALIGNED counts; `metricMisalignedSlots` is one extra statistic.

- [ ] Step 1: Add failing tests that require no `overviewWarehouseGrid` or `overviewMode`, dashboard metrics/alerts, default Warehouse route, no dead read-only notice/state filter, and single account-menu logout; run selected pytest, expect FAIL.
- [ ] Step 2: Move metrics to Warehouse view; remove second grid, overview mode toggle, dead `setReadOnly` and unreferenced `slotHistoryState`; retain hidden slot selector; simplify renderOverview to camera-only.
- [ ] Step 3: Add status-only misalignment banner and state counter, hide read-only ID editors on operational route, bilingual labels, and adjust logout/mobile layout; run selected pytest and Node tests, expect PASS.
- [ ] Step 4: Commit UI consolidation change.

### Task 3: Engine state without role polling

**Files:**
- Modify: `src/tunglam_apriltag/web_assets/runtime-toggle.js`
- Modify: `src/tunglam_apriltag/web_assets/app.js`
- Modify: `src/tunglam_apriltag/web_assets/i18n.js`
- Test: create `tests/js/runtime-toggle.test.mjs`

**Interfaces:** Export `WarehouseEngineControl` with `setCanControl(bool)`, `refresh()`, `pollIfDue(now, visible)` and `applyLanguage()`, injected `request`, `text`, `confirmAction` and DOM nodes. No standalone timer or `/api/v1/me` call.

- [ ] Step 1: Create failing Node tests for viewer denied toggle, /api/engine GET without /api/v1/me, STOP requiring confirmation (cancel makes no POST), START control for admin, throttled foreground polling; run Node file, expect FAIL.
- [ ] Step 2: Implement module class; inject app identity and existing dialog, refresh after a toggle, wire loop/visibility and localization; remove old standalone script tag.
- [ ] Step 3: Run Node tests and Python source architecture tests, expect PASS.
- [ ] Step 4: Commit engine-control change.

### Task 4: Integration evidence and acceptance handoff

**Files:**
- Modify: `docs/superpowers/specs/2026-10-26-warehouse-webui-consolidation-design.md` if rulings necessary.
- Create: `docs/superpowers/reviews/2026-10-26-warehouse-webui-audit.md` if useful.
- Test: existing full Python + Node suite, ruff if available, isolated browser UI smoke, negative role/API and Live PTZ regression.

**Interfaces:** No production writes. Review only source diff and test outputs. Browser acceptance URL only if a safe isolated preview server can be started without camera/MQTT side effects.

- [ ] Step 1: Run full test suites and static JS checks, record counts/failures.
- [ ] Step 2: Inspect route/menu/buttons in desktop/mobile browser against synthetic no-production state; record console and request cadence if feasible.
- [ ] Step 3: Recheck production service/listeners unchanged, Git diff boundaries, public history and qualification API retention, no modifications to Live PTZ; log residual risks.
- [ ] Step 4: Commit audit/test evidence and hand over isolated branch and preview URL; do not deploy.

## Task dependencies

Task 1 is independent of Task 2 except shared `app.html`. Task 3 consumes app.js navigation/identity hooks introduced by Task 2. Task 4 verifies all prior work. Work sequentially in the same isolated worktree; no subagents requested.

## Self-review

Coverage: all requested WebUI/dead-code/polling changes are mapped. External client usage of `/history` and qualification is explicitly unknown, so deletion is excluded. System status and engine status are separate. No backend recognition or SQLite change is in scope.