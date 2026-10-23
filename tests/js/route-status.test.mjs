import assert from "node:assert/strict";
import test from "node:test";

import {shouldRefreshStatusOnRouteActivation} from "../../src/tunglam_apriltag/web_assets/route-status.js";

test("requests a current snapshot when an operational route is opened", () => {
  assert.equal(shouldRefreshStatusOnRouteActivation("warehouse"), true);
  assert.equal(shouldRefreshStatusOnRouteActivation("overview"), true);
  assert.equal(shouldRefreshStatusOnRouteActivation("camera"), true);
});

test("does not poll while opening a non-operational route", () => {
  assert.equal(shouldRefreshStatusOnRouteActivation("admin-access"), false);
});
