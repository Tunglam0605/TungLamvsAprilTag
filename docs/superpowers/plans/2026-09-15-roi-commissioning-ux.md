# ROI Commissioning Workspace Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` (recommended) or `executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make camera ROI commissioning a reviewable, editable workflow with one explicit save-and-apply step.

**Architecture:** Keep the existing `/scan`, selected-ROI verification, and manual-reference APIs. Extend the browser-side ROI geometry helpers for safe move/resize/corner edits, then make `CameraDetail` render a persistent ROI review list beside the frozen image and use pointer handles on the canvas. The server-side detection, adaptive learning, and stored ROI schema remain unchanged.

**Tech Stack:** Vanilla ES modules, Canvas 2D, CSS Grid, Node built-in test runner, pytest architecture tests.

**Spec:** User-approved ROI commissioning UX design in this Codex task (2026-09-15).

## Global Constraints

- Preserve existing normalized ROI and `manual_corners` data contracts.
- Never apply a draft ROI until the administrator explicitly uses the existing configuration save path.
- Retain a frozen snapshot while editing so pointer coordinates remain stable.
- Preserve automatic scan, per-ROI scan verification, and manual-reference fallback.
- No detection-algorithm or persistence-schema changes are in scope.

---

### Task 1: Testable ROI editing geometry

**Files:**
- Modify: `src/tunglam_apriltag/web_assets/roi-geometry.js`
- Create: `tests/js/roi-geometry.test.mjs`

**Interfaces:**
- Produces `translateRoi(roi, delta)`, `resizeRoiFromHandle(roi, handle, point)`, and `moveQuadCorner(corners, index, point)`.
- `CameraDetail` consumes normalized return values to edit only its draft ROI state.

- [x] Write tests proving a translated ROI stays inside the frame, a corner resize preserves a non-zero ROI, and a quadrilateral corner move is clamped to the frame.
- [x] Run `node --test tests/js/roi-geometry.test.mjs` and confirm the missing exports fail.
- [x] Add the smallest normalized geometry helpers required by those tests.
- [x] Re-run the Node test and confirm it passes.

### Task 2: Canvas manipulation and review list

**Files:**
- Modify: `src/tunglam_apriltag/web_assets/app.html`
- Modify: `src/tunglam_apriltag/web_assets/app.css`
- Modify: `src/tunglam_apriltag/web_assets/camera-detail.js`
- Modify: `src/tunglam_apriltag/web_assets/i18n.js`
- Modify: `tests/test_web_architecture.py`

**Interfaces:**
- Consumes draft ROI arrays already owned by `CameraDetail` and the Task 1 geometry helpers.
- Produces an accessible ROI review list, selected-item state, canvas move/resize/corner handles, a snapshot-refresh action, and a clear draft-save call to action.

- [x] Write a frontend architecture assertion for the review list and editable ROI actions, then run it to observe the expected failure.
- [x] Render an ROI review list with physical position, expected tag, commissioning status, and selected state.
- [x] Add pointer-handle interaction to move a rectangular ROI, resize it, or adjust four manual corners; keep click-to-select behavior intact.
- [x] Add a safe snapshot refresh that preserves draft ROI data and a visible warning that drafts require configuration save before runtime use.
- [x] Add bilingual strings and responsive CSS for the review workspace.
- [x] Re-run the focused architecture test and JavaScript syntax check.

### Task 3: Scan review and save clarity

**Files:**
- Modify: `src/tunglam_apriltag/web_assets/camera-detail.js`
- Modify: `src/tunglam_apriltag/web_assets/i18n.js`
- Modify: `tests/test_web_architecture.py`

**Interfaces:**
- Consumes scan detections returned by the current `/api/cameras/{id}/scan` endpoint.
- Produces grouped scan feedback: mapped, unassigned, pending, and error counts; it does not replace saved configuration without the existing save action.

- [x] Write a failing assertion for the scan summary and one explicit save-and-apply label.
- [x] Show a scan summary immediately after scanning and focus the first unresolved ROI.
- [x] Rename the final save affordance so it explains that it saves and applies the draft configuration.
- [x] Run focused browser-source, Node, and full test suites; run ruff and JavaScript syntax checks.
- [ ] Commit the completed UX change and deploy only after verification.
