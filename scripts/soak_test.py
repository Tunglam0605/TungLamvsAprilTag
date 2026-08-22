"""Collect redacted, analyzer-compatible real-time soak checkpoints.

This is an operator-side monitor for a running local WebUI.  It never changes
the service, reads credentials only from the environment, and intentionally
does not retain HTTP payloads, command output, or exception messages.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener

DEFAULT_URL = "http://127.0.0.1:8080"
DEFAULT_UNIT = "tunglam-apriltag.service"
DEFAULT_OUTPUT = "logs/soak-72h.jsonl"
_SENSITIVE_ARGUMENT = re.compile(r"^--(?:[^=]*token|[^=]*secret|[^=]*credential)(?:=|$)", re.I)
_OOM = re.compile(r"\b(?:out of memory|oom-kill|killed process)\b", re.I)
_CRASH = re.compile(r"\b(?:segfault|core dumped|main process exited|failed with result)\b", re.I)


class MonitorError(ValueError):
    """A redacted monitor failure category; never retain command/error text."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse normally echoes unknown arguments.  Do not allow that to
        # reflect an accidentally supplied credential into a terminal/log.
        if "unrecognized arguments" in message:
            message = "invalid command line"
        super().error(message)


def _reject_cli_credentials(argv: Sequence[str]) -> None:
    if any(_SENSITIVE_ARGUMENT.match(argument) for argument in argv):
        raise ValueError("credentials must be supplied through environment variables")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    supplied = list(sys.argv[1:] if argv is None else argv)
    _reject_cli_credentials(supplied)
    parser = _SafeArgumentParser(description="Record redacted WebUI soak checkpoints.")
    parser.add_argument("--unit", default=DEFAULT_UNIT, help="systemd unit to inspect")
    parser.add_argument("--url", default=DEFAULT_URL, help="local WebUI base URL")
    parser.add_argument("--interval-s", type=float, default=30.0)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--duration-hours", type=float, default=72.0)
    parser.add_argument("--once", action="store_true", help="write one checkpoint and exit")
    args = parser.parse_args(supplied)
    if args.interval_s <= 0 or args.duration_hours <= 0:
        parser.error("--interval-s and --duration-hours must be positive")
    _local_base_url(args.url)  # validate before any monitor work starts
    return args


def load_tokens(environ: dict[str, str] | None = None) -> tuple[str, str]:
    """Load both required credentials without ever returning/logging them elsewhere."""
    environment = os.environ if environ is None else environ
    webui_token = environment.get("APRILTAG_WEBUI_TOKEN", "")
    camera_admin_token = environment.get("APRILTAG_CAMERA_ADMIN_TOKEN", "")
    if not webui_token or not camera_admin_token:
        raise ValueError("APRILTAG_WEBUI_TOKEN and APRILTAG_CAMERA_ADMIN_TOKEN must be set")
    return webui_token, camera_admin_token


def _local_base_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "127.0.0.1",
        "::1",
        "localhost",
    }:
        raise ValueError("--url must be an http(s) localhost WebUI URL")
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.params
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("--url must be a credential-free localhost origin")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("--url must have a valid port") from exc
    authority = parsed.hostname
    if parsed.hostname == "::1":
        authority = "[::1]"
    return f"{parsed.scheme}://{authority}{f':{port}' if port is not None else ''}"


def _command(command: Sequence[str]) -> str | None:
    """Run a fixed local status command, retaining stdout only in memory."""
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def _systemd_properties(
    unit: str, command: Callable[[Sequence[str]], str | None] = _command
) -> dict[str, int]:
    output = command(("systemctl", "show", unit, "--property=MainPID,NRestarts", "--value"))
    if output is None:
        raise MonitorError("systemd_read_failed")
    values = [line.strip() for line in output.splitlines()]
    try:
        main_pid, restarts = int(values[0]), int(values[1])
        if main_pid < 0 or restarts < 0:
            raise ValueError
        return {"main_pid": main_pid, "service_restarts": restarts}
    except (IndexError, ValueError):
        raise MonitorError("systemd_parse_failed") from None


def _proc_memory(
    pid: int, command: Callable[[Sequence[str]], str | None] = _command
) -> tuple[int, int]:
    if pid <= 0:
        raise MonitorError("proc_memory_unavailable")
    output = command(("cat", f"/proc/{pid}/status"))
    if output is None:
        raise MonitorError("proc_memory_read_failed")
    values: dict[str, int] = {}
    for line in output.splitlines():
        name, separator, raw_value = line.partition(":")
        if separator and name in {"VmRSS", "VmHWM"}:
            fields = raw_value.split()
            if fields and fields[0].isdigit():
                values[name] = int(fields[0]) * 1024
    if "VmRSS" not in values or "VmHWM" not in values:
        raise MonitorError("proc_memory_parse_failed")
    return values["VmRSS"], values["VmHWM"]


