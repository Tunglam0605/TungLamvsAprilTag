import test from "node:test";
import assert from "node:assert/strict";
import {mapLiveCameras, liveApi, shouldAutoPlayLive, parseHiddenLiveCameras, visibleLiveCameras, releaseHiddenLiveStreams} from "../../src/tunglam_apriltag/web_assets/live-adapter.js";
import {PtzMotion} from "../../src/tunglam_apriltag/web_assets/ptz-motion.js";
import {CameraStreams} from "../../src/tunglam_apriltag/web_assets/camera-stream.js";

test("maps only configured live cameras and preserves disconnected state", () => {
  const configured = [
    {id: "cam3", label: "Xưởng 3", ptz_enabled: true},
    {id: "cam4", label: "Xưởng 4", ptz_enabled: true},
    {id: "cam5", label: "Xưởng 5", ptz_enabled: true},
  ];
  const runtime = [
    {id: "cam3", state: "online", zone: "Xưởng", fps: 11.5, has_frame: true},
    {id: "cam4", state: "reconnecting", zone: "Xưởng", fps: 0, has_frame: false},
    {id: "warehouse-secret", state: "online", fps: 20},
  ];
  const {config, cameras} = mapLiveCameras(configured, runtime, true);
  assert.deepEqual(cameras.map(camera => [camera.id, camera.state]), [
    ["cam3", "online"], ["cam4", "reconnecting"], ["cam5", "offline"],
  ]);
  assert.equal(config[0].role, "live_monitor");
  assert.equal(cameras[0].fps, 11.5);
  assert.equal(cameras[1].ptz_enabled, true);
  assert.equal(config.some(camera => camera.id === "warehouse-secret"), false);
  assert.deepEqual(mapLiveCameras(configured, runtime, false).cameras.map(camera => camera.state), [
    "stopped", "stopped", "stopped",
  ]);
});

test("camera display selection excludes hidden cameras and preserves future additions", () => {
  const cameras = [{id: "a"}, {id: "b"}, {id: "c"}];
  const hidden = parseHiddenLiveCameras('["b", "b", null, 1]');
  assert.deepEqual(hidden, ["b"]);
  assert.deepEqual(visibleLiveCameras(cameras, hidden).map(camera => camera.id), ["a", "c"]);
  assert.deepEqual(visibleLiveCameras([...cameras, {id: "new"}], hidden).map(camera => camera.id), ["a", "c", "new"]);
  assert.deepEqual(visibleLiveCameras(cameras, ["a", "b", "c"]), []);
  assert.deepEqual(parseHiddenLiveCameras("{broken"), []);
  assert.deepEqual(parseHiddenLiveCameras('{"b":true}'), []);
});

test("hiding Live cards promptly releases their MJPEG activity without stopping another card", () => {
  const prior = [{id: "a"}, {id: "b"}, {id: "c"}];
  const active = new Set(["a", "b", "c"]);
  const host = {querySelectorAll: () => []};
  const streams = {
    isActive: (_host, id) => active.has(id),
    setActive: (_host, id, enabled) => enabled ? active.add(id) : active.delete(id),
  };
  releaseHiddenLiveStreams(streams, host, prior, [{id: "a"}, {id: "c"}]);
  assert.deepEqual([...active], ["a", "c"]);
});

test("Live API sends same-origin requests and errors locally on expired session", async () => {
  let options;
  const reply = await liveApi("/api/status", {}, async (path, requestOptions) => {
    assert.equal(path, "/api/status");
    options = requestOptions;
    return {ok: true, status: 200, json: async () => ({engine: {state: "RUNNING"}})};
  });
  assert.equal(options.credentials, "same-origin");
  assert.equal(reply.engine.state, "RUNNING");

  await assert.rejects(
    () => liveApi("/api/cameras/cam3/ptz/move", {method: "POST", body: "{}"}, async () => ({
      ok: false, status: 401, json: async () => ({error: "Login required"}),
    })),
    error => error.status === 401 && error.message === "Login required",
  );
});

test("PTZ STOP follows an in-flight MOVE without sending stale motion", async () => {
  let releaseMove;
  const inFlight = new Promise(resolve => { releaseMove = resolve; });
  const actions = [];
  const motion = new PtzMotion(async (action) => {
    actions.push(action);
    if (action === "move") await inFlight;
  });
  motion.start({pan: 0.2, tilt: 0, zoom: 0});
  await new Promise(resolve => setImmediate(resolve));
  const stopping = motion.stop();
  assert.deepEqual(actions, ["move"]);
  releaseMove();
  await stopping;
  assert.deepEqual(actions, ["move", "stop"]);
});

test("shared Warehouse viewer accepts a Live-scoped PTZ HTTP transport", () => {
  const saved = [globalThis.window, globalThis.document, globalThis.localStorage];
  globalThis.window = {addEventListener() {}, matchMedia: () => ({matches: false})};
  globalThis.document = {addEventListener() {}, querySelectorAll: () => []};
  globalThis.localStorage = {getItem: () => null};
  try {
    const ptzRequest = async () => ({ok: true});
    const streams = new CameraStreams({
      getConfig: () => ({cameras: []}),
      text: key => key,
      onOpenCamera() {},
      ptzRequest,
    });
    assert.equal(streams.ptzRequest, ptzRequest);
  } finally {
    [globalThis.window, globalThis.document, globalThis.localStorage] = saved;
  }
});

test("autoplay only online and visible cameras for layout switches", () => {
  const cameras = [{state: "online"}, {state: "reconnecting"}, {state: "online"}];
  assert.equal(shouldAutoPlayLive(cameras[0], "grid", 0, 0), true);
  assert.equal(shouldAutoPlayLive(cameras[1], "grid", 1, 0), false);
  assert.equal(shouldAutoPlayLive(cameras[2], "single", 2, 0), false);
  assert.equal(shouldAutoPlayLive(cameras[2], "single", 2, 2), true);
});

test("Live API times out stalled status requests so polling can recover", async () => {
  await assert.rejects(liveApi("/api/status", {}, (_path, opts) => new Promise((_resolve, reject) => {
    opts.signal.addEventListener("abort", () => reject(new Error("cancelled")));
  }), 5), /cancelled/);
});
