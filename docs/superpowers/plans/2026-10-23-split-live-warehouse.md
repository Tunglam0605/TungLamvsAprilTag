# Independent Live and Warehouse Apps — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In one repository, run an independently stoppable Live Monitor on port 8080 and an independently stoppable Warehouse Vision on port 8081, with secure WebUIs and no shared camera workers.

**Architecture:** Shared camera capture/health primitives remain a non-running importable library. Two isolated app compositions own disjoint role-filtered camera sets, separate configurations, resource lifecycle and HTTP listeners. The existing production binary remains compatible until planned cutover.

**Tech Stack:** Python >=3.9, stdlib ThreadingHTTPServer, OpenCV/FFmpeg/VAAPI via existing camera modules, TOML, ONVIF, pytest, systemd.

**Spec:** [2026-10-23 design](../specs/2026-10-23-split-live-warehouse-design.md)

## Global Constraints

- Same GitHub repository. Final: Live :8080, Warehouse :8081; staging: Live :18080, Warehouse :18081.
- Do not touch, restart, shadow-write config for, or bind the production `tunglam-apriltag.service` without a separately authorized maintenance window.
- Keep current slot IDs, 25-slot registry, ROI, bit-match, occupancy FSM, history and MQTT/FMS contract.
- No camera passwords/session tokens in Git, logs, tests, or output.
- Live and Warehouse processes are independent; neither runs the other's camera roles.
- A WebUI OFF action releases workers/FFmpeg/RTSP while preserving its own administrator WebUI; independent systemd stop additionally stops the HTTP listener.
- Final deployment may not create two RTSP readers for one physical camera.

## Review Focus

1. Repeated rapid on/off (including stop during startup) must not leave background processes/threads or resurrect stopped workers.
2. A malformed mixed-role camera update must not attach workers from the other application or drop existing warehouse slot views.
3. FMS retained MQTT status after disabling Warehouse must not impersonate fresh occupancy; establish explicit receiver-compatible behavior before production cutover.
4. A PTZ move racing Live OFF must be followed by a bounded STOP and fail closed; unauthenticated engine/PTZ control is rejected.
5. Port 8080 is presently occupied by production Warehouse; staging or independent service startup must not bind or replace it prematurely.

---

### Task 1: Role-scoped configuration and process ownership

**Files:**
- Create: `src/tunglam_apriltag/runtime/role_scope.py`
- Test: `tests/test_role_scope.py`

**Interfaces:**
- `scope_monitoring_config(config: MonitoringConfig, role: Literal["live_monitor", "warehouse_vision"]) -> MonitoringConfig`
- `validate_camera_ownership(config: MonitoringConfig, role: str) -> None`, raises `ValueError` on mismatched roles or dangling slot view.

- [ ] Write tests: two live + two warehouse camera configs partition into the correct disjoint sets; Warehouse retains registry and integration; Live has no slots, no active integration, no warehouse IDs; rejects invalid role/mixed config/dangling references.
- [ ] Run `pytest -q tests/test_role_scope.py`; expect missing module/symbol failure.
- [ ] Implement pure role partition with `dataclasses.replace` preserving immutable input and explicit boundary validation.
- [ ] Run the focused tests, then full `pytest -q`; document unrelated baseline failures.
- [ ] Commit scoped code/tests.

### Task 2: Reusable idempotent engine lifecycle

**Files:**
- Create: `src/tunglam_apriltag/runtime/engine.py`
- Test: `tests/test_engine_lifecycle.py`

**Interfaces:**
- `EngineController(start: Callable[[], None], stop: Callable[[], None], initially_enabled: bool = False)`
- `start() -> dict`, `stop() -> dict`, `status() -> dict`. State enum/strings `STARTING/RUNNING/STOPPING/STOPPED/FAILED`; serialize transitions.

- [ ] Write tests with a resource-owning fake: idempotent start/stop; close exactly once per active run; start after stop; exception produces FAILED; competing transitions never overlap; status observable.
- [ ] Run `pytest -q tests/test_engine_lifecycle.py`; expect missing module/symbol failure.
- [ ] Implement minimal lock-protected lifecycle with documented error state and safe cleanup; avoid spawning an extra supervisor process.
- [ ] Run tests, then full suite; commit scoped code/tests.