def _journal_flags(
    unit: str, started_at: float, command: Callable[[Sequence[str]], str | None] = _command
) -> tuple[bool, bool]:
    output = command(("journalctl", "-u", unit, "--since", f"@{started_at:.3f}", "-o", "cat"))
    if output is None:
        raise MonitorError("journal_read_failed")
    return bool(_CRASH.search(output)), bool(_OOM.search(output))


def parse_metrics(
    payload: Any,
) -> tuple[dict[str, Any], dict[str, int], dict[str, int], list[str]]:
    """Extract only the camera and recorder counters needed by the analyzer."""
    if not isinstance(payload, dict):
        raise ValueError("metrics response is not an object")
    cameras = payload.get("cameras")
    if not isinstance(cameras, list):
        raise ValueError("metrics response missing cameras")
    active = payload.get("active_camera_count")
    if not isinstance(active, int) or isinstance(active, bool) or active < 0:
        raise ValueError("metrics response has invalid active_camera_count")
    required_camera_ids = payload.get("required_camera_ids")
    if (
        not isinstance(required_camera_ids, list)
        or len(required_camera_ids) != len(set(required_camera_ids))
        or any(not isinstance(camera_id, str) or not camera_id for camera_id in required_camera_ids)
    ):
        raise ValueError("metrics response has invalid required_camera_ids")
    reconnects = 0
    healthy = 0
    per_camera: dict[str, dict[str, int | bool | str]] = {}
    for camera in cameras:
        if not isinstance(camera, dict):
            raise ValueError("metrics response has invalid camera")
        camera_id = camera.get("id")
        reconnect = camera.get("reconnect_count")
        enabled = camera.get("enabled")
        state = camera.get("state")
        if not isinstance(camera_id, str) or not camera_id or camera_id in per_camera:
            raise ValueError("metrics response has invalid camera id")
        if not isinstance(reconnect, int) or isinstance(reconnect, bool) or reconnect < 0:
            raise ValueError("metrics response has invalid reconnect_count")
        if not isinstance(enabled, bool) or not isinstance(state, str) or not state:
            raise ValueError("metrics response has invalid camera state/enabled")
        reconnects += reconnect
        is_healthy = (
            camera.get("state") == "online"
            and camera.get("capture_thread_alive") is True
            and camera.get("processing_thread_alive") is True
        )
        if is_healthy:
            healthy += 1
        per_camera[camera_id] = {
            "enabled": enabled,
            "state": state,
            "reconnect_count": reconnect,
            "capture_thread_alive": camera.get("capture_thread_alive") is True,
            "processing_thread_alive": camera.get("processing_thread_alive") is True,
        }
    if active != sum(camera["enabled"] for camera in per_camera.values()):
        raise ValueError("metrics response has inconsistent active_camera_count")
    recorder = payload.get("event_recorder")
    if not isinstance(recorder, dict):
        raise ValueError("metrics response missing event_recorder")
    drops = recorder.get("dropped_queue_full")
    failures = recorder.get("writer_failures")
    retention_failures = recorder.get("retention_failures")
    if any(
        not isinstance(value, int) or isinstance(value, bool) or value < 0
        for value in (drops, failures, retention_failures)
    ):
        raise ValueError("metrics response has invalid EventRecorder counters")
    safety = payload.get("safety_invariants")
    if not isinstance(safety, dict):
        raise ValueError("metrics response missing safety_invariants")
    unsafe_empty = _metric_counter(safety, "unsafe_empty_transitions")
    if unsafe_empty is None:
        raise ValueError("metrics response has invalid unsafe_empty_transitions")
    return (
        {
            "active": active,
            "healthy": healthy,
            "reconnects": reconnects,
            "isolation_preserved": active > 0 and healthy > 0,
            "cameras": per_camera,
            "active_ids": sorted(
                camera_id for camera_id, camera in per_camera.items() if camera["enabled"]
            ),
        },
        {"drops": drops, "failures": failures, "retention_failures": retention_failures},
        {"unsafe_empty_transitions": unsafe_empty},
        required_camera_ids,
    )


