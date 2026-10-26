import test from "node:test";
import assert from "node:assert/strict";
import {WarehouseEngineControl} from "../../src/tunglam_apriltag/web_assets/runtime-toggle.js";

const labels = {
  engineStateRunning: "Running",
  engineStateStopped: "Stopped",
  engineStateUnknown: "Unknown",
  engineStart: "Start recognition",
  engineStop: "Stop recognition",
  engineStopTitle: "Stop engine?",
  engineStopWarning: "Recognition will stop; WebUI remains online.",
  engineChangeFailed: "Change failed",
};

function fixture({initial = "RUNNING", confirmation = false} = {}) {
  let clock = 100_000;
  let state = initial;
  let failRead = false;
  let accepted = confirmation;
  const calls = [];
  const confirmations = [];
  const root = {hidden: true};
  const stateChip = {textContent: "", className: "connection-pill connecting"};
  const switchButton = {
    hidden: true, disabled: false, textContent: "",
    addEventListener() {},
  };
  const control = new WarehouseEngineControl({
    root, stateChip, switchButton,
    now: () => clock,
    text: key => labels[key] || key,
    confirmAction: async args => {
      confirmations.push(args);
      return accepted;
    },
    request: async (path, options) => {
      calls.push({path, options});
      if (path !== "/api/engine") throw Error("Unexpected API");
      if (options?.method === "POST") {
        state = JSON.parse(options.body).enabled ? "RUNNING" : "STOPPED";
        return {state};
      }
      if (failRead) throw Error("Offline");
      return {state};
    },
  });
  return {
    control, root, stateChip, switchButton, calls, confirmations,
    setClock: value => {clock = value;},
    setAccepted: value => {accepted = value;},
    setFailRead: value => {failRead = value;},
  };
}

test("viewer sees engine state but cannot toggle it or fetch identity repeatedly", async () => {
  const f = fixture();
  f.control.setCanControl(false);
  await f.control.refresh();
  assert.equal(f.root.hidden, false);
  assert.equal(f.stateChip.textContent, "Running");
  assert.equal(f.stateChip.className, "connection-pill online");
  assert.equal(f.switchButton.hidden, true);
  await f.control.toggle();
  assert.deepEqual(f.calls.map(call => call.path), ["/api/engine"]);
});

test("admin STOP requires confirmation while START does not", async () => {
  const f = fixture();
  f.control.setCanControl(true);
  await f.control.refresh();
  assert.equal(f.switchButton.hidden, false);
  assert.equal(f.switchButton.textContent, "Stop recognition");

  await f.control.toggle();
  assert.equal(f.confirmations.length, 1);
  assert.equal(f.calls.filter(call => call.options?.method === "POST").length, 0);

  f.setAccepted(true);
  await f.control.toggle();
  assert.deepEqual(f.calls.filter(call => call.options?.method === "POST")
    .map(call => JSON.parse(call.options.body).enabled), [false]);
  assert.equal(f.stateChip.textContent, "Stopped");
  assert.equal(f.stateChip.className, "connection-pill offline");
  assert.equal(f.switchButton.textContent, "Start recognition");

  await f.control.toggle();
  assert.deepEqual(f.calls.filter(call => call.options?.method === "POST")
    .map(call => JSON.parse(call.options.body).enabled), [false, true]);
  assert.equal(f.confirmations.length, 2);
  assert.equal(f.stateChip.textContent, "Running");
});

test("polling is capped at 15 seconds and stops while the tab is hidden", async () => {
  const f = fixture();
  await f.control.refresh();
  assert.equal(f.calls.length, 1);
  f.setClock(110_000);
  await f.control.pollIfDue(110_000, true);
  assert.equal(f.calls.length, 1);
  f.setClock(115_000);
  await f.control.pollIfDue(115_000, true);
  assert.equal(f.calls.length, 2);
  f.setClock(145_000);
  await f.control.pollIfDue(145_000, false);
  assert.equal(f.calls.length, 2);
  await f.control.pollIfDue(145_000, true);
  assert.equal(f.calls.length, 3);
});

test("failed engine query remains distinct from WebUI connectivity", async () => {
  const f = fixture();
  f.control.setCanControl(true);
  f.setFailRead(true);
  await f.control.refresh();
  assert.equal(f.root.hidden, false);
  assert.equal(f.stateChip.textContent, "Unknown");
  assert.equal(f.stateChip.className, "connection-pill connecting");
  assert.equal(f.switchButton.hidden, true);
  assert.equal(f.calls.length, 1);
});
