import assert from "node:assert/strict";
import test from "node:test";

import {
  stateForWarehousePosition,
  countMisalignedSlots,
  cameraAssignmentsForPosition,
} from "../../src/tunglam_apriltag/web_assets/warehouse.js";

test("uses the live snapshot when a warehouse cell is first created", () => {
  const warehouse = {
    matrix: [
      ["EMPTY", "OCCUPIED"],
      ["FAULT", "MISALIGNED"],
    ],
  };

  assert.equal(stateForWarehousePosition(warehouse, 1, 1), "EMPTY");
  assert.equal(stateForWarehousePosition(warehouse, 1, 2), "OCCUPIED");
  assert.equal(stateForWarehousePosition(warehouse, 2, 1), "FAULT");
});

test("marks a cell unknown only when the runtime snapshot has no value", () => {
  assert.equal(stateForWarehousePosition({matrix: [["EMPTY"]]}, 2, 1), "UNKNOWN");
  assert.equal(stateForWarehousePosition(undefined, 1, 1), "UNKNOWN");
});

test("shows every assigned camera and keeps unassigned cells distinct", () => {
  const config = {
    cameras: [{id: "c1", label: "Camera mã"}, {id: "c2", label: "Camera mã 2"}],
    slots: [
      {row: 1, column: 1, views: [{camera_id: "c1"}, {camera_id: "c2"}]},
      {row: 1, column: 2, views: []},
    ],
  };
  assert.deepEqual(cameraAssignmentsForPosition(config, 1, 1), [
    {id: "c1", label: "Camera mã"},
    {id: "c2", label: "Camera mã 2"},
  ]);
  assert.deepEqual(cameraAssignmentsForPosition(config, 1, 2), []);
  assert.deepEqual(cameraAssignmentsForPosition(config, 9, 9), []);
});

test("counts only confirmed slot misalignment without changing warehouse verdicts", () => {
  const warehouse = {
    matrix: [
      ["EMPTY", "MISALIGNED", "UNKNOWN"],
      ["MISALIGNED", "PENDING_VERIFICATION", "OCCUPIED"],
    ],
  };
  assert.equal(countMisalignedSlots(warehouse), 2);
  assert.equal(warehouse.matrix[0][0], "EMPTY");
  assert.equal(warehouse.matrix[0][1], "MISALIGNED");
  assert.equal(countMisalignedSlots({matrix: []}), 0);
  assert.equal(countMisalignedSlots(undefined), 0);
});
