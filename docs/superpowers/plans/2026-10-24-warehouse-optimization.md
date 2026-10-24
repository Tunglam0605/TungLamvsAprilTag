# Warehouse RC2 Optimization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Reduce warehouse pipeline hot-path work and make adaptive recognition shadowable.
**Architecture:** Small, backward-compatible changes to matcher, manager, serialization and store.
**Tech Stack:** Python 3.12 / pytest, NumPy/OpenCV, JSON, threading, TOML.
**Spec:** docs/superpowers/specs/2026-10-24-warehouse-optimization-design.md

## Global Constraints
- Branch feature/warehouse-opt-adaptive-shadow-20261024 only.
- Never modify live split-current data, config or systemd.
- Preserve RC2 defaults, acceptance and rollback route.
- Keep legacy input accepted and do not prune live cache.

## Review Focus
1. Adaptive-only candidates cannot vote EMPTY in shadow.
2. Worker restart honors new per-camera policy.
3. Background writes coalesce safely, clean close flushes latest.
4. Config output hides no-op setting while legacy input loads.
5. No-preview frames do not allocate 25 diagnostic entries.

---

### Task 1: Lazy bit-match preview debug
**Files:** src/tunglam_apriltag/camera/manager.py, tests/test_camera_manager_decomposition.py.
- [x] RED: test no-preview path never calls debug summary, live preview still does.
- [x] GREEN: construct debug tuple only inside preview branch.
- [x] Run focused tests and record evidence.

### Task 2: Adaptive assist/shadow control
**Files:** src/tunglam_apriltag/detection/partial_tag_matcher.py, src/tunglam_apriltag/camera/models.py, src/tunglam_apriltag/camera/config_persistence.py, src/tunglam_apriltag/camera/manager.py, tests/test_partial_tag_matcher.py, tests/test_web_monitoring.py.
**Interfaces:** CameraConfig.bit_match_adaptive_mode (assist/shadow, default assist), PartialTagMatcher.adaptive_empty_mode, TagVisibilityResult.adaptive_shadow_match.
- [x] RED: low-contrast adaptive-only cue is visible in assist but does not vote in shadow, still learns.
- [x] GREEN: matcher policy plus diagnostic candidate field.
- [x] RED: per-camera parse/serialize/validation and matcher manager wiring tests.
- [x] GREEN: config/manager mode plumbing; run focused tests.

### Task 3: Coalesced background cache persistence
**Files:** src/tunglam_apriltag/detection/adaptive_reference_store.py, src/tunglam_apriltag/camera/manager.py, tests/test_adaptive_reference_store.py.
**Interfaces:** AdaptiveReferenceStore(path, background_writes=False), flush(), close(); manager background mode.
- [x] RED: slow disk does not block save, close persists latest updates, failure visible.
- [x] GREEN: single writer with immutable snapshot, atomic writes, clean flush.
- [x] Run focused store and manager tests.

### Task 4: Retire ineffective visible threshold
**Files:** src/tunglam_apriltag/camera/config_persistence.py, src/tunglam_apriltag/web_assets/camera-detail.js, tests/test_web_monitoring.py.
- [x] RED: mapping/TOML output omit bit_match_visible_threshold, but old input accepted.
- [x] GREEN: remove output/JS payload field, retain parser and old model compatibility.
- [x] Run focused config/frontend tests.

### Final
- [x] Complete pytest suite and ruff.
- [x] Independent diff/security review, report status; no production cutover.
