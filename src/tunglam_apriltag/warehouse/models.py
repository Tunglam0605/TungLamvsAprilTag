"""Warehouse layout model independent of camera or HTTP code."""

from __future__ import annotations

import dataclasses

from tunglam_apriltag.detection.families import DEFAULT_TAG_FAMILY

DEFAULT_WAREHOUSE_NAME = "Kho chính"
MAX_WAREHOUSE_GRID_CELLS = 1_000


@dataclasses.dataclass(frozen=True)
class WarehouseCell:
    """One manually overridden tag ID in the warehouse grid (1-based)."""

    row: int
    column: int
    tag_id: int


@dataclasses.dataclass(frozen=True)
class WarehouseConfig:
    """Operator-maintained physical layout used to name every expected tag."""

    rows: int = 0
    columns: int = 0
    start_tag_id: int = 0
    cells: tuple[WarehouseCell, ...] = ()
    name: str = DEFAULT_WAREHOUSE_NAME
    family: str = DEFAULT_TAG_FAMILY

    @property
    def configured(self) -> bool:
        """Return whether the grid has usable positive dimensions."""
        return self.rows > 0 and self.columns > 0

    def tag_ids(self) -> tuple[int, ...]:
        """Return final IDs in row-major order, including manual corrections."""
        if not self.configured:
            return ()
        overrides = {(cell.row, cell.column): cell.tag_id for cell in self.cells}
        return tuple(
            overrides.get(
                (row, column),
                self.start_tag_id + (row - 1) * self.columns + (column - 1),
            )
            for row in range(1, self.rows + 1)
            for column in range(1, self.columns + 1)
        )

