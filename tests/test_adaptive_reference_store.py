"""Persistent adaptive-empty reference safety tests."""

from __future__ import annotations

import dataclasses
import json

import pytest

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


def test_store_retains_admin_visual_evidence_for_a_trusted_reference(tmp_path) -> None:
    """An administrator can inspect the exact accepted ROI samples after restart."""
    store = AdaptiveReferenceStore(tmp_path / "adaptive-empty-references.json")
    key = _key()
    snapshot = AdaptiveEmptyReferenceSnapshot(
        (0.5, -0.5, 0.5, -0.5),
        5,
        updated_at=1_700_000_000.0,
        initial_thumbnails=(b"first-thumbnail",),
        recent_thumbnails=(b"second-thumbnail",),
    )

    store.save(key, snapshot)

    assert AdaptiveReferenceStore(store.path).load(key) == snapshot
    assert AdaptiveReferenceStore(store.path).inspection_rows() == [
        {
            "reference_id": key.identifier(),
            "camera_id": "cam-a",
            "slot_id": "R01C01",
            "tag_id": 4,
            "samples": 5,
            "updated_at": 1_700_000_000.0,
            "initial_thumbnail_count": 1,
            "recent_thumbnail_count": 1,
            "thumbnail_count": 2,
            "similarity_threshold": 0.96,
        }
    ]
    assert AdaptiveReferenceStore(store.path).thumbnail(key.identifier(), 1) == b"second-thumbnail"


def test_schema_one_reference_remains_usable_but_has_no_visual_samples(tmp_path) -> None:
    """The deployed persistence cache predates thumbnails and must load unchanged."""
    key = _key()
    path = tmp_path / "adaptive-empty-references.json"
    path.write_text(
        (
            "{\"schema_version\":1,\"references\":{"
            f"\"{key.identifier()}\":{{\"key\":"
            f"{json.dumps(key.as_mapping(), separators=(',', ':'))},"
            "\"snapshot\":{\"reference\":[0.5,-0.5,0.5,-0.5],\"samples\":5}}}}"
        ),
        encoding="utf-8",
    )

    store = AdaptiveReferenceStore(path)

    assert store.load(key) == AdaptiveEmptyReferenceSnapshot((0.5, -0.5, 0.5, -0.5), 5)
    assert store.inspection_rows()[0]["thumbnail_count"] == 0


def test_background_cache_save_does_not_wait_for_slow_disk_and_close_flushes_latest(
    tmp_path, monkeypatch,
) -> None:
    import threading
    import time

    path = tmp_path / "async-cache.json"
    store = AdaptiveReferenceStore(path, background_writes=True)
    entered = threading.Event()
    release = threading.Event()
    real_write = store._write_snapshot

    def slow_write(references):
        entered.set()
        if not release.wait(timeout=5.0):
            raise OSError("simulated disk timeout")
        return real_write(references)

    monkeypatch.setattr(store, "_write_snapshot", slow_write)
    key = _key()
    first = AdaptiveEmptyReferenceSnapshot((0.5, -0.5, 0.5, -0.5), 5)
    latest = AdaptiveEmptyReferenceSnapshot((0.6, -0.4, 0.6, -0.4), 7)
    try:
        store.save(key, first)
        assert entered.wait(timeout=2.0)
        started = time.perf_counter()
        store.save(key, latest)
        assert time.perf_counter() - started < 0.5
    finally:
        release.set()
        store.close()

    assert AdaptiveReferenceStore(path).load(key) == latest


def test_background_cache_write_error_is_reported_on_close(tmp_path, monkeypatch) -> None:
    store = AdaptiveReferenceStore(tmp_path / "broken.json", background_writes=True)

    def fail_write(_references):
        raise OSError("device unavailable")

    monkeypatch.setattr(store, "_write_snapshot", fail_write)
    store.save(_key(), AdaptiveEmptyReferenceSnapshot((0.5, -0.5, 0.5, -0.5), 5))

    with pytest.raises(RuntimeError, match="adaptive reference"):
        store.close()


def test_persistence_failure_does_not_stop_live_recognition_callbacks(
    tmp_path, monkeypatch,
) -> None:
    store = AdaptiveReferenceStore(tmp_path / "broken-live.json", background_writes=True)
    key = _key()

    def fail_write(_references):
        raise OSError("simulated disk outage")

    monkeypatch.setattr(store, "_write_snapshot", fail_write)
    store.save(key, AdaptiveEmptyReferenceSnapshot((0.5, -0.5, 0.5, -0.5), 5))
    store._writer.join(timeout=2.0)
    assert not store._writer.is_alive()

    # The cache is ancillary to recognizing the frame; a failed disk must not
    # turn healthy cameras into processing faults. Shutdown still reports it.
    store.save(key, AdaptiveEmptyReferenceSnapshot((0.6, -0.4, 0.6, -0.4), 6))
    with pytest.raises(RuntimeError, match="adaptive reference"):
        store.close()
