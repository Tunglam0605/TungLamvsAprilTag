# Warehouse Vision WebUI consolidation design — 2026-10-26

## Intent and current evidence

Keep the 24/7 AprilTag/bit-match, auto-reference relocation, misalignment alerting, stable states, SQLite, MQTT and recovery contracts untouched. Production is the non-Git release symlink `TungLamvsAprilTag-split-current` -> `TungLamvsAprilTag-split-20261023-1535`, with Warehouse 8081 and Live 8080 active. The isolated source worktree at `TungLamvsAprilTag-warehouse-opt-20261024` has baseline 740 passing Python tests (+6 skipped) and 21 passing Node tests, and its warehouse app.html/runtime-toggle.js match production byte-for-byte.

## Approaches considered

1. **Chosen: one authoritative WarehouseView grid, with a dashboard-first route and separate camera-view route.** Move the metrics to the existing operational grid, show misaligned-slot alerts sourced from the existing status matrix, keep the history/evidence below the selected slot, remove only the duplicate overview grid. Reuse the existing camera-view component. Least risk, preserves history and mobile patterns.
2. Rebuild the overview as a new interactive grid and move history into a drawer. Duplicates/rewrites reliable slot-history logic, higher regression risk.
3. Keep both screens and visually hide one. Leaves duplicate DOM/state paths and deceptive navigation in code; rejected.

## Screens and permissions

| Route | Viewer | Admin | UI |
|---|---|---|---|
| `#/warehouse` (new default) | yes | yes | Metrics, one 25-slot grid, deviation warning and selected-slot history/evidence |
| `#/overview` | yes | yes | Warehouse camera images, stream quality/layout/fullscreen; no duplicate warehouse grid |
| `#/warehouse-settings` | no | yes | Existing editor for family, rows, columns, tag IDs, adaptive references |
| `#/cameras`, `#/camera/{id}`, `#/camera/new` | no | yes | Warehouse-only camera connection, detection mode, ROI and advanced tuning |
| `#/integration` | no | yes | MQTT settings |
| `#/admin-access` | yes | yes | Controlled elevation; account menu has only logout action per viewport |
| `/history` | existing guest contract | same | Retained due unverified external deep links; separate public metadata APIs unchanged |
| Live on 8080 | PTZ viewer allowed | admin configuration | Out of scope; shared Live assets and backend never changed |

History date/pagination and hidden slot selector are used, so they stay. Hidden state selector is unused (defaults all) and can be removed, while server-side history state query remains. Old read-only notice and uncalled `setReadOnly` may be removed; `setMode` remains sole permission-aware presentation path. Dormant qualification.js and public history API are retained until external usage is established.

## Engine and session controls

The global status SSE / status reconciliation remains the authority for WebUI connectivity. `/api/engine` is a separate recognition pipeline state source. The engine UI becomes a small component imported by app.js, uses already-fetched session capabilities (no 2.5-second identity poll), polls `/api/engine` no more than every 15 seconds while visible, immediately refreshes on a successful toggle and foreground. A stop request requires the existing accessible confirmation dialog and backend admin authorization. Invalid engine responses fail closed. Language labels remain bilingual.

## Boundaries, risks, verification

No camera/ROI/warehouse/MQTT business rules or database files are altered. Existing `validate_camera_ownership` rejects Live roles on the Warehouse backend; the frontend also locks new/edited camera records to `warehouse_vision`, with PTZ settings absent. Guest public history intentionally reveals position/date/state metadata (not RTSP credentials or evidence image bytes); deeper dependency audit before removal. Qualification capture is login-required and opt-in; its operator capability is a separate product-policy question, not silently changed.

Implementation happens on `feature/warehouse-webui-consolidation-20261026` in the existing isolated Git worktree. Run Python and Node regression suites, HTML/JS structure tests, role/API tests, and an isolated browser smoke check. Do not touch production symlink, services, config, SQLite, camera or MQTT endpoints; do not cut over without explicit permission.