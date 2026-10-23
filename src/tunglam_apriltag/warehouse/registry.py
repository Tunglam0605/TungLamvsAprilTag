"""Validated slot-to-camera registry, independent of HTTP adapters."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable


@dataclasses.dataclass(frozen=True)
class SlotCameraView:
    """One camera's normalised view of a physical warehouse slot."""

    camera_id: str
    roi_x: float = 0.0
    roi_y: float = 0.0
    roi_width: float = 1.0
    roi_height: float = 1.0
    priority: int = 0
    reference_version: int | None = None
    reference_family: str | None = None
    reference_tag_id: int | None = None
    reference_expected_bits: str | None = None
    reference_corners: tuple[tuple[float, float], ...] = ()
    reference_source: str | None = None
    reference_status: str | None = None

    @property
    def has_bit_match_reference(self) -> bool:
        """Return whether this view contains a complete persisted matcher reference."""
        return (
            self.reference_version == 1
            and bool(self.reference_family)
            and self.reference_tag_id is not None
            and bool(self.reference_expected_bits)
            and len(self.reference_corners) == 4
        )

    @property
    def commissioning_source(self) -> str:
        """Return the reference origin while keeping old configurations valid."""
        return self.reference_source or ("scan" if self.has_bit_match_reference else "none")

    @property
    def commissioning_status(self) -> str:
        """Return whether occupancy evidence may use this persisted reference."""
        return self.reference_status or (
            "ACTIVE" if self.has_bit_match_reference else "UNCOMMISSIONED"
        )

    def contains(self, center_x: float, center_y: float, width: int, height: int) -> bool:
        """Return whether a full-frame pixel coordinate is inside this slot ROI."""
        x = center_x / max(width, 1)
        y = center_y / max(height, 1)
        return self.roi_x <= x <= self.roi_x + self.roi_width and self.roi_y <= y <= (
            self.roi_y + self.roi_height
        )


@dataclasses.dataclass(frozen=True)
class SlotConfig:
    """Stable identity and expected AprilTag for one physical slot."""

    slot_id: str
    row: int
    column: int
    tag_id: int
    enabled: bool = True
    views: tuple[SlotCameraView, ...] = ()

    @property
    def monitored(self) -> bool:
        """Whether this physical slot currently has at least one camera view."""
        return self.enabled and bool(self.views)


class SlotRegistry:
    """Validated immutable registry used by observation association and FSMs."""

    def __init__(
        self,
        slots: Iterable[SlotConfig],
        *,
        camera_ids: Iterable[str],
        rows: int,
        columns: int,
    ) -> None:
        """Validate and index slots while preserving physical row-major order."""
        self.rows = rows
        self.columns = columns
        self.slots = tuple(sorted(slots, key=lambda slot: (slot.row, slot.column)))
        known_cameras = set(camera_ids)
        self._validate(known_cameras)
        self._by_id = {slot.slot_id: slot for slot in self.slots}
        self._by_tag = {slot.tag_id: slot for slot in self.slots}

    def by_id(self, slot_id: str) -> SlotConfig:
        """Return a slot by stable ID, raising ``KeyError`` when unknown."""
        return self._by_id[slot_id]

    def by_tag(self, tag_id: int) -> SlotConfig | None:
        """Return the slot assigned to an AprilTag ID, if configured."""
        return self._by_tag.get(tag_id)

    def views_for_camera(self, camera_id: str) -> tuple[tuple[SlotConfig, SlotCameraView], ...]:
        """Return monitored slot/view pairs assigned to one camera."""
        return tuple(
            (slot, view)
            for slot in self.slots
            for view in slot.views
            if slot.monitored and view.camera_id == camera_id
        )

    def _validate(self, camera_ids: set[str]) -> None:
        """Reject ambiguous identities, positions and invalid camera ROIs."""
        slot_ids = [slot.slot_id for slot in self.slots]
        positions = [(slot.row, slot.column) for slot in self.slots]
        tag_ids = [slot.tag_id for slot in self.slots]
        if len(slot_ids) != len(set(slot_ids)):
            raise ValueError("slot IDs must be unique")
        if len(positions) != len(set(positions)):
            raise ValueError("slot positions must be unique")
        if len(tag_ids) != len(set(tag_ids)):
            raise ValueError("slot tag IDs must be unique")
        for slot in self.slots:
            if not slot.slot_id or slot.row < 1 or slot.column < 1:
                raise ValueError("slot id and position must be valid")
            if self.rows and slot.row > self.rows or self.columns and slot.column > self.columns:
                raise ValueError("slot position is outside the warehouse grid")
            seen_cameras: set[str] = set()
            for view in slot.views:
                if view.camera_id not in camera_ids:
                    raise ValueError("slot view references an unknown camera")
                if view.camera_id in seen_cameras:
                    raise ValueError("a slot cannot repeat the same camera view")
                seen_cameras.add(view.camera_id)
                if (
                    view.roi_x < 0.0
                    or view.roi_y < 0.0
                    or view.roi_width <= 0.0
                    or view.roi_height <= 0.0
                    or view.roi_x + view.roi_width > 1.0
                    or view.roi_y + view.roi_height > 1.0
                ):
                    raise ValueError("slot view ROI must stay inside the source frame")
                reference_fields = (
                    view.reference_version,
                    view.reference_family,
                    view.reference_tag_id,
                    view.reference_expected_bits,
                    view.reference_corners,
                )
                if any(value not in (None, "", ()) for value in reference_fields):
                    if not view.has_bit_match_reference:
                        raise ValueError("slot view matcher reference must be complete")
                    if view.reference_tag_id != slot.tag_id:
                        raise ValueError("slot view reference tag ID must match the slot tag ID")
                    if any(bit not in {"0", "1"} for bit in view.reference_expected_bits or ""):
                        raise ValueError("slot view expected bits must contain only 0 and 1")
                    for corner in view.reference_corners:
                        if len(corner) != 2 or not all(0.0 <= value <= 1.0 for value in corner):
                            raise ValueError("slot view reference corners must be normalized")
                    if view.commissioning_source not in {"scan", "manual"}:
                        raise ValueError("slot view reference source must be 'scan' or 'manual'")
                    if view.commissioning_status not in {"ACTIVE", "PENDING_VERIFICATION"}:
                        raise ValueError(
                            "slot view reference status must be ACTIVE or PENDING_VERIFICATION"
                        )

    @classmethod
    def from_legacy(cls, warehouse: object, cameras: Iterable[object]) -> SlotRegistry:
        """Map schema-v1 grid/tag_ids configuration to full-frame slot views."""
        camera_items = tuple(cameras)
        slots = []
        for index, tag_id in enumerate(warehouse.tag_ids()):
            row, column = divmod(index, warehouse.columns)
            views = tuple(
                SlotCameraView(camera.camera_id)
                for camera in camera_items
                if getattr(camera, "enabled", True) and camera.accepts(tag_id)
            )
            slots.append(
                SlotConfig(
                    slot_id=f"R{row + 1:02d}C{column + 1:02d}",
                    row=row + 1,
                    column=column + 1,
                    tag_id=tag_id,
                    views=views,
                )
            )
        return cls(
            slots,
            camera_ids=(camera.camera_id for camera in camera_items),
            rows=warehouse.rows,
            columns=warehouse.columns,
        )

