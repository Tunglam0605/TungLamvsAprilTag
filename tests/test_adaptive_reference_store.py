"""Persistent adaptive-empty reference safety tests."""

from __future__ import annotations

import dataclasses

from tunglam_apriltag.detection.adaptive_reference_store import (
    AdaptiveReferenceKey,
    AdaptiveReferenceStore,
)
from tunglam_apriltag.detection.partial_tag_matcher import AdaptiveEmptyReferenceSnapshot


def _key(*, roi: tuple[float, float, float, float] = (0.1, 0.2, 0.3, 0.4)) -> AdaptiveReferenceKey:
    return AdaptiveReferenceKey(
        camera_id="cam-a",
        slot_id="R01C01",
        tag_id=4,
        family="tag36h11",
        expected_bits="1010",
        reference_corners=((0.1, 0.1), (0.2, 0.1), (0.2, 0.2), (0.1, 0.2)),
        roi=roi,
        canonical_size=96,
    )


def test_store_round_trip_rejects_changed_reference_geometry(tmp_path) -> None:
    store = AdaptiveReferenceStore(tmp_path / "adaptive-empty-references.json")
    key = _key()
    snapshot = AdaptiveEmptyReferenceSnapshot((0.5, -0.5, 0.5, -0.5), 5)

    store.save(key, snapshot)

    assert store.load(key) == snapshot
    assert store.load(dataclasses.replace(key, roi=(0.2, 0.2, 0.3, 0.4))) is None


def test_malformed_store_is_ignored_without_preventing_future_save(tmp_path) -> None:
    path = tmp_path / "adaptive-empty-references.json"
    path.write_text("{not-json", encoding="utf-8")
    store = AdaptiveReferenceStore(path)
    key = _key()
    snapshot = AdaptiveEmptyReferenceSnapshot((0.5, -0.5, 0.5, -0.5), 5)

    assert store.load(key) is None
    store.save(key, snapshot)
    assert AdaptiveReferenceStore(path).load(key) == snapshot
