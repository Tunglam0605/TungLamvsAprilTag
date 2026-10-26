import test from "node:test";
import assert from "node:assert/strict";
import {api} from "../../src/tunglam_apriltag/web_assets/api.js";

test("expired session from an unknown hash returns to the Warehouse dashboard", async () => {
  const previousLocation = globalThis.location;
  const previousFetch = globalThis.fetch;
  const redirects = [];
  globalThis.location = {
    hash: "#/unknown",
    replace: target => redirects.push(target),
  };
  globalThis.fetch = async () => ({
    status: 401, ok: false,
    headers: {get: () => "application/json"},
    json: async () => ({error: "Unauthorized"}),
  });
  try {
    await assert.rejects(api("/api/status"), /Unauthorized/);
    assert.deepEqual(redirects, ["/login?next=%23%2Fwarehouse"]);
  } finally {
    globalThis.location = previousLocation;
    globalThis.fetch = previousFetch;
  }
});
