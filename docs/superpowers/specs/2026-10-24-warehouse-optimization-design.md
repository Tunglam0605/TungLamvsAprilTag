# Warehouse RC2 24/7 Optimization Design (2026-10-24)

## Intent
Reduce unnecessary 25-slot/two-camera warehouse processing while preserving deployed RC2 occupancy safety and offering a measurable adaptive-learning shadow mode.

## Constraints
- Base commit fd6c728ff7ee9776917841132f020f2af5f777df, isolated development worktree.
- Do not modify, restart, or deploy running warehouse/live services, runtime TOML, SQLite, live adaptive JSON or MQTT.
- Default remains adaptive **assist**, while opt-in **shadow** prevents adaptive-only evidence from voting EMPTY.
- Debug diagnostics available on demand, never built without preview clients.
- Async background adaptive cache writes must coalesce, preserve atomic replace and allow a guaranteed close flush.
- Accept old bit_match_visible_threshold on input but stop advertising/emitting the ineffective setting in outgoing UI/config.
- Old cache pruning requires separate acceptance/backup and is deferred.

## Approaches
1. No change: no risk but wasteful debug/IO and unbounded learning authority.
2. Disable adaptive entirely: safer authority but lighting-driven missed-visible regression.
3. **Selected:** performance cleanup plus per-camera assist/shadow opt-in; do not change defaults on production.

## Architecture
Capture -> bit matcher (standard bits + adaptive candidate/learning) -> authorized visibility evidence -> FSM -> state/history/MQTT. In assist, current OR logic remains. In shadow, adaptive candidate is only diagnostic; standard bit_match alone votes. Frame debug generation is lazy. AdaptiveReferenceStore uses a single coalescing persistence worker; manager closes after joining workers, guaranteeing flush or surfacing errors.

## Verification
- Baseline 708 pytest passed, 6 skipped.
- Shadow learns but does not promote adaptive-only candidate; assist behavior unchanged.
- Background save nonblocking during simulated slow disk, close flushes latest state.
- Legacy config loads, new config omits no-op field.
- All existing tests and lint pass; production untouched.
