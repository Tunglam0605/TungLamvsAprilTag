"""Engine controls must release resources without taking down their WebUI."""

import threading
from concurrent.futures import ThreadPoolExecutor

from tunglam_apriltag.runtime.engine import EngineController


class CaptureEngine:
    def __init__(self) -> None:
        self.start_count = 0
        self.stop_count = 0
        self.allocated = False
        self.fail_start = False
        self.fail_stop = False

    def start(self) -> None:
        self.start_count += 1
        self.allocated = True
        if self.fail_start:
            raise RuntimeError("failed to open an RTSP transport")

    def stop(self) -> None:
        self.stop_count += 1
        if self.fail_stop:
            raise RuntimeError("failed to stop an RTSP transport")
        self.allocated = False


def test_idempotent_switch_releases_resources_and_allows_restart() -> None:
    resource = CaptureEngine()
    controller = EngineController(resource.start, resource.stop)

    assert controller.status()["state"] == "STOPPED"
    controller.start()
    controller.start()
    assert controller.status()["state"] == "RUNNING"
    assert resource.allocated is True
    assert resource.start_count == 1

    controller.stop()
    controller.stop()
    assert controller.status()["state"] == "STOPPED"
    assert controller.status()["desired_enabled"] is False
    assert resource.allocated is False
    assert resource.stop_count == 1

    controller.start()
    assert controller.status()["state"] == "RUNNING"
    assert resource.start_count == 2


def test_start_exception_cleans_up_partial_allocation_and_redacts_error() -> None:
    resource = CaptureEngine()
    resource.fail_start = True
    controller = EngineController(resource.start, resource.stop)

    result = controller.start()

    assert result["state"] == "FAILED"
    assert result["error_code"] == "start_failed"
    assert "RTSP" not in str(result)
    assert resource.allocated is False
    assert resource.stop_count == 1


def test_failed_stop_is_visible_and_can_be_retried() -> None:
    resource = CaptureEngine()
    controller = EngineController(resource.start, resource.stop)
    controller.start()
    resource.fail_stop = True

    assert controller.stop()["state"] == "FAILED"
    assert controller.status()["error_code"] == "stop_failed"
    assert resource.allocated is True

    resource.fail_stop = False
    assert controller.stop()["state"] == "STOPPED"
    assert resource.allocated is False


def test_stop_waits_until_inflight_start_finishes_and_status_stays_responsive() -> None:
    start_entered = threading.Event()
    allow_start_to_finish = threading.Event()
    stop_entered = threading.Event()
    allocated = {"active": False}

    def start() -> None:
        start_entered.set()
        assert allow_start_to_finish.wait(timeout=3)
        allocated["active"] = True

    def stop() -> None:
        stop_entered.set()
        allocated["active"] = False

    controller = EngineController(start, stop)
    with ThreadPoolExecutor(max_workers=2) as executor:
        start_future = executor.submit(controller.start)
        assert start_entered.wait(timeout=3)
        assert controller.status()["state"] == "STARTING"
        stop_future = executor.submit(controller.stop)
        assert not stop_entered.wait(timeout=0.05)
        allow_start_to_finish.set()
        start_future.result(timeout=3)
        stop_future.result(timeout=3)

    assert controller.status()["state"] == "STOPPED"
    assert allocated["active"] is False
