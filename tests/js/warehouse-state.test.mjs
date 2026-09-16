import assert from "node:assert/strict";
import test from "node:test";

import {stateForWarehousePosition} from "../../src/tunglam_apriltag/web_assets/warehouse.js";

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
