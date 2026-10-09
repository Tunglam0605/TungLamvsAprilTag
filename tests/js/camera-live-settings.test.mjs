import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const source = (await readFile(new URL('../../src/tunglam_apriltag/web_assets/camera-detail.js', import.meta.url), 'utf8'))
  .replace(/^import[\s\S]*?from\s+"[^"]+";\r?\n/gm, '');
const {CameraDetail} = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
class Element extends EventTarget {
  constructor() {
    super(); this.hidden = false; this.checked = false; this.value = ''; this.dataset = {};
    const values = new Set();
    this.classList = {
      add: value => values.add(value), remove: value => values.delete(value),
      toggle: (value, enabled) => enabled ? values.add(value) : values.delete(value),
    };
  }
  setAttribute() {}
  replaceChildren() {}
}
let elements;
globalThis.document = {getElementById: id => {
  if (!elements.has(id)) elements.set(id, new Element());
  return elements.get(id);
}};
globalThis.ResizeObserver = class { observe() {} };
const camera = (id, role) => ({id, role, label: id, source: 'rtsp://example/stream',
  zone: 'test', resolution_mode: 'auto', performance_mode: 'auto', width: 3840,
  height: 2160, fps: 15, enabled: true, ptz_enabled: role === 'live_monitor',
  draw_detections: true, debug_enabled: true});
function detail() {
  elements = new Map();
  const controller = new CameraDetail({
    getConfig: () => ({cameras: [camera('live', 'live_monitor'), camera('vision', 'warehouse_vision')], slots: []}),
    getStatus: () => ({cameras: []}), text: key => key,
    streams: {suspend() {}},
  });
  // Isolate settings lifecycle from image rendering, timers and ROI list rendering.
  controller.renderPreview = () => {};
  controller.renderDebug = () => {};
  controller.scheduleDebugRefresh = () => {};
  controller.updateAssignmentEditor = () => {};
  controller.renderRoiReview = () => {};
  controller.assignmentsForRois = rois => rois.map(() => '');
  return controller;
}

function assertLiveOnly(controller) {
  for (const id of ['roiSettings', 'detectionOverlaySetting', 'debugSetting', 'cameraDebugPanel', 'cameraVisionSettings']) {
    assert.equal(document.getElementById(id).hidden, true, `${id} must be hidden for Live`);
  }
  assert.equal(document.getElementById('cameraPtzSettings').hidden, false);
  assert.equal(controller.previewPanel.hidden, false);
}

test('opening Live camera hides recognition settings after initialization and language refresh', () => {
  const controller = detail();
  controller.open('live');
  assertLiveOnly(controller);
  controller.applyLanguage();
  assertLiveOnly(controller);
});

test('switching camera role hides and restores the appropriate settings', () => {
  const controller = detail();
  controller.open('vision');
  assert.equal(controller.roiSettings.hidden, false);
  const role = document.getElementById('cameraRole');
  role.value = 'live_monitor';
  role.onchange();
  assertLiveOnly(controller);
  role.value = 'warehouse_vision';
  role.onchange();
  assert.equal(controller.roiSettings.hidden, false);
  assert.equal(controller.overlaySetting.hidden, false);
  assert.equal(controller.debugSetting.hidden, false);
  assert.equal(document.getElementById('cameraVisionSettings').hidden, false);
  assert.equal(document.getElementById('cameraPtzSettings').hidden, true);
});

test('opening a new camera keeps ROI and diagnostic sections hidden', () => {
  const controller = detail();
  controller.open(null);
  assert.equal(controller.roiSettings.hidden, true);
  assert.equal(controller.overlaySetting.hidden, true);
  assert.equal(controller.debugSetting.hidden, true);
});
