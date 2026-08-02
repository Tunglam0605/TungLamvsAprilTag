"""Poll a running WebUI and record lightweight central-PC soak evidence."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.request import Request, urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description="Record WebUI camera-health snapshots.")
    parser.add_argument("--url", default="http://127.0.0.1:8080/api/v1/warehouse/status")
    parser.add_argument("--token", required=True, help="Warehouse output token.")
    parser.add_argument("--duration-hours", type=float, required=True)
    parser.add_argument("--interval-s", type=float, default=30.0)
    parser.add_argument("--output", default="logs/soak.jsonl")
    args = parser.parse_args()
    deadline = time.monotonic() + args.duration_hours * 3600
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        while time.monotonic() < deadline:
            request = Request(args.url, headers={"X-Output-Token": args.token})
            try:
                with urlopen(request, timeout=10) as response:
                    payload = json.loads(response.read())
                handle.write(json.dumps({"recorded_at": time.time(), "status": payload}) + "\n")
                handle.flush()
            except OSError as exc:
                handle.write(
                    json.dumps({"recorded_at": time.time(), "error": type(exc).__name__}) + "\n"
                )
                handle.flush()
            time.sleep(max(1.0, args.interval_s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
