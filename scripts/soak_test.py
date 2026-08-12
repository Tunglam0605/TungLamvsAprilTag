"""Poll a running WebUI and record lightweight central-PC soak evidence."""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import time
from pathlib import Path
from urllib.request import HTTPCookieProcessor, Request, build_opener


def main() -> int:
    parser = argparse.ArgumentParser(description="Record WebUI camera-health snapshots.")
    parser.add_argument("--url", default="http://127.0.0.1:8080/api/status")
    parser.add_argument("--token", required=True, help="WebUI sign-in token.")
    parser.add_argument("--duration-hours", type=float, required=True)
    parser.add_argument("--interval-s", type=float, default=30.0)
    parser.add_argument("--output", default="logs/soak.jsonl")
    args = parser.parse_args()
    cookie_jar = http.cookiejar.CookieJar()
    opener = build_opener(HTTPCookieProcessor(cookie_jar))
    base_url = args.url.split("/api/", 1)[0]
    login = Request(
        f"{base_url}/api/auth/login",
        data=json.dumps({"token": args.token}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with opener.open(login, timeout=10):
        pass
    deadline = time.monotonic() + args.duration_hours * 3600
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        while time.monotonic() < deadline:
            request = Request(args.url)
            try:
                with opener.open(request, timeout=10) as response:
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
