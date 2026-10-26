import test from "node:test";
import assert from "node:assert/strict";
import {cameraFormToPayload, cameraSummary} from "../../src/tunglam_apriltag/web_assets/live-admin.js";

test("admin form writes only Live allowlisted fields and omits blank secret", () => {
  const request = cameraFormToPayload({
    id: "gate-1", label: "Cổng 1", zone: "Cổng",
    source: "", enabled: false, ptz_enabled: true,
    resolution_mode: "manual", width: "1280", height: "720",
    fps: "15", onvif_port: "8080", role: "warehouse_vision",
    token: "hidden",
  });
  assert.equal(request.id, "gate-1");
  assert.equal(request.ptz_enabled, true);
  assert.equal(request.enabled, false);
  assert.equal(request.onvif_port, 8080);
  assert.ok(!Object.hasOwn(request, "source"));
  assert.ok(!Object.hasOwn(request, "role"));
  assert.ok(!Object.hasOwn(request, "token"));
});

test("new source is included in admin save only when entered", () => {
  const record = cameraFormToPayload({
    id: "gate-2", label: "Cổng 2", zone: "Cổng",
    source: "rtsp://user:password@camera/stream", enabled: true,
    ptz_enabled: false, resolution_mode: "auto",
    width: "3840", height: "2160", fps: "10", onvif_port: "80",
  });
  assert.equal(record.source, "rtsp://user:password@camera/stream");
  assert.equal(record.fps, 10);
});

test("camera list summary cannot reveal a credential or host", () => {
  const summary = cameraSummary({
    id: "gate-1", label: "Cổng 1", enabled: true,
    fps: 15, ptz_enabled: true, source_configured: true,
    source: "rtsp://user:private@192.0.2.12/stream",
  });
  assert.match(summary, /Cổng 1/);
  assert.doesNotMatch(summary, /private|192\.0\.2\.12|rtsp/);
});
