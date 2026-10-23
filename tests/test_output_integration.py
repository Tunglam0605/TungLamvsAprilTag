"""Tests for the MQTT-only FMS output contract and destination settings."""

from __future__ import annotations

import json
import pathlib
import socket
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tunglam_apriltag.camera.manager import (
    load_monitoring_config,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
    save_monitoring_config,
)
from tunglam_apriltag.output import (
    OutputIntegrationConfig,
    OutputPublisher,
    mqtt_topic_for,
)
from tunglam_apriltag.webui import WebUiApplication, make_handler


def test_mqtt_config_round_trips_and_redacts_password(tmp_path: pathlib.Path) -> None:
    config = monitoring_config_from_mapping(
        {
            "integration": {
                "enabled": True,
                "interval_s": 2.5,
                "heartbeat_s": 15,
                "company_id": "aubot",
                "site_id": "ha-noi",
                "warehouse_id": "kho-vp",
                "mqtt": {
                    "host": "broker.example.invalid",
                    "username": "fms",
                    "password": "mqtt-secret",
                    "tls": True,
                    "qos": 1,
                    "retain": True,
                },
            }
        }
    )
    assert isinstance(config.integration, OutputIntegrationConfig)
    path = tmp_path / "monitoring.toml"
    save_monitoring_config(path, config)
    restored = load_monitoring_config(path)
    assert restored.integration == config.integration

    safe = monitoring_config_to_mapping(restored)["integration"]
    assert "mode" not in safe
    assert "api" not in safe
    assert safe["company_id"] == "aubot"
    assert safe["site_id"] == "ha-noi"
    assert safe["warehouse_id"] == "kho-vp"
    assert safe["heartbeat_s"] == 15
    assert "project_id" not in safe
    assert "payload_format" not in safe
    assert safe["mqtt"]["password"] == ""
    assert safe["mqtt"]["password_set"] is True
    saved_text = path.read_text(encoding="utf-8")
    assert "[integration.api]" not in saved_text
    assert "mode =" not in saved_text


def test_legacy_api_or_mqtt_config_is_disabled_until_topic_identity_is_set() -> None:
    for mode in ("api", "mqtt"):
        config = monitoring_config_from_mapping(
            {
                "integration": {
                    "enabled": True,
                    "mode": mode,
                    "api": {"url": "https://old.invalid/state"},
                    "mqtt": {
                        "host": "old-broker.invalid",
                        "topic": "warehouse/occupancy",
                    },
                }
            }
        )
        assert config.integration.enabled is False
        assert config.integration.mqtt_host == "old-broker.invalid"


def test_legacy_project_id_migrates_and_warehouse_id_can_be_generated() -> None:
    config = monitoring_config_from_mapping(
        {
            "warehouse": {"name": "Kho Văn Phòng"},
            "integration": {
                "enabled": False,
                "project_id": "aubot",
                "site_id": "ha-noi",
                "mqtt": {},
            }
        }
    )
    assert config.integration.company_id == "aubot"
    assert config.integration.site_id == "ha-noi"
    assert config.integration.warehouse_id == "kho-van-phong"


def test_topic_uses_stable_company_site_warehouse_ids_and_payload_kind() -> None:
    assert (
        mqtt_topic_for("aubot", "ha-noi", "kho-vp", "json")
        == "warehouse/vision/aubot/ha-noi/kho-vp/status/json"
    )
    assert (
        mqtt_topic_for("aubot", "ha-noi", "kho-vp", "bits")
        == "warehouse/vision/aubot/ha-noi/kho-vp/status/bits"
    )
    assert (
        mqtt_topic_for("aubot", "ha-noi", "kho-vp", "alerts")
        == "warehouse/vision/aubot/ha-noi/kho-vp/alerts/json"
    )
    with pytest.raises(ValueError, match="company_id"):
        mqtt_topic_for("AUBOT", "ha-noi", "kho-vp", "json")
    with pytest.raises(ValueError, match="site_id"):
        mqtt_topic_for("aubot", "ha/noi", "kho-vp", "json")
    with pytest.raises(ValueError, match="payload_kind"):
        mqtt_topic_for("aubot", "ha-noi", "kho-vp", "xml")


