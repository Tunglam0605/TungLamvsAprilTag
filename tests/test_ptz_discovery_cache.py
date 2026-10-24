"""Reliability contracts for concurrent and transient ONVIF capability discovery."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.camera.onvif_ptz import (
    OnvifPtzController,
    OnvifUnavailableError,
    PtzCapabilities,
    _PtzSession,
)


def _camera() -> CameraConfig:
    return CameraConfig(
        camera_id="live-intermittent",
        label="Intermittent PTZ",
        zone="test",
        source="rtsp://user:password@192.0.2.9/stream",
        role="live_monitor",
        ptz_enabled=True,
    )


def _session() -> _PtzSession:
    return _PtzSession(
        host="192.0.2.9",
        username="user",
        password="password",
        media_xaddr="http://192.0.2.9/onvif/media",
        ptz_xaddr="http://192.0.2.9/onvif/ptz",
        profile_token="profile",
        configuration_token="config",
        node_token=None,
        capabilities=PtzCapabilities(True, pan_tilt=True),
    )


def test_transient_discovery_error_is_cached_briefly_but_can_recover(monkeypatch):
    controller = OnvifPtzController(cache_ttl_s=60, negative_cache_ttl_s=1)
    clock = [1000.0]
    monkeypatch.setattr("tunglam_apriltag.camera.onvif_ptz.time.monotonic", lambda: clock[0])
    calls = []

    def discover(camera):
        calls.append(camera.camera_id)
        if len(calls) == 1:
            raise OnvifUnavailableError("temporary timeout")
        return _session()

    monkeypatch.setattr(controller, "_discover", discover)
    camera = _camera()
    assert controller.capabilities(camera).reason == "onvif_unavailable"
    clock[0] += 0.5
    assert not controller.capabilities(camera).available
    assert len(calls) == 1

    clock[0] += 0.7
    assert controller.capabilities(camera).pan_tilt
    assert len(calls) == 2

    clock[0] += 5.0
    assert controller.capabilities(camera).available
    assert len(calls) == 2


def test_concurrent_discovery_of_same_camera_is_coalesced(monkeypatch):
    controller = OnvifPtzController()
    calls = []
    entered = threading.Event()
    release = threading.Event()

    def discover(camera):
        calls.append(camera.camera_id)
        entered.set()
        assert release.wait(timeout=3)
        return _session()

    monkeypatch.setattr(controller, "_discover", discover)
    camera = _camera()
    with ThreadPoolExecutor(max_workers=8) as pool:
        first = pool.submit(controller.capabilities, camera)
        assert entered.wait(timeout=2)
        pending = [pool.submit(controller.capabilities, camera) for _ in range(7)]
        time.sleep(0.15)
        release.set()
        responses = [task.result(timeout=3) for task in [first, *pending]]
    assert all(item.pan_tilt for item in responses)
    assert calls == [camera.camera_id]


def test_authentication_failure_is_not_retried_on_short_network_ttl(monkeypatch):
    from tunglam_apriltag.camera.onvif_ptz import OnvifAuthenticationError

    controller = OnvifPtzController(cache_ttl_s=30, negative_cache_ttl_s=2)
    clock = [1000.0]
    monkeypatch.setattr("tunglam_apriltag.camera.onvif_ptz.time.monotonic", lambda: clock[0])
    attempts = []

    def reject(camera):
        attempts.append(camera.camera_id)
        raise OnvifAuthenticationError("Wrong credentials")

    monkeypatch.setattr(controller, "_discover", reject)
    camera = _camera()
    assert controller.capabilities(camera).reason == "onvif_authentication_failed"
    clock[0] += 5.0
    assert controller.capabilities(camera).reason == "onvif_authentication_failed"
    assert len(attempts) == 1
    clock[0] += 26.0
    assert controller.capabilities(camera).reason == "onvif_authentication_failed"
    assert len(attempts) == 2
