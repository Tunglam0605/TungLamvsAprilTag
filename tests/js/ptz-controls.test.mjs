import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {runInNewContext} from 'node:vm';

const asset = name => new URL(`../../src/tunglam_apriltag/web_assets/${name}`, import.meta.url);
const dataModule = source => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`;
const motion = dataModule(await readFile(asset('ptz-motion.js'), 'utf8'));
const source = (await readFile(asset('ptz-controls.js'), 'utf8'))
  .replace('import {api} from "./api.js";', 'const api = () => { throw new Error("unexpected real HTTP"); };')
  .replace('"./ptz-motion.js"', JSON.stringify(motion));
const {PtzControls} = await import(dataModule(source));

class Element extends EventTarget {
  constructor() {
    super(); this.children = []; this.dataset = {}; this.attributes = {};
    this.hidden = false; this.disabled = false;
    const values = new Set();
    this.classList = {add: v => values.add(v), remove: v => values.delete(v), contains: v => values.has(v)};
  }
  append(...elements) { this.children.push(...elements); }
  setAttribute(name, value) { this.attributes[name] = value; }
  setPointerCapture() {}
  remove() { this.removed = true; }
  focus() {}
}
globalThis.document = Object.assign(new EventTarget(), {
  createElement: () => new Element(), querySelectorAll: () => [], hidden: false,
});
globalThis.window = Object.assign(new EventTarget(), {
  matchMedia: () => ({matches: false}), clearTimeout, setTimeout,
});
globalThis.localStorage = {getItem: () => null};
const streamSource = (await readFile(asset('camera-stream.js'), 'utf8'))
  .replace('"./ptz-controls.js"', JSON.stringify(dataModule(source)))
  .replace('import {renderDetectionOverlay} from "./detection-overlay.js";', 'const renderDetectionOverlay = () => {};');
const {CameraStreams} = await import(dataModule(streamSource));
const event = (name, values = {}) => Object.assign(new Event(name, {cancelable: true}), values);
const flush = () => new Promise(resolve => setImmediate(resolve));

test('joystick probes first, then release and disposal both stop actual command flow', async () => {
  const calls = [];
  const control = new PtzControls(new Element(), 'crane', key => key, async (url, options) => {
    calls.push([url.split('/').at(-1), options?.body]);
    return {available: true, pan_tilt: true};
  });
  assert.ok(control.buttons.every(button => button.disabled));
  await control.togglePanel();
  assert.equal(control.panel.hidden, false);
  assert.ok(control.buttons.every(button => !button.disabled));
  const right = control.buttons[5];
  right.dispatchEvent(event('pointerdown', {button: 0, pointerId: 7}));
  await flush();
  right.dispatchEvent(event('pointerup', {pointerId: 7}));
  await control.motion.queue;
  assert.deepEqual(calls.slice(1), [['move', '{"pan":0.35,"tilt":0,"zoom":0}'], ['stop', '{}']]);
  right.dispatchEvent(event('pointerdown', {button: 0, pointerId: 8}));
  await flush();
  control.dispose();
  await control.motion.queue;
  assert.equal(calls.at(-1)[0], 'stop');
  assert.equal(control.root.removed, true);
});

test('late capability result cannot reopen disposed controls', async () => {
  let resolveProbe;
  const control = new PtzControls(new Element(), 'crane', key => key,
    () => new Promise(resolve => { resolveProbe = resolve; }));
  const pending = control.togglePanel();
  control.dispose();
  resolveProbe({available: true, pan_tilt: true});
  await pending;
  assert.equal(control.panel.hidden, true);
  assert.ok(control.buttons.every(button => button.disabled));
});

test('keyboard release and focus loss end steering', async () => {
  const calls = [];
  const control = new PtzControls(new Element(), 'crane', key => key, async url => {
    calls.push(url.split('/').at(-1)); return {available: true, pan_tilt: true};
  });
  await control.togglePanel();
  const button = control.buttons[1];
  button.dispatchEvent(event('keydown', {key: 'ArrowUp', repeat: false}));
  await flush();
  button.dispatchEvent(event('keyup', {key: 'ArrowUp'}));
  await control.motion.queue;
  button.dispatchEvent(event('keydown', {key: 'Enter', repeat: false}));
  await flush();
  button.dispatchEvent(event('blur'));
  await control.motion.queue;
  assert.deepEqual(calls, ['capabilities', 'move', 'stop', 'move', 'stop']);
  control.dispose();
});

test('stream owner stops PTZ on window blur, hidden document and route disconnect', async () => {
  const calls = [];
  const control = new PtzControls(new Element(), 'crane', key => key, async url => {
    calls.push(url.split('/').at(-1)); return {available: true, pan_tilt: true};
  });
  const streams = new CameraStreams({getConfig: () => ({cameras: []}), text: key => key});
  const card = new Element();
  streams.ptzByCard.set(card, control);
  streams.ptzControls.add(control);
  async function move() {
    await control.togglePanel();
    control.buttons[5].dispatchEvent(event('pointerdown', {button: 0, pointerId: 1}));
    await flush();
  }
  await move();
  window.dispatchEvent(event('blur'));
  await control.motion.queue;
  assert.equal(calls.at(-1), 'stop');
  await move();
  document.hidden = true;
  document.dispatchEvent(event('visibilitychange'));
  await control.motion.queue;
  document.hidden = false;
  assert.equal(calls.at(-1), 'stop');
  await move();
  const host = {
    dataset: {cameraSignature: 'crane'},
    querySelectorAll: selector => selector === '.camera-card' ? [card] : [],
    replaceChildren() { this.disconnected = true; },
  };
  streams.disconnect(host);
  await control.motion.queue;
  assert.equal(calls.at(-1), 'stop');
  assert.equal(streams.ptzControls.size, 0);
  assert.equal(host.disconnected, true);
});

test('operator config projection retains PTZ opt-in and produces a live joystick without exposing credentials', async () => {
  const app = await readFile(asset('app.js'), 'utf8');
  const keysStart = app.indexOf('const OPERATOR_CAMERA_KEYS =');
  const keys = app.slice(keysStart, app.indexOf('];', keysStart) + 2);
  const helpers = app.slice(app.indexOf('function cloneJsonValue('), app.indexOf('function setConfig('));
  const context = {};
  runInNewContext(`${keys}\n${helpers}\nglobalThis.project = projectOperatorConfig;`, context);
  const config = context.project({cameras: [{id: 'crane', label: 'Crane',
    role: 'live_monitor', enabled: true, ptz_enabled: true,
    source: 'rtsp://alice:private@camera/stream', onvif_port: 80, debug_enabled: true}]});
  const configured = config.cameras[0];
  assert.equal(configured.source, undefined);
  assert.equal(configured.onvif_port, undefined);
  assert.equal(configured.debug_enabled, undefined);
  const streams = new CameraStreams({getConfig: () => config, text: key => key});
  const frame = new Element();
  const card = {querySelector: () => frame};
  streams.updatePtz(card, configured, true, {id: 'crane', state: 'online'});
  assert.equal(streams.ptzControls.size, 1, 'operator Live view must contain a joystick');
  streams.removePtz(card);
  const disabled = context.project({cameras: [{id: 'fixed', role: 'live_monitor', ptz_enabled: false}]}).cameras[0];
  streams.updatePtz(card, disabled, true, {id: 'fixed', state: 'online'});
  assert.equal(streams.ptzControls.size, 0);
});