def test_warehouse_display_name_change_preserves_id_and_mqtt_topics(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(
            {
                "warehouse": {
                    "name": "Kho VP",
                    "rows": 1,
                    "columns": 1,
                    "start_tag_id": 0,
                },
                "integration": {
                    "enabled": False,
                    "company_id": "aubot",
                    "site_id": "ha-noi",
                    "warehouse_id": "kho-vp",
                },
            }
        ),
    )
    app = WebUiApplication(
        config_path,
        "webui-token",
    )
    expected_topics = {
        "json": "warehouse/vision/aubot/ha-noi/kho-vp/status/json",
        "bits": "warehouse/vision/aubot/ha-noi/kho-vp/status/bits",
        "alerts": "warehouse/vision/aubot/ha-noi/kho-vp/alerts/json",
    }
    try:
        assert app.integration_config()["integration"]["mqtt"]["topics"] == expected_topics
        app.save_cameras(
            {
                "warehouse": {
                    "name": "Kho Văn Phòng đã đổi tên",
                    "family": app.manager.config.warehouse.family,
                    "rows": 1,
                    "columns": 1,
                    "start_tag_id": 0,
                }
            }
        )
        assert app.manager.config.integration.warehouse_id == "kho-vp"
        assert app.integration_config()["integration"]["mqtt"]["topics"] == expected_topics
    finally:
        app.close()

    restored = load_monitoring_config(config_path)
    assert restored.warehouse.name == "Kho Văn Phòng đã đổi tên"
    assert restored.integration.warehouse_id == "kho-vp"


def test_fms_payload_uses_row_major_bits_and_mqtt_identity(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(
            {
                "warehouse": {
                    "name": "Kho Văn Phòng",
                    "rows": 2,
                    "columns": 2,
                    "start_tag_id": 1,
                },
                "integration": {
                    "enabled": False,
                    "company_id": "aubot",
                    "site_id": "ha-noi",
                    "warehouse_id": "kho-vp",
                },
            }
        ),
    )
    app = WebUiApplication(
        config_path,
        "webui-token",
    )
    try:
        output = app.fms_output_status()
        assert output["schema"] == "WAREHOUSE_STATUS_V1"
        assert output["source_type"] == "vision"
        assert output["company_id"] == "aubot"
        assert output["site_id"] == "ha-noi"
        assert output["warehouse_id"] == "kho-vp"
        assert output["warehouse_name"] == "Kho Văn Phòng"
        assert output["slot_count"] == 4
        assert output["states"] == ["UNKNOWN"] * 4
        assert output["state_bits"] == "10101010"
        json_payload = json.loads(app._output_payload("json")[0])  # noqa: SLF001
        assert json_payload["schema"] == "WAREHOUSE_STATUS_V1"
        assert json_payload["source_type"] == "vision"
        assert json_payload["states"] == ["UNKNOWN"] * 4
        assert json_payload["state_bits"] == output["state_bits"]
        assert "contract_version" not in json_payload
        assert "topic" not in json_payload
        assert "state_encoding" not in json_payload
        assert app._output_payload("bitstring") == (  # noqa: SLF001
            b"10101010",
            "text/plain; charset=utf-8",
        )
    finally:
        app.close()


