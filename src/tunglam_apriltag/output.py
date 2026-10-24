"""Outbound warehouse state publishing over MQTT.

The monitoring core remains the source of truth.  This module only publishes
read-only snapshots and never accepts commands from the destination system.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import secrets
import socket
import ssl
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping
from typing import Any

LOGGER = logging.getLogger(__name__)
MQTT_TOPIC_PREFIX = "warehouse/vision"
MQTT_PAYLOAD_KINDS = ("json", "bits", "alerts")


@dataclasses.dataclass(frozen=True)
class OutputIntegrationConfig:
    """Persistent settings for one-way MQTT warehouse output."""

    enabled: bool = False
    # How quickly the publisher notices a changed warehouse state.
    interval_s: float = 1.0
    # Maximum silence while the state remains unchanged.
    heartbeat_s: float = 10.0
    company_id: str = ""
    site_id: str = ""
    warehouse_id: str = ""
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_tls: bool = False
    mqtt_qos: int = 1
    mqtt_retain: bool = True
    mqtt_client_id: str = ""


def mqtt_topic_for(
    company_id: str,
    site_id: str,
    warehouse_id: str,
    payload_kind: str,
) -> str:
    """Build one canonical warehouse-vision MQTT output topic."""

    company = _topic_identifier(company_id, "integration.company_id")
    site = _topic_identifier(site_id, "integration.site_id")
    warehouse = _topic_identifier(warehouse_id, "integration.warehouse_id")
    if payload_kind not in MQTT_PAYLOAD_KINDS:
        raise ValueError("payload_kind must be 'json', 'bits' or 'alerts'")
    if not company or not site or not warehouse:
        raise ValueError("company_id, site_id and warehouse_id are required for MQTT topics")
    base = f"{MQTT_TOPIC_PREFIX}/{company}/{site}/{warehouse}"
    if payload_kind == "alerts":
        return f"{base}/alerts/json"
    return f"{base}/status/{payload_kind}"


def warehouse_topic_id(warehouse_name: str) -> str:
    """Derive a migration-only stable ID from the current display name."""

    normalized = unicodedata.normalize(
        "NFKD", warehouse_name.replace("Đ", "D").replace("đ", "d")
    )
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    if not slug:
        raise ValueError("warehouse.name must contain a letter or number for MQTT publishing")
    return slug[:64].rstrip("-")


def _topic_identifier(value: Any, name: str) -> str:
    """Validate one optional, wildcard-safe MQTT topic path component."""
    identifier = _string(value, name, 64, allow_empty=True)
    if identifier and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", identifier):
        raise ValueError(f"{name} must use lowercase letters, numbers, '-' or '_'")
    return identifier


def output_config_from_mapping(raw: Any) -> OutputIntegrationConfig:
    """Validate a WebUI/TOML integration mapping."""

    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ValueError("[integration] must be a table")
    mqtt = raw.get("mqtt", {})
    if not isinstance(mqtt, Mapping):
        raise ValueError("[integration.mqtt] must be a table")

    # Compatibility with the previous API/MQTT schema. API publishing is never
    # started after an upgrade; the next WebUI save rewrites MQTT-only TOML.
    legacy_mode = raw.get("mode")
    if legacy_mode is not None and legacy_mode not in {"api", "mqtt"}:
        raise ValueError("legacy integration.mode must be 'api' or 'mqtt'")
    requested_enabled = _boolean(raw.get("enabled", False), "integration.enabled")
    interval_s = _number(raw.get("interval_s", 1.0), "integration.interval_s", 0.2, 3600.0)
    heartbeat_s = _number(
        raw.get("heartbeat_s", 10.0), "integration.heartbeat_s", 1.0, 3600.0
    )
    company_id = _topic_identifier(
        raw.get("company_id", raw.get("project_id", "")),
        "integration.company_id",
    )
    site_id = _topic_identifier(raw.get("site_id", ""), "integration.site_id")
    warehouse_id = _topic_identifier(
        raw.get("warehouse_id", ""), "integration.warehouse_id"
    )
    legacy_schema = "mode" in raw or "api" in raw or "topic" in mqtt
    enabled = requested_enabled and legacy_mode != "api"
    if enabled and legacy_schema and (not company_id or not site_id):
        LOGGER.warning(
            "Legacy output publishing was disabled until MQTT company_id, site_id and "
            "warehouse_id are configured"
        )
        enabled = False

    mqtt_host = _string(mqtt.get("host", ""), "integration.mqtt.host", 255, allow_empty=True)
    if enabled and not mqtt_host:
        raise ValueError("integration.mqtt.host is required when MQTT publishing is enabled")
    if enabled and (not company_id or not site_id):
        raise ValueError(
            "integration.company_id and integration.site_id are required when MQTT publishing "
            "is enabled"
        )
    mqtt_qos = _integer(mqtt.get("qos", 1), "integration.mqtt.qos", 0, 1)
    return OutputIntegrationConfig(
        enabled=enabled,
        interval_s=interval_s,
        heartbeat_s=heartbeat_s,
        company_id=company_id,
        site_id=site_id,
        warehouse_id=warehouse_id,
        mqtt_host=mqtt_host,
        mqtt_port=_integer(mqtt.get("port", 1883), "integration.mqtt.port", 1, 65535),
        mqtt_username=_string(
            mqtt.get("username", ""), "integration.mqtt.username", 256, allow_empty=True
        ),
        mqtt_password=_string(
            mqtt.get("password", ""), "integration.mqtt.password", 512, allow_empty=True
        ),
        mqtt_tls=_boolean(mqtt.get("tls", False), "integration.mqtt.tls"),
        mqtt_qos=mqtt_qos,
        mqtt_retain=_boolean(mqtt.get("retain", True), "integration.mqtt.retain"),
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
        "interval_s": config.interval_s,
        "heartbeat_s": config.heartbeat_s,
        "company_id": config.company_id,
        "site_id": config.site_id,
        "warehouse_id": config.warehouse_id,
        "mqtt": {
            "host": config.mqtt_host,
            "port": config.mqtt_port,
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
        f"interval_s = {config.interval_s}",
        f"heartbeat_s = {config.heartbeat_s}",
        f"company_id = {_toml_string(config.company_id)}",
        f"site_id = {_toml_string(config.site_id)}",
        f"warehouse_id = {_toml_string(config.warehouse_id)}",
        "",
        "[integration.mqtt]",
        f"host = {_toml_string(config.mqtt_host)}",
        f"port = {config.mqtt_port}",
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
        payload_provider: Callable[[], tuple[bytes, bytes, bytes]],
        topic_provider: Callable[[str], str],
    ) -> None:
        """Configure the background publisher without starting its thread."""
        self._config = config
        self._payload_provider = payload_provider
        self._topic_provider = topic_provider
        self._condition = threading.Condition()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._mqtt: _MqttConnection | None = None
        self._status_lock = threading.Lock()
        self._last_publish_at: float | None = None
        self._last_error: str | None = None
        self._last_error_topic: str | None = None
        self._published_cycles = 0
        self._published_messages = 0
        self._mqtt_retry_count = 0
        self._last_mqtt_retry_at: float | None = None
        self._published_by_topic = {kind: 0 for kind in MQTT_PAYLOAD_KINDS}
        self._last_publish_by_topic: dict[str, float | None] = {
            kind: None for kind in MQTT_PAYLOAD_KINDS
        }
        # Alerts are state transitions, not telemetry.  Keep a semantic
        # fingerprint so changing timestamps and geometry measurements do not
        # cause the same active alert to be published every status interval.
        self._last_alert_fingerprint: bytes | None = None
        self._last_alert_records: dict[bytes, dict[str, Any]] | None = None
        self._last_status_fingerprint: bytes | None = None
        self._last_status_publish_monotonic: float | None = None

    def start(self) -> None:
        """Start the idempotent daemon publishing loop."""
        with self._condition:
            if self._thread is not None:
                return
            self._stop = False
            self._thread = threading.Thread(target=self._run, name="apriltag-output", daemon=True)
            self._thread.start()

    def close(self) -> None:
        """Stop the publishing loop and close its current broker connection."""
        with self._condition:
            self._stop = True
            self._condition.notify_all()
            thread = self._thread
            self._thread = None
        if thread is not None:
            thread.join(timeout=3.0)
        self._close_mqtt()

    def update_config(self, config: OutputIntegrationConfig) -> None:
        """Apply settings atomically and reconnect when transport details change."""
        with self._condition:
            mqtt_connection_changed = any(
                getattr(config, field) != getattr(self._config, field)
                for field in (
                    "mqtt_host",
                    "mqtt_port",
                    "mqtt_username",
                    "mqtt_password",
                    "mqtt_tls",
                    "mqtt_client_id",
                )
            )
            self._config = config
            # A save may change the topic identity or re-enable publishing.
            # Publish one fresh alert snapshot after every configuration update.
            self._last_alert_fingerprint = None
            self._last_alert_records = None
            self._last_status_fingerprint = None
            self._last_status_publish_monotonic = None
            if mqtt_connection_changed or not config.enabled:
                self._close_mqtt()
            self._condition.notify_all()

    def status(self) -> dict[str, Any]:
        """Return a thread-safe diagnostic snapshot for the WebUI."""
        with self._condition:
            config = self._config
            thread = self._thread
        try:
            topics = {kind: self._topic_provider(kind) for kind in MQTT_PAYLOAD_KINDS}
            configuration_error = None
        except ValueError as exc:
            topics = {}
            configuration_error = str(exc)
        with self._status_lock:
            return {
                "enabled": config.enabled,
                "topics": topics,
                "published_cycles": self._published_cycles,
                "published_messages": self._published_messages,
                "mqtt_retry_count": self._mqtt_retry_count,
                "last_mqtt_retry_at": self._last_mqtt_retry_at,
                "published_by_topic": dict(self._published_by_topic),
                "last_publish_by_topic": dict(self._last_publish_by_topic),
                "last_publish_at": self._last_publish_at,
                "last_error": self._last_error,
                "last_error_topic": self._last_error_topic,
                "configuration_error": configuration_error,
                "running": thread is not None and thread.is_alive(),
            }

    def _run(self) -> None:
        """Publish status periodically and alerts only when their state changes."""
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
                self._close_mqtt()
                continue
            publishing_kind: str | None = None
            try:
                json_payload, bits_payload, alerts_payload = self._payload_provider()
                status_fingerprint = _status_event_fingerprint(json_payload, bits_payload)
                alert_fingerprint, alert_records = _alert_event_state(alerts_payload)
                now = time.monotonic()
                with self._condition:
                    status_changed = status_fingerprint != self._last_status_fingerprint
                    heartbeat_due = (
                        self._last_status_publish_monotonic is None
                        or now - self._last_status_publish_monotonic >= config.heartbeat_s
                    )
                    publish_status = status_changed or heartbeat_due
                    publish_alerts = alert_fingerprint != self._last_alert_fingerprint
                    previous_alert_records = self._last_alert_records
                payloads: list[tuple[str, bytes]] = []
                if publish_status:
                    # JSON and bits are two representations of one atomic
                    # warehouse snapshot and are therefore always sent together.
                    payloads.extend((("json", json_payload), ("bits", bits_payload)))
                if publish_alerts:
                    payloads.append(
                        (
                            "alerts",
                            _alert_transition_payload(
                                alerts_payload,
                                previous_alert_records,
                                alert_records,
                            ),
                        )
                    )
                for publishing_kind, payload in payloads:
                    self._publish_mqtt(
                        config,
                        self._topic_provider(publishing_kind),
                        payload,
                    )
                    published_at = time.time()
                    with self._status_lock:
                        self._published_messages += 1
                        self._published_by_topic[publishing_kind] += 1
                        self._last_publish_by_topic[publishing_kind] = published_at
                    if publishing_kind == "alerts":
                        # Update only after a successful MQTT publish so a
                        # transient broker failure retries the event next cycle.
                        with self._condition:
                            self._last_alert_fingerprint = alert_fingerprint
                            self._last_alert_records = alert_records
                if publish_status:
                    # Both status representations reached the broker.
                    with self._condition:
                        self._last_status_fingerprint = status_fingerprint
                        self._last_status_publish_monotonic = time.monotonic()
                with self._status_lock:
                    if payloads:
                        self._published_cycles += 1
                        self._last_publish_at = time.time()
                    self._last_error = None
                    self._last_error_topic = None
                # A broker may close an idle connection after the 30-second
                # MQTT keepalive. Long publish cycles reconnect after both
                # representations of this snapshot have been delivered.
                if payloads and config.heartbeat_s >= 20.0:
                    self._close_mqtt()
            except Exception as exc:  # noqa: BLE001 - publisher must not kill monitoring
                with self._status_lock:
                    self._last_error = str(exc)[:500]
                    self._last_error_topic = publishing_kind
                LOGGER.warning(
                    "MQTT %s publish failed: %s",
                    publishing_kind or "snapshot",
                    exc,
                )
                self._close_mqtt()

    def _publish_mqtt(
        self, config: OutputIntegrationConfig, topic: str, payload: bytes
    ) -> None:
        if not config.mqtt_host:
            raise ValueError("MQTT host is required")
        # A broker can close an idle socket without a client-side notification.
        # Recover from one transport failure per payload; never retry an
        # application/protocol rejection. QoS 1 permits duplicate delivery if
        # the original publish succeeded but its PUBACK was lost.
        for attempt in range(2):
            if self._mqtt is None:
                self._mqtt = _MqttConnection(config)
            try:
                self._mqtt.publish(topic, payload, config.mqtt_qos, config.mqtt_retain)
                return
            except OSError:
                self._close_mqtt()
                if attempt:
                    raise
                with self._status_lock:
                    self._mqtt_retry_count += 1
                    self._last_mqtt_retry_at = time.time()

    def _close_mqtt(self) -> None:
        mqtt, self._mqtt = self._mqtt, None
        if mqtt is not None:
            mqtt.close()


_ALERT_IDENTITY_FIELDS = (
    "type",
    "severity",
    "status",
    "diagnostic_state",
    "camera_id",
    "camera_state",
    "slot_id",
    "tag_id",
    "reason",
    "message_code",
    "camera_ids",
)


def _status_event_fingerprint(json_payload: bytes, bits_payload: bytes) -> bytes:
    """Ignore transport metadata while detecting a meaningful status change."""

    try:
        document = json.loads(json_payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return json_payload + b"\x00" + bits_payload
    if not isinstance(document, dict):
        return json_payload + b"\x00" + bits_payload
    stable = dict(document)
    stable.pop("sequence", None)
    stable.pop("generated_at", None)
    return (
        json.dumps(stable, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        + b"\x00"
        + bits_payload
    )


def _alert_event_state(payload: bytes) -> tuple[bytes, dict[bytes, dict[str, Any]] | None]:
    """Return a stable alert fingerprint and the records used for recovery events."""

    try:
        document = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return payload, None
    if not isinstance(document, Mapping) or not isinstance(document.get("alerts"), list):
        return payload, None
    records: dict[bytes, dict[str, Any]] = {}
    for alert in document["alerts"]:
        if not isinstance(alert, Mapping):
            continue
        identity = {key: alert.get(key) for key in _ALERT_IDENTITY_FIELDS if key in alert}
        key = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str).encode(
            "utf-8"
        )
        records[key] = dict(alert)
    stable = {
        "schema": document.get("schema"),
        "overall_status": document.get("overall_status"),
        "alerts": sorted(key.decode("utf-8") for key in records),
    }
    fingerprint = json.dumps(stable, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return fingerprint, records


def _alert_entity_key(alert: Mapping[str, Any]) -> tuple[Any, ...]:
    """Identify the affected camera/slot independently of changing diagnostics."""

    return (
        alert.get("type"),
        alert.get("camera_id"),
        alert.get("slot_id"),
        alert.get("tag_id"),
    )


def _alert_transition_payload(
    payload: bytes,
    previous: dict[bytes, dict[str, Any]] | None,
    current: dict[bytes, dict[str, Any]] | None,
) -> bytes:
    """Add one-shot recovery details without changing the active-alert contract."""

    if previous is None or current is None:
        return payload
    try:
        document = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return payload
    if not isinstance(document, dict):
        return payload
    current_entities = {_alert_entity_key(alert) for alert in current.values()}
    resolved = []
    for identity, alert in previous.items():
        if identity in current or _alert_entity_key(alert) in current_entities:
            continue
        recovery = {
            key: alert.get(key)
            for key in (
                "type",
                "diagnostic_state",
                "camera_id",
                "camera_label",
                "camera_state",
                "slot_id",
                "slot_position",
                "tag_id",
                "reason",
            )
            if key in alert
        }
        recovery.update(
            {
                "status": "RESOLVED",
                "previous_severity": alert.get("severity"),
                "message_code": "ALERT_RESOLVED",
                "message": "Cảnh báo đã được khắc phục.",
                "resolved_at": document.get("generated_at"),
            }
        )
        resolved.append(recovery)
    document["resolved_alert_count"] = len(resolved)
    document["resolved_alerts"] = resolved
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class _MqttConnection:
    """Small MQTT 3.1.1 publisher to keep the base install dependency-free."""

    def __init__(self, config: OutputIntegrationConfig) -> None:
        """Connect and complete the MQTT 3.1.1 handshake."""
        self._config = config
        self._socket = self._connect(config)
        self._packet_id = 0

    def publish(self, topic: str, payload: bytes, qos: int, retain: bool) -> None:
        """Send one MQTT PUBLISH packet and validate QoS 1 acknowledgement."""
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
            header, response_body = self._read_packet()
            if header != 0x40 or response_body != packet_id:
                raise RuntimeError("MQTT broker did not acknowledge the message")

    def close(self) -> None:
        """Send DISCONNECT when possible, then close the socket."""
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