def _metric_counter(payload: dict[str, Any], name: str) -> int | None:
    value = payload.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _login_and_metrics(base_url: str, admin_token: str) -> Any:
    jar = http.cookiejar.CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    login = Request(
        f"{base_url}/api/auth/login",
        data=json.dumps({"token": admin_token}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with opener.open(login, timeout=10):
        pass
    with opener.open(Request(f"{base_url}/api/v1/metrics"), timeout=10) as response:
        return json.loads(response.read())


def build_checkpoint(
    metrics: Any,
    *,
    timestamp: float,
    elapsed_s: float,
    systemd: dict[str, int],
    initial_service_restarts: int,
    process_restarts: int,
    memory: tuple[int, int],
    journal: tuple[bool, bool],
) -> dict[str, Any]:
    camera_health, event_recorder, safety_counters, required_camera_ids = parse_metrics(metrics)
    crash, oom = journal
    if systemd["service_restarts"] < initial_service_restarts:
        raise MonitorError("systemd_restart_counter_regression")
    return {
        "timestamp": timestamp,
        "elapsed_s": elapsed_s,
        "evidence_valid": True,
        "monitor_errors": [],
        "process_restarts": process_restarts,
        "service_restarts": systemd["service_restarts"] - initial_service_restarts,
        "crash": crash,
        "oom": oom,
        "memory_rss_bytes": memory[0],
        "memory_peak_rss_bytes": memory[1],
        "camera_health": camera_health,
        "required_camera_ids": required_camera_ids,
        "event_recorder": event_recorder,
        "safety_counters": safety_counters,
    }


def _invalid_checkpoint(timestamp: float, elapsed_s: float, errors: list[str]) -> dict[str, Any]:
    """Serialize only redacted failure categories; unknown values stay unknown."""
    return {
        "timestamp": timestamp,
        "elapsed_s": elapsed_s,
        "evidence_valid": False,
        "monitor_errors": sorted(set(errors)),
    }


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        _webui_token, admin_token = load_tokens()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    base_url = _local_base_url(args.url)
    started_wall = time.time()
    started_monotonic = time.monotonic()
    try:
        initial = _systemd_properties(args.unit)
    except MonitorError as exc:
        initial = None
        initial_errors = [exc.category]
    else:
        initial_errors = []
    last_pid = initial["main_pid"] if initial else None
    last_service_restarts = initial["service_restarts"] if initial else None
    process_restarts = 0
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    deadline = started_monotonic + args.duration_hours * 3600
    with output.open("a", encoding="utf-8") as stream:
        while True:
            errors = list(initial_errors)
            try:
                current = _systemd_properties(args.unit)
            except MonitorError as exc:
                current = None
                errors.append(exc.category)
            if current and current["main_pid"] and last_pid and current["main_pid"] != last_pid:
                process_restarts += 1
            if (
                current
                and last_service_restarts is not None
                and current["service_restarts"] < last_service_restarts
            ):
                errors.append("systemd_restart_counter_regression")
            if current and current["main_pid"]:
                last_pid = current["main_pid"]
            if current:
                last_service_restarts = current["service_restarts"]
            try:
                if errors:
                    raise MonitorError(errors[-1])
                if initial is None or current is None:
                    raise MonitorError("systemd_baseline_unavailable")
                try:
                    metrics = _login_and_metrics(base_url, admin_token)
                except OSError as exc:
                    raise MonitorError("http_metrics_read_failed") from exc
                except json.JSONDecodeError as exc:
                    raise MonitorError("metrics_parse_failed") from exc
                checkpoint = build_checkpoint(
                    metrics,
                    timestamp=time.time(),
                    elapsed_s=time.monotonic() - started_monotonic,
                    systemd=current,
                    initial_service_restarts=initial["service_restarts"],
                    process_restarts=process_restarts,
                    memory=_proc_memory(current["main_pid"]),
                    journal=_journal_flags(args.unit, started_wall),
                )
            except MonitorError as exc:
                errors.append(exc.category)
                checkpoint = _invalid_checkpoint(
                    time.time(), time.monotonic() - started_monotonic, errors
                )
            except ValueError:
                errors.append("metrics_parse_failed")
                checkpoint = _invalid_checkpoint(
                    time.time(), time.monotonic() - started_monotonic, errors
                )
            stream.write(json.dumps(checkpoint, separators=(",", ":")) + "\n")
            stream.flush()
            if args.once or time.monotonic() >= deadline:
                return 0
            time.sleep(args.interval_s)


if __name__ == "__main__":
    raise SystemExit(main())
