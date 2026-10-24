"""Latest-frame handoff: one slot, no queue and bounded shutdown waits."""

from __future__ import annotations

import threading

import numpy as np


def _frame(marker: int, sequence: int) -> tuple[np.ndarray, float, int, int]:
    return np.full((3, 4, 3), marker, dtype=np.uint8), float(sequence), sequence, 7


def test_latest_frame_mailbox_overwrites_old_frames_without_backlog() -> None:
    from tunglam_apriltag.camera.frame_mailbox import LatestFrameMailbox

    mailbox = LatestFrameMailbox()
    stop = threading.Event()
    mailbox.publish(_frame(1, 1))
    mailbox.publish(_frame(2, 2))
    mailbox.publish(_frame(3, 3))

    frame = mailbox.next_after(0, stop)
    assert frame is not None
    assert frame[2] == 3
    assert int(frame[0][0, 0, 0]) == 3
    stop.set()
    assert mailbox.next_after(3, stop) is None


def test_mailbox_clear_drops_previous_session_and_copy_does_not_alias() -> None:
    from tunglam_apriltag.camera.frame_mailbox import LatestFrameMailbox

    mailbox = LatestFrameMailbox()
    stop = threading.Event()
    mailbox.publish(_frame(5, 10))

    selected = mailbox.copy_after(after_sequence=None, stop_event=stop, timeout_s=0)
    assert selected is not None
    selected[0][0, 0, 0] = 250
    assert int(mailbox.latest[0][0, 0, 0]) == 5

    mailbox.clear()
    assert mailbox.latest is None
    assert mailbox.copy_after(after_sequence=None, stop_event=stop, timeout_s=0) is None
    mailbox.publish(_frame(6, 11))
    assert mailbox.next_after(10, stop)[2] == 11


def test_mailbox_finished_unblocks_processing_wait_without_fake_frame() -> None:
    from tunglam_apriltag.camera.frame_mailbox import LatestFrameMailbox

    mailbox = LatestFrameMailbox()
    stop = threading.Event()
    entered = threading.Event()
    result = []

    def wait_for_frame() -> None:
        entered.set()
        result.append(mailbox.next_after(0, stop))

    thread = threading.Thread(target=wait_for_frame)
    thread.start()
    assert entered.wait(timeout=1.0)
    mailbox.finish()
    thread.join(timeout=1.0)

    assert not thread.is_alive()
    assert result == [None]
    assert mailbox.finished is True


def test_mailbox_stop_cancels_latest_frame_delivery() -> None:
    from tunglam_apriltag.camera.frame_mailbox import LatestFrameMailbox

    mailbox = LatestFrameMailbox()
    stop = threading.Event()
    mailbox.publish(_frame(1, 1))
    stop.set()
    assert mailbox.next_after(0, stop) is None
    assert mailbox.copy_after(after_sequence=None, stop_event=stop, timeout_s=0) is None


def test_worker_mailbox_preserves_preview_aliases_and_resets_between_sessions() -> None:
    from tunglam_apriltag.camera.manager import CameraWorker
    from tunglam_apriltag.camera.models import CameraConfig

    camera = CameraConfig(
        camera_id="capture-a", label="A", zone="warehouse", source="rtsp://host/live"
    )
    worker = CameraWorker(camera, presence_callback=None)

    assert worker._frame_ready is worker._frame_mailbox.ready
    generation = worker._begin_connection()
    with worker._frame_ready:
        worker._latest_frame = _frame(7, 4)
    assert worker._frame_mailbox.latest is worker._latest_frame
    assert worker._next_frame(0)[2] == 4

    worker._begin_connection()
    assert worker._connection_generation == generation + 1
    assert worker._frame_mailbox.latest is None
    assert worker._latest_frame is None

    worker._frame_mailbox.publish(_frame(9, 5))
    assert worker._next_frame(4)[2] == 5
    worker.stop()
    assert worker._next_frame(4) is None
