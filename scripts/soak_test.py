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
        raise ValueError(
            "APRILTAG_WEBUI_TOKEN and APRILTAG_CAMERA_ADMIN_TOKEN must be set"
        )
    return webui_token, camera_admin_token


def _local_base_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "127.0.0.1",
        "::1",
        "localhost",
    }:
        raise ValueError("--url must be an http(s) localhost WebUI URL")
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def _command(command: Sequence[str]) -> str:
    """Run a fixed local status command, retaining stdout only in memory."""
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
    except OSError:
        return ""
    return result.stdout if result.returncode == 0 else ""


def _systemd_properties(
    unit: str, command: Callable[[Sequence[str]], str] = _command
) -> dict[str, int]:
    output = command(("systemctl", "show", unit, "--property=MainPID,NRestarts", "--value"))
    values = [line.strip() for line in output.splitlines()]
    try:
        return {"main_pid": int(values[0]), "service_restarts": int(values[1])}
    except (IndexError, ValueError):
        return {"main_pid": 0, "service_restarts": 0}


def _proc_memory(pid: int, command: Callable[[Sequence[str]], str] = _command) -> tuple[int, int]:
    if pid <= 0:
        return 0, 0
    output = command(("cat", f"/proc/{pid}/status"))
    values: dict[str, int] = {}
    for line in output.splitlines():
        name, separator, raw_value = line.partition(":")
        if separator and name in {"VmRSS", "VmHWM"}:
            fields = raw_value.split()
            if fields and fields[0].isdigit():
                values[name] = int(fields[0]) * 1024
    return values.get("VmRSS", 0), values.get("VmHWM", 0)


def _journal_flags(
    unit: str, started_at: float, command: Callable[[Sequence[str]], str] = _command
) -> tuple[bool, bool]:
    output = command(("journalctl", "-u", unit, "--since", f"@{started_at:.3f}", "-o", "cat"))
    return bool(_CRASH.search(output)), bool(_OOM.search(output))


def parse_metrics(payload: Any) -> tuple[dict[str, int | bool], dict[str, int | bool]]:
    """Extract only the camera and recorder counters needed by the analyzer."""
    if not isinstance(payload, dict):
        raise ValueError("metrics response is not an object")
    cameras = payload.get("cameras")
    if not isinstance(cameras, list):
        raise ValueError("metrics response missing cameras")
    active = payload.get("active_camera_count")
    if not isinstance(active, int) or isinstance(active, bool) or active < 0:
        raise ValueError("metrics response has invalid active_camera_count")
    reconnects = 0
    healthy = 0
    for camera in cameras:
        if not isinstance(camera, dict):
            raise ValueError("metrics response has invalid camera")
        reconnect = camera.get("reconnect_count")
        if not isinstance(reconnect, int) or isinstance(reconnect, bool) or reconnect < 0:
            raise ValueError("metrics response has invalid reconnect_count")
        reconnects += reconnect
        if (
            camera.get("state") == "running"
            and camera.get("capture_thread_alive") is True
            and camera.get("processing_thread_alive") is True
        ):
            healthy += 1
    recorder = payload.get("event_recorder")
    if not isinstance(recorder, dict):
        raise ValueError("metrics response missing event_recorder")
    drops = recorder.get("dropped_queue_full")
    failures = recorder.get("writer_failures")
    if any(
        not isinstance(value, int) or isinstance(value, bool) or value < 0
        for value in (drops, failures)
    ):
        raise ValueError("metrics response has invalid EventRecorder counters")
    return (
        {
            "active": active,
            "healthy": healthy,
            "reconnects": reconnects,
            "isolation_preserved": active == 0 or healthy > 0,
        },
        {"drops": drops, "failures": failures},
    )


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
    camera_health, event_recorder = parse_metrics(metrics)
    crash, oom = journal
    return {
        "timestamp": timestamp,
        "elapsed_s": elapsed_s,
        "process_restarts": process_restarts,
        "service_restarts": max(0, systemd["service_restarts"] - initial_service_restarts),
        "crash": crash,
        "oom": oom,
        "memory_rss_bytes": memory[0],
        "memory_peak_rss_bytes": memory[1],
        "camera_health": camera_health,
        "event_recorder": event_recorder,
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
    initial = _systemd_properties(args.unit)
    last_pid = initial["main_pid"]
    process_restarts = 0
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    deadline = started_monotonic + args.duration_hours * 3600
    with output.open("a", encoding="utf-8") as stream:
        while True:
            current = _systemd_properties(args.unit)
            if current["main_pid"] and last_pid and current["main_pid"] != last_pid:
                process_restarts += 1
            if current["main_pid"]:
                last_pid = current["main_pid"]
            try:
                checkpoint = build_checkpoint(
                    _login_and_metrics(base_url, admin_token),
                    timestamp=time.time(),
                    elapsed_s=time.monotonic() - started_monotonic,
                    systemd=current,
                    initial_service_restarts=initial["service_restarts"],
                    process_restarts=process_restarts,
                    memory=_proc_memory(current["main_pid"]),
                    journal=_journal_flags(args.unit, started_wall),
                )
            except (OSError, ValueError, json.JSONDecodeError):
                # A failed poll is evidence, but never serialize response/error text.
                checkpoint = {
                    "timestamp": time.time(),
                    "elapsed_s": time.monotonic() - started_monotonic,
                    "process_restarts": process_restarts,
                    "service_restarts": max(
                        0, current["service_restarts"] - initial["service_restarts"]
                    ),
                    "crash": True,
                    "oom": False,
                    "memory_rss_bytes": 0,
                    "memory_peak_rss_bytes": 0,
                    "camera_health": {
                        "active": 0,
                        "healthy": 0,
                        "reconnects": 0,
                        "isolation_preserved": False,
                    },
                    "event_recorder": {"drops": 0, "failures": 0},
                }
            stream.write(json.dumps(checkpoint, separators=(",", ":")) + "\n")
            stream.flush()
            if args.once or time.monotonic() >= deadline:
                return 0
            time.sleep(args.interval_s)


if __name__ == "__main__":
    raise SystemExit(main())
