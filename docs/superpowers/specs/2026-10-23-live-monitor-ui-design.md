# Live Monitor UI — shared AUBOT Vision design

## Purpose
Replace bare Live :8080 styling and unreliable PTZ interaction with the Warehouse AUBOT Vision camera experience while keeping Live video-only and Warehouse recognition/MQTT isolated.

## Requirements
- Reuse Warehouse `app.css`, `CameraStreams`, `PtzControls`, `PtzMotion` and logo; Live gets AUBOT branding, responsive cards, status labels, grid/single/fullscreen, preview controls and safe error messages.
- Live auth cookies, operator/admin roles, and admin-only engine switch remain independent. Never expose credentials or inherit Warehouse login redirect.
- Only Live camera IDs from `/api/cameras` and runtime `/api/status`; do not show slots, detection, MQTT or Warehouse navigation.
- PTZ only when live-role, online, running and ONVIF-capable. Serialize MOVE then STOP, stop on pointer release/page blur and display unavailable axes. Camera 4 lacks zoom; camera 5 is ONVIF-unreachable.
- Serve a strict allowlist of static assets; no traversal, no unprotected camera streams.
- Production must stay on current symlink until verified; preserve backup and rollback. A PTZ 200 response is not evidence of physical motion.

## Approaches
1. **Selected:** share existing Warehouse frontend resources/components and inject an isolated Live API adapter (moderate integration, less future drift).
2. Mount entire Warehouse SPA on Live (rejected: missing warehouse API and bad auth coupling).
3. Copy only colors/controls (rejected: duplicated logic and PTZ divergence).

## Acceptance
Three camera cards with correct status; mobile and desktop layouts, stream start/stop/fullscreen; ONVIF capability-correct controls, ordered STOP; HTTP/auth/security regression; Warehouse untouched. Real physical PTZ verified separately or explicitly marked pending.