def test_alert_payload_names_camera_slot_and_exposes_misaligned_diagnostic_state(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(
            {
                "warehouse": {
                    "name": "Kho VP",
                    "rows": 1,
                    "columns": 1,
                    "start_tag_id": 5,
                },
                "integration": {
                    "enabled": False,
                    "company_id": "aubot",
                    "site_id": "ha-noi",
                    "warehouse_id": "kho-vp",
                },
            }
        ),
    )
    app = WebUiApplication(config_path, "webui-token")
    cameras = [
        {
            "id": "camera-vp",
            "label": "Camera VP",
            "enabled": True,
            "state": "online",
            "geometry_alerts": [
                {
                    "slot_id": "R01C01",
                    "tag_id": 5,
                    "status": "CHANGED",
                    "reason": "center_shift",
                    "center_shift_percent": 31.0,
                    "rotation_delta_deg": 2.0,
                    "scale_percent": 101.0,
                    "roi_coverage_percent": 100.0,
                }
            ],
        }
    ]
    try:
        monkeypatch.setattr(app.manager, "status", lambda: cameras)
        status = app.fms_output_status(cameras)
        alert_status = app.fms_alert_status(cameras, sequence=status["sequence"])
        web_status = app.status()
        slot_detail = app.slot("R01C01")

        assert status["states"] == ["UNKNOWN"]
        assert status["diagnostic_states"] == ["MISALIGNED"]
        assert status["misaligned_count"] == 1
        assert alert_status["schema"] == "WAREHOUSE_ALERTS_V1"
        assert alert_status["overall_status"] == "ALERT"
        assert alert_status["misaligned_slot_count"] == 1
        alert = alert_status["alerts"][0]
        assert alert["type"] == "SLOT_MISALIGNED"
        assert alert["diagnostic_state"] == "MISALIGNED"
        assert alert["camera_id"] == "camera-vp"
        assert alert["slot_id"] == "R01C01"
        assert alert["slot_position"] == 1
        assert alert["tag_id"] == 5
        assert web_status["warehouse"]["matrix"] == [["MISALIGNED"]]
        assert web_status["warehouse"]["summary"]["misaligned"] == 1
        assert slot_detail is not None
        assert slot_detail["state"] == "MISALIGNED"
        assert slot_detail["occupancy_state"] == "UNKNOWN"
    finally:
        app.close()


def test_fms_payload_encodes_all_slot_states_in_row_major_order(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(
            {
                "warehouse": {
                    "name": "Kho A",
                    "rows": 1,
                    "columns": 4,
                    "start_tag_id": 1,
                },
                "integration": {
                    "enabled": False,
                    "company_id": "aubot",
                    "site_id": "ha-noi",
                    "warehouse_id": "kho-a",
                },
            }
        ),
    )
    app = WebUiApplication(
        config_path,
        "webui-token",
    )
    expected_states = ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"]
    states_by_slot = {
        f"R01C{column:02d}": state
        for column, state in enumerate(expected_states, start=1)
    }
    with app._warehouse_runtime_lock:  # noqa: SLF001 - contract fixture
        runtime = app._warehouse_runtime  # noqa: SLF001 - contract fixture
    monkeypatch.setattr(
        runtime.engine,
        "state",
        lambda slot_id: SimpleNamespace(
            state=SimpleNamespace(value=states_by_slot[slot_id])
        ),
    )
    try:
        output = app.fms_output_status()
        assert output["states"] == expected_states
        assert output["state_bits"] == "00011011"
        assert output["empty_count"] == 1
        assert output["occupied_count"] == 1
        assert output["unknown_count"] == 1
        assert output["fault_count"] == 1
        assert app._output_payload("bitstring") == (  # noqa: SLF001
            b"00011011",
            "text/plain; charset=utf-8",
        )
    finally:
        app.close()


