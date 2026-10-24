"""Regression tests for bounded MQTT transport recovery.

These use scripted transport instances; they never contact a real broker.
"""

from __future__ import annotations

import pytest

import tunglam_apriltag.output as output


@pytest.mark.parametrize("failure", [
    ConnectionError("MQTT broker closed the connection"),
    BrokenPipeError("broken pipe"),
    TimeoutError("timed out waiting for PUBACK"),
])
def test_transient_publish_failure_reconnects_once(monkeypatch, failure) -> None:
    events: list[str] = []
    clients = []

    class ScriptedConnection:
        def __init__(self, _config) -> None:
            clients.append(self)
            events.append("connect")

        def publish(self, _topic, _payload, _qos, _retain) -> None:
            events.append("publish")
            if len(clients) == 1:
                raise failure

        def close(self) -> None:
            events.append("close")

    monkeypatch.setattr(output, "_MqttConnection", ScriptedConnection)
    config = output.OutputIntegrationConfig(enabled=True, mqtt_host="unused")
    publisher = output.OutputPublisher(config, lambda: (b"{}", b"1", b"{}"), str)
    publisher._publish_mqtt(config, "test/topic", b"state")

    assert events == ["connect", "publish", "close", "connect", "publish"]
    assert publisher.status()["mqtt_retry_count"] == 1
    assert publisher.status()["last_mqtt_retry_at"] is not None
    publisher._close_mqtt()
    assert events[-1] == "close"


def test_repeated_broker_disconnect_is_bounded_to_two_attempts(monkeypatch) -> None:
    events: list[str] = []

    class AlwaysDisconnects:
        def __init__(self, _config) -> None:
            events.append("connect")

        def publish(self, _topic, _payload, _qos, _retain) -> None:
            events.append("publish")
            raise ConnectionError("broker closed socket")

        def close(self) -> None:
            events.append("close")

    monkeypatch.setattr(output, "_MqttConnection", AlwaysDisconnects)
    config = output.OutputIntegrationConfig(enabled=True, mqtt_host="unused")
    publisher = output.OutputPublisher(config, lambda: (b"{}", b"1", b"{}"), str)

    with pytest.raises(ConnectionError, match="broker closed socket"):
        publisher._publish_mqtt(config, "test/topic", b"state")

    assert events == ["connect", "publish", "close", "connect", "publish", "close"]
    assert publisher._mqtt is None
    assert publisher.status()["mqtt_retry_count"] == 1


def test_protocol_error_does_not_trigger_transport_retry(monkeypatch) -> None:
    events: list[str] = []

    class BadPuback:
        def __init__(self, _config) -> None:
            events.append("connect")

        def publish(self, _topic, _payload, _qos, _retain) -> None:
            events.append("publish")
            raise RuntimeError("MQTT broker did not acknowledge the message")

        def close(self) -> None:
            events.append("close")

    monkeypatch.setattr(output, "_MqttConnection", BadPuback)
    config = output.OutputIntegrationConfig(enabled=True, mqtt_host="unused")
    publisher = output.OutputPublisher(config, lambda: (b"{}", b"1", b"{}"), str)

    with pytest.raises(RuntimeError, match="acknowledge"):
        publisher._publish_mqtt(config, "test/topic", b"state")

    assert events == ["connect", "publish"]
    assert publisher.status()["mqtt_retry_count"] == 0
    publisher._close_mqtt()
