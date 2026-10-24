# Warehouse Vision RC2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce a separate, preflighted, rollback-safe RC2 package suitable for real-hardware acceptance.
**Architecture:** Preserve production config/data and package the tested source in an immutable worktree. Versioned shell scripts change only Python import paths through exact systemd drop-ins.
**Tech Stack:** Git worktrees, Bash, systemd, Python pytest, SQLite online backup, curl.
**Spec:** `docs/superpowers/specs/2026-10-24-warehouse-rc2-design.md`.

## Global Constraints
- Runtime services remain `tunglam-live-monitor.service` and `tunglam-warehouse-vision.service`.
- Release path is `/home/aubot/TungLamvsAprilTag-senior-rc2-20261024`.
- Do not install RC2 or restart production except in a supervised cutover authorized by the operator.
- Do not edit existing RC1 scripts, live/warehouse TOML or SQLite data.

## Review Focus
- Cutover must refuse preexisting unknown overrides.
- Rollback must refuse unmatched third-party drop-ins.
- Preflight must reject a dirty release or stopped production service.
- HTTP startup checks do not replace physical camera/PTZ/FMS tests.
- A transient broker disconnect must not produce an infinite retry loop.

### Task 1: RC2 assets and tests
**Files:**
- Create: `tests/test_senior_rc2_package.py`.
- Create: `deploy/senior-rc2-code-path.conf`.
- Create: `deploy/senior-rc2-cutover-root.sh`.
- Create: `deploy/senior-rc2-rollback-root.sh`.
- Create: `deploy/README-senior-rc2.md`.

**Interfaces:** RC2 package exports `--check` (read-only), `--apply` (root, restart), rollback (root); paths and drop-in identity agree.

- [ ] Write package contract tests checking release and rollback paths, existing unit names, no runtime-data writes, Bash syntax.
- [ ] Run them and confirm RED (missing RC2 assets).
- [ ] Implement new RC2 assets from proven RC1 scripts without altering RC1.
- [ ] Run package tests and Bash syntax until GREEN.
- [ ] Run full `PYTHONPATH=src pytest tests -q`, then commit only new files.

### Task 2: Immutable staging and preflight
**Files:** materialize `/home/aubot/TungLamvsAprilTag-senior-rc2-20261024` from Task 1 commit.

**Interfaces:** `--check` must pass without altering services or production configuration.

- [ ] Confirm target directory does not exist and current RC1/prod remain unchanged.
- [ ] Create detached clean RC2 worktree at exact Task 1 commit.
- [ ] Execute syntax checks and isolated `--check`; verify both service URLs and PIDs remain unchanged.
- [ ] Capture the candidate HEAD, test counts and exact operator cutover/rollback commands.