def test_internal_integration_route_saves_only_mqtt_settings(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(
            {"warehouse": {"name": "Kho VP", "rows": 1, "columns": 1}}
        ),
    )
    app = WebUiApplication(
        config_path,
        "webui-token",
        camera_admin_token="camera-admin-token",
    )
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        with pytest.raises(HTTPError) as error:
            urlopen(f"{base_url}/api/integration", timeout=3)
        assert error.value.code == 401

        login = Request(
            f"{base_url}/api/auth/login",
            data=json.dumps({"token": "webui-token"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(login, timeout=3) as response:
            web_cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        camera_login = Request(
            f"{base_url}/api/auth/camera/login",
            data=json.dumps({"token": "camera-admin-token"}).encode(),
            headers={"Content-Type": "application/json", "Cookie": web_cookie},
        )
        with urlopen(camera_login, timeout=3) as response:
            camera_cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        cookies = f"{web_cookie}; {camera_cookie}"

        save = Request(
            f"{base_url}/api/integration",
            data=json.dumps(
                {
                    "integration": {
                        "enabled": False,
                        "interval_s": 1,
                        "company_id": "aubot",
                        "site_id": "ha-noi",
                        "warehouse_id": "kho-vp",
                        "mqtt": {
                            "host": "broker.example.invalid",
                            "password": "mqtt-secret",
                            "qos": 1,
                            "retain": True,
                        },
                    }
                }
            ).encode(),
            headers={"Content-Type": "application/json", "Cookie": cookies},
        )
        with urlopen(save, timeout=3) as response:
            saved = json.loads(response.read())
        integration = saved["integration"]
        assert "api" not in integration
        assert "mode" not in integration
        assert integration["mqtt"]["password"] == ""
        assert integration["mqtt"]["password_set"] is True
        assert integration["mqtt"]["topics"] == {
            "json": "warehouse/vision/aubot/ha-noi/kho-vp/status/json",
            "bits": "warehouse/vision/aubot/ha-noi/kho-vp/status/bits",
            "alerts": "warehouse/vision/aubot/ha-noi/kho-vp/alerts/json",
        }

        stale_output = Request(f"{base_url}/api/v1/fms/occupancy-bits")
        with pytest.raises(HTTPError) as removed:
            urlopen(stale_output, timeout=3)
        assert removed.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        app.close()


def test_output_publisher_sends_matching_json_and_bits_in_one_mqtt_cycle() -> None:
    received: list[tuple[int, str, bytes]] = []
    errors: list[BaseException] = []
    received_event = threading.Event()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3.0)

    def broker() -> None:
        try:
            client, _address = listener.accept()
            with client:
                client.settimeout(3.0)
                connect_header, _connect_body = _read_packet(client)
                assert connect_header == 0x10
                client.sendall(b"\x20\x02\x00\x00")
                for _ in range(3):
                    publish_header, publish_body = _read_packet(client)
                    topic_size = int.from_bytes(publish_body[:2], "big")
                    topic_end = 2 + topic_size
                    topic = publish_body[2:topic_end].decode("utf-8")
                    packet_id = publish_body[topic_end : topic_end + 2]
                    payload = publish_body[topic_end + 2 :]
                    received.append((publish_header, topic, payload))
                    client.sendall(b"\x40\x02" + packet_id)
                received_event.set()
        except BaseException as exc:  # noqa: BLE001 - surfaced in the test thread
            errors.append(exc)
            received_event.set()

    thread = threading.Thread(target=broker, daemon=True)
    thread.start()
    mqtt_payload = {
        "schema": "WAREHOUSE_STATUS_V1",
        "source_type": "vision",
        "company_id": "aubot",
        "site_id": "ha-noi",
        "warehouse_id": "kho-vp",
        "states": ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"],
        "state_bits": "00011011",
    }
    encoded_payload = json.dumps(mqtt_payload, separators=(",", ":")).encode("utf-8")
    publisher = OutputPublisher(
        OutputIntegrationConfig(
            enabled=True,
            interval_s=0.2,
            company_id="aubot",
            site_id="ha-noi",
            warehouse_id="kho-vp",
            mqtt_host="127.0.0.1",
            mqtt_port=listener.getsockname()[1],
            mqtt_qos=1,
            mqtt_retain=True,
        ),
        lambda: (encoded_payload, b"00011011", b'{"alerts":[]}'),
        lambda kind: mqtt_topic_for("aubot", "ha-noi", "kho-vp", kind),
    )
    try:
        started_at = time.monotonic()
        publisher.start()
        assert time.monotonic() - started_at < 0.1
        assert received_event.wait(3.0)
        assert errors == []
        assert len(received) == 3
        by_topic = {topic: (header, payload) for header, topic, payload in received}
        json_header, json_payload = by_topic[
            "warehouse/vision/aubot/ha-noi/kho-vp/status/json"
        ]
        bits_header, bits_payload = by_topic[
            "warehouse/vision/aubot/ha-noi/kho-vp/status/bits"
        ]
        alerts_header, alerts_payload = by_topic[
            "warehouse/vision/aubot/ha-noi/kho-vp/alerts/json"
        ]
        assert json_header & 0x01 == bits_header & 0x01 == alerts_header & 0x01 == 1
        assert (json_header >> 1) & 0x03 == 1  # QoS 1
        assert (bits_header >> 1) & 0x03 == 1  # QoS 1
        assert (alerts_header >> 1) & 0x03 == 1  # QoS 1
        decoded_json = json.loads(json_payload)
        assert decoded_json == mqtt_payload
        assert bits_payload.decode("ascii") == decoded_json["state_bits"]
        assert json.loads(alerts_payload) == {"alerts": []}
        deadline = time.monotonic() + 1.0
        while publisher.status()["published_cycles"] < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        status = publisher.status()
        assert status["published_cycles"] >= 1
        assert status["published_messages"] >= 3
    finally:
        publisher.close()
        listener.close()
        thread.join(timeout=2)


def test_output_publisher_emits_alerts_only_on_change_and_reports_recovery() -> None:
    """Periodic status must not turn one continuing alert into MQTT spam."""

    state: dict[str, list[dict[str, object]]] = {"alerts": []}
    published: list[tuple[str, bytes]] = []

    def payloads() -> tuple[bytes, bytes, bytes]:
        alerts = state["alerts"]
        alert_payload = {
            "schema": "WAREHOUSE_ALERTS_V1",
            "overall_status": "ALERT" if alerts else "OK",
            "active_alert_count": len(alerts),
            "alerts": alerts,
            "resolved_alert_count": 0,
            "resolved_alerts": [],
            # These change every cycle and must not retrigger an event.
            "sequence": time.monotonic_ns(),
            "generated_at": str(time.time_ns()),
        }
        return b"{}", b"00", json.dumps(alert_payload).encode("utf-8")

    publisher = OutputPublisher(
        OutputIntegrationConfig(enabled=True, interval_s=0.02, mqtt_host="unused"),
        payloads,
        lambda kind: kind,
    )
    publisher._publish_mqtt = (  # type: ignore[method-assign]
        lambda _config, topic, payload: published.append((topic, payload))
    )

    def wait_for_alert_messages(count: int) -> None:
        deadline = time.monotonic() + 2.0
        while sum(topic == "alerts" for topic, _ in published) < count:
            if time.monotonic() >= deadline:
                pytest.fail(f"Timed out waiting for {count} alert messages")
            time.sleep(0.01)

    try:
        publisher.start()
        wait_for_alert_messages(1)  # Initial OK snapshot.
        time.sleep(0.08)
        assert sum(topic == "alerts" for topic, _ in published) == 1

        state["alerts"] = [
            {
                "type": "SLOT_MISALIGNED",
                "severity": "CRITICAL",
                "status": "ACTIVE",
                "camera_id": "camera-vp",
                "slot_id": "R01C01",
                "slot_position": 1,
                "tag_id": 5,
                "reason": "center_shift",
                "center_shift_percent": 21.3,
                "message_code": "CHECK_CAMERA_OR_TAG_POSITION",
            }
        ]
        wait_for_alert_messages(2)
        # Live measurements fluctuate but the same event remains active.
        state["alerts"][0]["center_shift_percent"] = 22.1
        time.sleep(0.08)
        assert sum(topic == "alerts" for topic, _ in published) == 2

        state["alerts"] = []
        wait_for_alert_messages(3)
        recovery = json.loads([body for topic, body in published if topic == "alerts"][-1])
        assert recovery["overall_status"] == "OK"
        assert recovery["alerts"] == []
        assert recovery["resolved_alert_count"] == 1
        assert recovery["resolved_alerts"][0] == {
            "type": "SLOT_MISALIGNED",
            "camera_id": "camera-vp",
            "slot_id": "R01C01",
            "slot_position": 1,
            "tag_id": 5,
            "reason": "center_shift",
            "status": "RESOLVED",
            "previous_severity": "CRITICAL",
            "message_code": "ALERT_RESOLVED",
            "message": "Cảnh báo đã được khắc phục.",
            "resolved_at": recovery["generated_at"],
        }
        time.sleep(0.08)
        assert sum(topic == "alerts" for topic, _ in published) == 3
    finally:
        publisher.close()


def test_output_publisher_sends_status_on_change_and_heartbeat_only() -> None:
    """Fast change polling must not repeatedly publish an unchanged snapshot."""

    state = {"states": ["EMPTY"], "bits": "00"}
    published: list[tuple[str, bytes]] = []

    def payloads() -> tuple[bytes, bytes, bytes]:
        status = {
            "schema": "WAREHOUSE_STATUS_V1",
            "states": state["states"],
            "state_bits": state["bits"],
            "sequence": time.monotonic_ns(),
            "generated_at": str(time.time_ns()),
        }
        alerts = {
            "schema": "WAREHOUSE_ALERTS_V1",
            "overall_status": "OK",
            "alerts": [],
            "sequence": status["sequence"],
            "generated_at": status["generated_at"],
        }
        return (
            json.dumps(status).encode(),
            state["bits"].encode(),
            json.dumps(alerts).encode(),
        )

    publisher = OutputPublisher(
        OutputIntegrationConfig(
            enabled=True,
            interval_s=0.02,
            heartbeat_s=0.15,
            mqtt_host="unused",
        ),
        payloads,
        lambda kind: kind,
    )
    publisher._publish_mqtt = (  # type: ignore[method-assign]
        lambda _config, topic, payload: published.append((topic, payload))
    )

    def count(topic: str) -> int:
        return sum(item_topic == topic for item_topic, _ in published)

    def wait_for(topic: str, expected: int) -> None:
        deadline = time.monotonic() + 2.0
        while count(topic) < expected:
            if time.monotonic() >= deadline:
                pytest.fail(f"Timed out waiting for {expected} {topic} messages")
            time.sleep(0.005)

    try:
        publisher.start()
        wait_for("json", 1)
        time.sleep(0.07)
        assert count("json") == count("bits") == 1

        state["states"] = ["OCCUPIED"]
        state["bits"] = "01"
        wait_for("json", 2)
        assert count("bits") == 2

        # No further change: one heartbeat republishes both representations.
        wait_for("json", 3)
        assert count("bits") == 3
        assert count("alerts") == 1
    finally:
        publisher.close()


def _read_packet(sock: socket.socket) -> tuple[int, bytes]:
    header = _read_exact(sock, 1)[0]
    multiplier = 1
    remaining = 0
    while True:
        encoded = _read_exact(sock, 1)[0]
        remaining += (encoded & 127) * multiplier
        if encoded & 128 == 0:
            break
        multiplier *= 128
    return header, _read_exact(sock, remaining)


def _read_exact(sock: socket.socket, size: int) -> bytes:
    result = bytearray()
    while len(result) < size:
        chunk = sock.recv(size - len(result))
        if not chunk:
            raise ConnectionError("socket closed")
        result.extend(chunk)
    return bytes(result)
