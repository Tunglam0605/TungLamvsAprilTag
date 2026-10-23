import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";

const modulePath = new URL(
  "../../src/tunglam_apriltag/web_assets/roi-assignments.js",
  import.meta.url,
);
const source = await readFile(modulePath, "utf8");
const {mergeRoiAssignments} = await import(
  `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`
);

const roi = (x, y) => ({x, y, width: 0.1, height: 0.1});

test("editing one ROI preserves other assignments for the same camera", () => {
  const originalId1View = {
    camera_id: "camera-vp",
    roi_x: 0.1,
    roi_y: 0.1,
    roi_width: 0.1,
    roi_height: 0.1,
    reference_tag_id: 1,
  };
  const slots = [
    {id: "slot-0", tag_id: 0, views: [{camera_id: "camera-vp", roi_x: 0.1}]},
    {id: "slot-1", tag_id: 1, views: [originalId1View]},
  ];

  const merged = mergeRoiAssignments({
    slots,
    cameraId: "camera-vp",
    draftRois: [roi(0.7, 0.6)],
    draftRoiAssignments: ["slot-0"],
    draftScanDetections: [null],
    removedSlotIds: [],
  });

  assert.equal(merged[0].views[0].roi_x, 0.7);
  assert.deepEqual(merged[1].views, [originalId1View]);
});

test("explicit deletion removes only the selected camera assignment", () => {
  const otherCameraView = {camera_id: "camera-a", roi_x: 0.8};
  const slots = [
    {id: "slot-0", tag_id: 0, views: [{camera_id: "camera-vp", roi_x: 0.1}]},
    {
      id: "slot-1",
      tag_id: 1,
      views: [{camera_id: "camera-vp", roi_x: 0.2}, otherCameraView],
    },
  ];

  const merged = mergeRoiAssignments({
    slots,
    cameraId: "camera-vp",
    draftRois: [roi(0.3, 0.3)],
    draftRoiAssignments: ["slot-0"],
    draftScanDetections: [null],
    removedSlotIds: ["slot-1"],
  });

  assert.equal(merged[0].views[0].camera_id, "camera-vp");
  assert.deepEqual(merged[1].views, [otherCameraView]);
});

test("a scanned reference replaces the matching view without duplicating it", () => {
  const slots = [
    {id: "slot-0", tag_id: 0, views: [{camera_id: "camera-vp", roi_x: 0.1}]},
  ];
  const detection = {
    tag_id: 0,
    family: "tagStandard41h12",
    expected_bits: "1010",
    corners: [[0.2, 0.2], [0.3, 0.2], [0.3, 0.3], [0.2, 0.3]],
    reference_source: "scan",
    reference_status: "ACTIVE",
  };

  const merged = mergeRoiAssignments({
    slots,
    cameraId: "camera-vp",
    draftRois: [roi(0.2, 0.2)],
    draftRoiAssignments: ["slot-0"],
    draftScanDetections: [detection],
    removedSlotIds: [],
  });

  assert.equal(merged[0].views.length, 1);
  assert.equal(merged[0].views[0].reference_expected_bits, "1010");
  assert.equal(merged[0].views[0].reference_status, "ACTIVE");
});
