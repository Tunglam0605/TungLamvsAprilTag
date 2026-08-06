"""Outbound warehouse output integrations (HTTP API and MQTT).

The monitoring core remains the source of truth.  This module only publishes
read-only snapshots and never accepts commands from the destination system.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import logging
import secrets
import socket
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

LOGGER = logging.getLogger(__name__)
OUTPUT_MODES = ("api", "mqtt")
OUTPUT_DATA_FORMATS = ("json", "bitstring")
OUTPUT_API_METHODS = ("POST", "PUT")


@dataclasses.dataclass(frozen=True)
class OutputIntegrationConfig:
    """Persistent destination settings for one-way warehouse output."""

    enabled: bool = False
    mode: str = "api"
    interval_s: float = 1.0
    api_url: str = ""
    api_method: str = "POST"
    api_data_format: str = "json"
    api_token: str = ""
    api_timeout_s: float = 5.0
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_topic: str = ""
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_tls: bool = False
    mqtt_qos: int = 0
    mqtt_retain: bool = False
    mqtt_client_id: str = ""


def output_config_from_mapping(raw: Any) -> OutputIntegrationConfig:
    """Validate a WebUI/TOML integration mapping."""

    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ValueError("[integration] must be a table")
    api = raw.get("api", {})
    mqtt = raw.get("mqtt", {})
    if not isinstance(api, Mapping) or not isinstance(mqtt, Mapping):
        raise ValueError("[integration.api] and [integration.mqtt] must be tables")
    mode = _string(raw.get("mode", "api"), "integration.mode", 16)
    if mode not in OUTPUT_MODES:
        raise ValueError("integration.mode must be 'api' or 'mqtt'")
    api_method = _string(api.get("method", "POST"), "integration.api.method", 8).upper()
    if api_method not in OUTPUT_API_METHODS:
        raise ValueError("integration.api.method must be 'POST' or 'PUT'")
    api_data_format = _string(
        api.get("data_format", "json"), "integration.api.data_format", 16
    )
    if api_data_format not in OUTPUT_DATA_FORMATS:
        raise ValueError("integration.api.data_format must be 'json' or 'bitstring'")
    enabled = _boolean(raw.get("enabled", False), "integration.enabled")
    interval_s = _number(raw.get("interval_s", 1.0), "integration.interval_s", 0.2, 3600.0)
    api_url = _string(api.get("url", ""), "integration.api.url", 2048, allow_empty=True)
    mqtt_host = _string(mqtt.get("host", ""), "integration.mqtt.host", 255, allow_empty=True)
    mqtt_topic = _string(mqtt.get("topic", ""), "integration.mqtt.topic", 512, allow_empty=True)
    if enabled and mode == "api":
        parts = urlsplit(api_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("integration.api.url must start with http:// or https://")
    if enabled and mode == "mqtt" and (not mqtt_host or not mqtt_topic):
        raise ValueError("integration.mqtt.host and integration.mqtt.topic are required")
    mqtt_qos = _integer(mqtt.get("qos", 0), "integration.mqtt.qos", 0, 1)
    return OutputIntegrationConfig(
        enabled=enabled,
        mode=mode,
        interval_s=interval_s,
        api_url=api_url,
        api_method=api_method,
        api_data_format=api_data_format,
        api_token=_string(api.get("token", ""), "integration.api.token", 512, allow_empty=True),
        api_timeout_s=_number(api.get("timeout_s", 5.0), "integration.api.timeout_s", 0.2, 60.0),
        mqtt_host=mqtt_host,
        mqtt_port=_integer(mqtt.get("port", 1883), "integration.mqtt.port", 1, 65535),
        mqtt_topic=mqtt_topic,
        mqtt_username=_string(
            mqtt.get("username", ""), "integration.mqtt.username", 256, allow_empty=True
        ),
        mqtt_password=_string(
            mqtt.get("password", ""), "integration.mqtt.password", 512, allow_empty=True
        ),
        mqtt_tls=_boolean(mqtt.get("tls", False), "integration.mqtt.tls"),
        mqtt_qos=mqtt_qos,
        mqtt_retain=_boolean(mqtt.get("retain", False), "integration.mqtt.retain"),
        mqtt_client_id=_string(
            mqtt.get("client_id", ""), "integration.mqtt.client_id", 128, allow_empty=True
        ),
    )


def output_config_to_mapping(
    config: OutputIntegrationConfig, *, include_secrets: bool = False
) -> dict[str, Any]:
    """Return a JSON-safe mapping; secrets are write-only by default."""

    return {
        "enabled": config.enabled,
        "mode": config.mode,
        "interval_s": config.interval_s,
        "api": {
            "url": config.api_url,
            "method": config.api_method,
            "data_format": config.api_data_format,
            "token": config.api_token if include_secrets else "",
            "token_set": bool(config.api_token),
            "timeout_s": config.api_timeout_s,
        },
        "mqtt": {
            "host": config.mqtt_host,
            "port": config.mqtt_port,
            "topic": config.mqtt_topic,
            "username": config.mqtt_username,
            "password": config.mqtt_password if include_secrets else "",
            "password_set": bool(config.mqtt_password),
            "tls": config.mqtt_tls,
            "qos": config.mqtt_qos,
            "retain": config.mqtt_retain,
            "client_id": config.mqtt_client_id,
        },
    }


def output_config_toml_lines(config: OutputIntegrationConfig) -> list[str]:
    """Serialize the integration block for the project TOML writer."""

    return [
        "",
        "[integration]",
        f"enabled = {'true' if config.enabled else 'false'}",
        f"mode = {_toml_string(config.mode)}",
        f"interval_s = {config.interval_s}",
        "",
        "[integration.api]",
        f"url = {_toml_string(config.api_url)}",
        f"method = {_toml_string(config.api_method)}",
        f"data_format = {_toml_string(config.api_data_format)}",
        f"token = {_toml_string(config.api_token)}",
        f"timeout_s = {config.api_timeout_s}",
        "",
        "[integration.mqtt]",
        f"host = {_toml_string(config.mqtt_host)}",
        f"port = {config.mqtt_port}",
        f"topic = {_toml_string(config.mqtt_topic)}",
        f"username = {_toml_string(config.mqtt_username)}",
        f"password = {_toml_string(config.mqtt_password)}",
        f"tls = {'true' if config.mqtt_tls else 'false'}",
        f"qos = {config.mqtt_qos}",
        f"retain = {'true' if config.mqtt_retain else 'false'}",
        f"client_id = {_toml_string(config.mqtt_client_id)}",
    ]


class OutputPublisher:
    """Publish the newest output snapshot without blocking camera workers."""

    def __init__(
        self,
        config: OutputIntegrationConfig,
        payload_provider: Callable[[str], tuple[bytes, str]],
    ) -> None:
        self._config = config
        self._payload_provider = payload_provider
        self._condition = threading.Condition()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._mqtt: _MqttConnection | None = None
        self._status_lock = threading.Lock()
        self._last_publish_at: float | None = None
        self._last_error: str | None = None
        self._published_count = 0

    def start(self) -> None:
        with self._condition:
            if self._thread is not None:
                return
            self._stop = False
            self._thread = threading.Thread(target=self._run, name="apriltag-output", daemon=True)
            self._thread.start()

    def close(self) -> None:
        with self._condition:
            self._stop = True
            self._condition.notify_all()
            thread = self._thread
            self._thread = None
        if thread is not None:
            thread.join(timeout=3.0)
        self._close_mqtt()

    def update_config(self, config: OutputIntegrationConfig) -> None:
        with self._condition:
            mqtt_connection_changed = any(
                getattr(config, field) != getattr(self._config, field)
                for field in (
                    "mode",
                    "mqtt_host",
                    "mqtt_port",
                    "mqtt_username",
                    "mqtt_password",
                    "mqtt_tls",
                    "mqtt_client_id",
                )
            )
            self._config = config
            if mqtt_connection_changed:
                self._close_mqtt()
            self._condition.notify_all()

    def status(self) -> dict[str, Any]:
        with self._condition:
            config = self._config
            thread = self._thread
        with self._status_lock:
            return {
                "enabled": config.enabled,
                "mode": config.mode,
                "published_count": self._published_count,
                "last_publish_at": self._last_publish_at,
                "last_error": self._last_error,
                "running": thread is not None and thread.is_alive(),
            }

    def _run(self) -> None:
        while True:
            with self._condition:
                if self._stop:
                    return
                config = self._config
                self._condition.wait(timeout=config.interval_s)
                if self._stop:
                    return
                config = self._config
            if not config.enabled:
                continue
            try:
                payload, content_type = self._payload_provider(config.api_data_format)
                if config.mode == "api":
                    self._publish_api(config, payload, content_type)
                else:
                    self._publish_mqtt(config, payload)
                with self._status_lock:
                    self._published_count += 1
                    self._last_publish_at = time.time()
                    self._last_error = None
            except Exception as exc:  # noqa: BLE001 - publisher must not kill monitoring
                with self._status_lock:
                    self._last_error = str(exc)[:500]
                LOGGER.warning("Output integration publish failed: %s", exc)
                if config.mode == "mqtt":
                    self._close_mqtt()

    def _publish_api(
        self, config: OutputIntegrationConfig, payload: bytes, content_type: str
    ) -> None:
        parts = urlsplit(config.api_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("API URL must start with http:// or https://")
        request_path = parts.path or "/"
        if parts.query:
            request_path += "?" + parts.query
        connection_type = (
            http.client.HTTPSConnection
            if parts.scheme == "https"
            else http.client.HTTPConnection
        )
        connection = connection_type(parts.hostname, parts.port, timeout=config.api_timeout_s)
        try:
            connection.request(
                config.api_method,
                request_path,
                body=payload,
                headers={
                    "Content-Type": content_type,
                    "Accept": "application/json",
                    "User-Agent": "TungLamAprilTag-Output/1",
                    **({"Authorization": f"Bearer {config.api_token}"} if config.api_token else {}),
                },
            )
            response = connection.getresponse()
            response.read(1024)
            if not 200 <= response.status < 300:
                raise RuntimeError(f"API returned HTTP {response.status}")
        finally:
            connection.close()

    def _publish_mqtt(self, config: OutputIntegrationConfig, payload: bytes) -> None:
        if not config.mqtt_host or not config.mqtt_topic:
            raise ValueError("MQTT host and topic are required")
        if self._mqtt is None:
            self._mqtt = _MqttConnection(config)
        self._mqtt.publish(config.mqtt_topic, payload, config.mqtt_qos, config.mqtt_retain)

    def _close_mqtt(self) -> None:
        mqtt, self._mqtt = self._mqtt, None
        if mqtt is not None:
            mqtt.close()


class _MqttConnection:
    """Small MQTT 3.1.1 publisher to keep the base install dependency-free."""

    def __init__(self, config: OutputIntegrationConfig) -> None:
        self._config = config
        self._socket = self._connect(config)
        self._packet_id = 0

    def publish(self, topic: str, payload: bytes, qos: int, retain: bool) -> None:
        topic_bytes = _mqtt_string(topic)
        packet_id = b""
        flags = 0x01 if retain else 0
        if qos == 1:
            self._packet_id = (self._packet_id % 65535) + 1
            packet_id = self._packet_id.to_bytes(2, "big")
            flags |= 0x02
        body = topic_bytes + packet_id + payload
        self._send(bytes([0x30 | flags]) + _mqtt_remaining_length(len(body)) + body)
        if qos == 1:
            response = self._read_packet()
            if response[0] != 0x40:
                raise RuntimeError("MQTT broker did not acknowledge the message")

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._send(b"\xe0\x00")
            except OSError:
                pass
            try:
                self._socket.close()
            finally:
                self._socket = None

    def _connect(self, config: OutputIntegrationConfig) -> socket.socket:
        raw = socket.create_connection((config.mqtt_host, config.mqtt_port), timeout=5.0)
        if config.mqtt_tls:
            context = ssl.create_default_context()
            sock: socket.socket = context.wrap_socket(raw, server_hostname=config.mqtt_host)
        else:
            sock = raw
        client_id = config.mqtt_client_id or f"tunglam-{secrets.token_hex(5)}"
        connect_flags = 0x02
        credentials = _mqtt_string(client_id)
        if config.mqtt_username:
            connect_flags |= 0x80
            credentials += _mqtt_string(config.mqtt_username)
        if config.mqtt_password:
            connect_flags |= 0x40
            credentials += _mqtt_string(config.mqtt_password)
        variable = _mqtt_string("MQTT") + b"\x04" + bytes([connect_flags]) + b"\x00\x1e"
        packet = (
            b"\x10"
            + _mqtt_remaining_length(len(variable) + len(credentials))
            + variable
            + credentials
        )
        sock.sendall(packet)
        header, body = _read_mqtt_packet(sock)
        if header != 0x20 or len(body) < 2 or body[1] != 0:
            sock.close()
            code = body[1] if len(body) > 1 else -1
            raise RuntimeError(f"MQTT connection rejected (code {code})")
        return sock

    def _send(self, data: bytes) -> None:
        if self._socket is None:
            raise RuntimeError("MQTT connection is closed")
        self._socket.sendall(data)

    def _read_packet(self) -> tuple[int, bytes]:
        if self._socket is None:
            raise RuntimeError("MQTT connection is closed")
        return _read_mqtt_packet(self._socket)


def _read_mqtt_packet(sock: socket.socket) -> tuple[int, bytes]:
    first = _read_exact(sock, 1)[0]
    multiplier = 1
    remaining = 0
    while True:
        encoded = _read_exact(sock, 1)[0]
        remaining += (encoded & 127) * multiplier
        if encoded & 128 == 0:
            break
        multiplier *= 128
        if multiplier > 128 * 128 * 128:
            raise RuntimeError("Invalid MQTT remaining length")
    return first & 0xF0, _read_exact(sock, remaining)


def _read_exact(sock: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(size - len(chunks))
        if not chunk:
            raise ConnectionError("MQTT broker closed the connection")
        chunks.extend(chunk)
    return bytes(chunks)


def _mqtt_string(value: str) -> bytes:
    encoded = value.encode("utf-8")
    if len(encoded) > 65535:
        raise ValueError("MQTT string is too long")
    return len(encoded).to_bytes(2, "big") + encoded


def _mqtt_remaining_length(value: int) -> bytes:
    encoded = bytearray()
    while True:
        digit = value % 128
        value //= 128
        if value:
            digit |= 128
        encoded.append(digit)
        if not value:
            return bytes(encoded)


def _string(value: Any, name: str, max_length: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise ValueError(f"{name} must not be empty")
    if len(cleaned) > max_length or "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise ValueError(f"{name} contains unsupported characters or is too long")
    return cleaned


def _integer(value: Any, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
    return value


def _number(value: Any, name: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not minimum <= number <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return number


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false")
    return value


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)
