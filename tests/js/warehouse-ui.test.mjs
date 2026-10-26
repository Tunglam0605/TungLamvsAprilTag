import test from "node:test";
import assert from "node:assert/strict";
import {CameraDetail} from "../../src/tunglam_apriltag/web_assets/camera-detail.js";

test("Warehouse camera serializer rejects a stale Live role and PTZ values", () => {
  const fields = {
    cameraLabel: {value: "Nhận diện kho"}, cameraZone: {value: "Kho A"},
    cameraSource: {value: "rtsp://example.invalid/warehouse"},
    cameraProfile: {value: "1280x720"}, cameraFps: {value: "10"},
    cameraEnabled: {checked: true}, cameraRole: {value: "live_monitor"},
    cameraPtzEnabled: {checked: true}, cameraOnvifPort: {value: "8080"},
    cameraDetectorMaxWidth: {value: "1280"}, cameraMinimumTagEdge: {value: "14"},
    cameraDetectorMode: {value: "apriltag"}, cameraBitMatchMinimumBits: {value: "18"},
    cameraDetectorThreads: {value: "2"}, cameraQuadDecimate: {value: "1"},
  };
  const originalDocument = globalThis.document;
  globalThis.document = {getElementById: id => fields[id]};
  try {
    const editor = {
      cameraId: "warehouse-1",
      getConfig: () => ({
        cameras: [{
          id: "warehouse-1", tag_ids: [1], onvif_port: 91,
          role: "warehouse_vision", ptz_enabled: false,
        }],
        warehouse: {family: "tagStandard41h12"},
      }),
      setupModeToggle: {checked: true},
      draftRois: [{x: 0, y: 0, width: 1, height: 1}],
      cloneRoi: value => ({...value}),
      drawDetections: false, debugEnabled: false,
    };
    const payload = CameraDetail.prototype.cameraFromForm.call(editor);
    assert.equal(payload.role, "warehouse_vision");
    assert.equal(payload.ptz_enabled, false);
    assert.equal(payload.onvif_port, 91);
    assert.equal(payload.detector_mode, "apriltag");
  } finally {
    globalThis.document = originalDocument;
  }
});