### Task 3: Live-only app composition

**Files:**
- Create: `src/tunglam_apriltag/live_monitor/application.py`, `src/tunglam_apriltag/live_monitor/__init__.py`
- Test: `tests/test_live_monitor_application.py`

**Interfaces:**
- `LiveMonitorApplication(config_path: Path, operator_token: str, admin_token: str)`
- `start_engine()`, `stop_engine()`, `engine_status()`, `camera_status()`, `camera_preview(camera_id)`, `ptz_stop(camera_id)` and bounded PTZ operation methods.

- [ ] RED: live-role manager receives only 3 camera IDs; Warehouse detection/MQTT services are not constructed; OFF releases workers; PTZ STOP is called before shutdown; warehouse-role PTZ requests rejected.
- [ ] Implement app composition with scoped config, SessionStore or equivalent existing security and injectable camera manager/PTZ factory for offline tests.
- [ ] GREEN: focused tests and full suite; commit.

### Task 4: Live WebUI + authenticated API

**Files:**
- Create: `src/tunglam_apriltag/live_monitor/http.py`, `src/tunglam_apriltag/live_monitor/webui.py`, `src/tunglam_apriltag/live_monitor/assets/...`
- Modify: `pyproject.toml` to add `tunglam-live-webui`.
- Test: `tests/test_live_monitor_http.py`.

**Interfaces:** default :8080; port override for :18080 staging. Own login, camera status/preview, ONVIF PTZ, admin engine toggle and configuration endpoints; documented status semantics.

- [ ] RED: unavailable/unauthorized roles receive 401/403, CSRF protected on control, stale/disabled preview visibly marked; stop leaves login/settings reachable; camera view never offers warehouse configuration.
- [ ] Implement minimal separate HTTP handler and dedicated assets; reuse only shared source/health components, no Warehouse HTML.
- [ ] GREEN: focused HTTP tests and full suite; commit.

### Task 5: Warehouse-only composition + pause switch

**Files:**
- Modify: `src/tunglam_apriltag/web/application.py`, `src/tunglam_apriltag/web/http.py`, `src/tunglam_apriltag/webui.py`, `src/tunglam_apriltag/web_assets/app.html`, relevant JS.
- Create: `src/tunglam_apriltag/warehouse_vision/webui.py`; `tests/test_warehouse_engine.py`.

**Interfaces:** `tunglam-warehouse-webui`, default :8081; warehouse role-scoped camera manager. `POST /api/warehouse/engine` admin-only; UI remains reachable when OFF.

- [ ] RED: Warehouse never runs live camera workers/PTZ, OFF stops reference scan/camera workers and output loop, leaves history/settings readable; replay with ON matches legacy occupancy; repeated start/stop works; MQTT publishes no pseudo-fresh occupancy while stopped.
- [ ] Implement narrowly scoped composition and engine state management while preserving existing API compatibility until cutover.
- [ ] GREEN: focused tests and full suite; commit.

### Task 6: Migration, systemd and performance validation

**Files:**
- Create: `deploy/tunglam-live.service`, `deploy/tunglam-warehouse.service`, example environment/config; `scripts/split_monitoring_config.py`, `docs/split-runtime-runbook.md`, `tests/test_split_migration.py`.

- [ ] RED: migration of an isolated fixture copies credentials only into ignored restricted config, preserves original untouched, creates disjoint role lists and all existing Warehouse slot IDs/ROI/paths. Conflicting camera IDs fail closed.
- [ ] Implement dry-run/apply migration and atomic validation; create isolated systemd units with explicit data dirs and restart policies.
- [ ] GREEN: focused/full suite, lint/compile, staging smoke on 18080/18081, idle resource/port audit, bounded start/stop loops; commit.
- [ ] Produce rollback instructions and handoff. **DO NOT** move production ports or restart units in this task.

## Handoff
After code reaches the feature branch, open a PR against `main` with tests and migration gates. Operator explicitly approves a separate maintenance window before replacing the existing service on :8080.
