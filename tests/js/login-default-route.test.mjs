import test from "node:test";
import assert from "node:assert/strict";

test("successful sign-in without next opens the Warehouse dashboard", async () => {
  const keys = ["location", "localStorage", "document", "window", "history", "fetch", "requestAnimationFrame"];
  const previous = Object.fromEntries(keys.map(key => [key, globalThis[key]]));
  const redirects = [];
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, {
      textContent: "", value: "sample-token", disabled: false,
      setAttribute() {}, focus() {}, addEventListener(_event, handler) { this.handler = handler; },
    });
    return elements.get(id);
  };
  globalThis.location = {pathname: "/login", search: "", hash: "", replace: value => redirects.push(value)};
  globalThis.localStorage = {getItem: () => "vi", setItem() {}};
  globalThis.document = {documentElement: {lang: "vi"}, getElementById: element, querySelectorAll: () => []};
  globalThis.window = {matchMedia: () => ({matches: false})};
  globalThis.history = {replaceState() {}};
  globalThis.requestAnimationFrame = callback => callback();
  globalThis.fetch = async () => ({ok: true, json: async () => ({ok: true})});
  try {
    await import("../../src/tunglam_apriltag/web_assets/login.js?default-route-test");
    await element("loginForm").handler({preventDefault() {}});
    assert.deepEqual(redirects, ["/#/warehouse"]);
  } finally {
    for (const key of keys) {
      if (previous[key] === undefined) delete globalThis[key];
      else globalThis[key] = previous[key];
    }
  }
});
