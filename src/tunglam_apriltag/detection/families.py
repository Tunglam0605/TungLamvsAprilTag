"""AprilTag families supported by the bundled pupil-apriltags detector."""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class TagFamilyInfo:
    """One detector family and the IDs that can be printed from it."""

    name: str
    id_count: int

    @property
    def maximum_id(self) -> int:
        """Return the largest valid zero-based tag ID in this family."""
        return self.id_count - 1


DEFAULT_TAG_FAMILY = "tagStandard41h12"

# Values are read from the native AprilTag family definitions bundled with
# pupil-apriltags 1.0.4.post11, the detector version used by this project.
TAG_FAMILIES = (
    TagFamilyInfo("tag16h5", 30),
    TagFamilyInfo("tag25h9", 35),
    TagFamilyInfo("tag36h11", 587),
    TagFamilyInfo("tagCircle21h7", 38),
    TagFamilyInfo("tagCircle49h12", 65_535),
    TagFamilyInfo("tagCustom48h12", 42_211),
    TagFamilyInfo("tagStandard41h12", 2_115),
    TagFamilyInfo("tagStandard52h13", 48_714),
)

_BY_NAME = {family.name: family for family in TAG_FAMILIES}


def tag_family_info(name: str) -> TagFamilyInfo:
    """Return the supported family metadata or reject an unknown family."""
    try:
        return _BY_NAME[name]
    except KeyError as exc:
        raise ValueError(f"Unsupported AprilTag family: {name}") from exc


def tag_family_catalog(*, grid_limit: int) -> tuple[dict[str, int | str], ...]:
    """Return the JSON-safe family catalog needed by the warehouse setup UI."""
    return tuple(
        {
            "name": family.name,
            "id_count": family.id_count,
            "maximum_id": family.maximum_id,
            "grid_limit": min(family.id_count, grid_limit),
        }
        for family in TAG_FAMILIES
    )

