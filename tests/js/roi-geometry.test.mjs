import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";

const modulePath = new URL(
  "../../src/tunglam_apriltag/web_assets/roi-geometry.js",
  import.meta.url,
);
const source = await readFile(modulePath, "utf8");
const {
  moveQuadCorner,
  resizeRoiFromHandle,
  translateRoi,
} = await import(`data:text/javascript;base64,${Buffer.from(source).toString("base64")}`);

test("translateRoi keeps the complete ROI inside the normalized frame", () => {
  const roi = translateRoi(
    {x: 0.8, y: 0.7, width: 0.2, height: 0.3},
    {x: 0.4, y: 0.4},
  );
  assert.equal(roi.x, 0.8);
  assert.equal(roi.y, 0.7);
  assert.ok(roi.x + roi.width <= 1);
  assert.ok(roi.y + roi.height <= 1);
});

test("resizeRoiFromHandle keeps a non-zero ROI when a corner crosses its opposite side", () => {
  const roi = resizeRoiFromHandle(
    {x: 0.2, y: 0.2, width: 0.3, height: 0.3},
    "nw",
    {x: 0.8, y: 0.8},
  );

  assert.ok(roi.width >= 0.001);
  assert.ok(roi.height >= 0.001);
  assert.ok(roi.x >= 0 && roi.y >= 0);
  assert.ok(roi.x + roi.width <= 1 && roi.y + roi.height <= 1);
});

test("moveQuadCorner clamps an edited perspective corner to the normalized frame", () => {
  assert.deepEqual(
    moveQuadCorner(
      [[0.2, 0.2], [0.7, 0.2], [0.7, 0.7], [0.2, 0.7]],
      0,
      {x: -0.5, y: 1.5},
    ),
    [[0, 1], [0.7, 0.2], [0.7, 0.7], [0.2, 0.7]],
  );
});
