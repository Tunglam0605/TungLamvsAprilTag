from __future__ import annotations

import threading
import time
from http.client import HTTPConnection
from pathlib import Path

import cv2
import numpy as np
import pytest

from tunglam_apriltag.camera.manager import MonitoringConfig
from tunglam_apriltag.camera.models import CameraConfig, CameraSnapshot
from tunglam_apriltag.qualification.commissioning import (
    LiveQualificationCommissioning,
    QualificationCaptureError,
)
from tunglam_apriltag.qualification.manifest import read_manifest
from tunglam_apriltag.warehouse.models import WarehouseConfig
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig
from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler


def _service(tmp_path: Path, *, enabled: bool = True, frame_at: float | None = None):
    image = np.full((40, 60, 3), 128, dtype=np.uint8)
    assert cv2.rectangle(image, (10, 10), (30, 30), (255, 255, 255), 1) is not None
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    config = MonitoringConfig(
        cameras=(CameraConfig("cam-1", "Camera 1", "A", "rtsp://secret@example"),),
        warehouse=WarehouseConfig(rows=1, columns=1, start_tag_id=7),
        slots=(SlotConfig("A01", 1, 1, 7, views=(SlotCameraView("cam-1", 0.1, 0.2, 0.5, 0.5),)),),
    )
    snapshot = CameraSnapshot(
        encoded.tobytes(),
        ({"id": 7, "hamming": 0, "margin": 42.0, "center_x_px": 20, "center_y_px": 20},),
        frame_at if frame_at is not None else time.time(),
        1.0,
        "online",
        None,
        last_processed_frame_at=frame_at if frame_at is not None else time.time(),
        jpeg_sequence=9,
    )
    return LiveQualificationCommissioning(
        lambda: config,
        lambda _: snapshot,
        lambda _: {"occupancy_state": "EMPTY"},
        tmp_path,
        enabled=enabled,
    )


def test_operator_capture_records_full_context_and_roi_quality(tmp_path: Path) -> None:
    service = _service(tmp_path)
    result = service.capture(
        {"camera_id": "cam-1", "slot_id": "A01", "ground_truth": "OCCUPIED", "scenario": "glare"}
    )
    sample = list(read_manifest(tmp_path))[0]
    assert result["image_path"] == sample.image_path and sample.ground_truth.value == "OCCUPIED"
    assert sample.prediction.value == "EMPTY" and sample.image_quality_status
    assert sample.capture_metadata["roi"]["pixel_bounds"] == [6, 8, 36, 28]
    assert "secret" not in str(sample.to_dict()) and (tmp_path / sample.image_path).is_file()


def test_successful_capture_notifies_passive_callback_after_persistence(tmp_path: Path) -> None:
    captured = []
    service = _service(tmp_path)
    service._capture_callback = captured.append  # noqa: SLF001 - integration seam
    service.capture({"camera_id": "cam-1", "slot_id": "A01", "ground_truth": "EMPTY"})
    assert len(captured) == 1
    assert (tmp_path / captured[0].image_path).is_file()


@pytest.mark.parametrize(
    "payload",
    [
        {"camera_id": "cam-1", "slot_id": "A01", "ground_truth": "BAD"},
        {"camera_id": "cam-1", "slot_id": "missing", "ground_truth": "EMPTY"},
        {"camera_id": "other", "slot_id": "A01", "ground_truth": "EMPTY"},
    ],
)
def test_capture_rejects_invalid_labels_and_assignments(
    tmp_path: Path, payload: dict[str, str]
) -> None:
    with pytest.raises(QualificationCaptureError):
        _service(tmp_path).capture(payload)


def test_capture_disabled_stale_and_no_frame_do_not_write(tmp_path: Path) -> None:
    payload = {"camera_id": "cam-1", "slot_id": "A01", "ground_truth": "UNKNOWN"}
    with pytest.raises(QualificationCaptureError, match="disabled"):
        _service(tmp_path, enabled=False).capture(payload)
    with pytest.raises(QualificationCaptureError, match="stale"):
        _service(tmp_path, frame_at=time.time() - 3).capture(payload)
    service = _service(tmp_path)
    service._snapshot_provider = lambda _: None  # type: ignore[method-assign]
    with pytest.raises(QualificationCaptureError, match="No current"):
        service.capture(payload)
    assert not (tmp_path / "manifest.jsonl").exists()


def test_qualification_http_denies_guest_and_allows_operator_status(tmp_path: Path) -> None:
    app = WebUiApplication(tmp_path / "config" / "monitoring.toml", "operator-token")
    server = WebUiThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        connection.request("GET", "/api/qualification/status")
        assert connection.getresponse().status == 401
        connection.close()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        connection.request(
            "POST",
            "/api/auth/login",
            '{"token":"operator-token"}',
            {"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        cookie = response.getheader("Set-Cookie").split(";", 1)[0]
        response.read()
        connection.close()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        connection.request("GET", "/api/qualification/status", headers={"Cookie": cookie})
        response = connection.getresponse()
        assert response.status == 200 and b'"enabled": false' in response.read()
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        app.close()


def test_webui_qualification_capture_is_not_embedded_in_production_warehouse_view() -> None:
    page = Path("src/tunglam_apriltag/web_assets/app.html").read_text(encoding="utf-8")
    app_script = Path("src/tunglam_apriltag/web_assets/app.js").read_text(encoding="utf-8")
    commissioning_script = Path(
        "src/tunglam_apriltag/web_assets/qualification.js"
    ).read_text(encoding="utf-8")
    assert "qualificationPanel" not in page
    assert "QualificationPanel" not in app_script
    assert "qualification.refresh" not in app_script
    assert "/api/qualification/capture" in commissioning_script
