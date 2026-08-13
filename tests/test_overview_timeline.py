"""Behavioral contract tests for the WebUI's 24-hour warehouse timeline."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

OVERVIEW_LOG = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "tunglam_apriltag"
    / "web_assets"
    / "overview-log.js"
)


@pytest.fixture(scope="module")
def timeline_fixture() -> dict[str, object]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the WebUI behavior contract test")

    script = r"""
import fs from "node:fs";

const path = process.argv[1];
const source = fs.readFileSync(path, "utf8")
  + "\nexport {buildTimeline, countStates};\n";
const moduleUrl = `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`;
const {buildTimeline, countStates} = await import(moduleUrl);

const midnight = Date.UTC(2026, 7, 13, 0, 0, 0) / 1000;
const serviceStartedAt = midnight + 9 * 3600;
const firstTransitionAt = serviceStartedAt + 5 * 60;
const now = midnight + 10 * 3600;
const nextMidnight = midnight + 24 * 3600;
const runtimeCoverage = [{started_at: serviceStartedAt, ended_at: null}];
const events = [
  {
    // A retained database row from before this process started. It must not
    // affect either the reconstructed live timeline or today's counters.
    type: "slot",
    slot_id: "R01C01",
    occurred_at: serviceStartedAt - 60,
    old_state: "EMPTY",
    new_state: "OCCUPIED",
  },
  {
    type: "slot",
    slot_id: "R01C01",
    occurred_at: firstTransitionAt,
    old_state: "UNKNOWN",
    new_state: "EMPTY",
  },
];

process.stdout.write(JSON.stringify({
  midnight,
  serviceStartedAt,
  firstTransitionAt,
  now,
  nextMidnight,
  segments: buildTimeline(
    events,
    midnight,
    nextMidnight,
    "EMPTY",
    serviceStartedAt,
    now,
    runtimeCoverage,
  ),
  counts: countStates(events, serviceStartedAt, now, runtimeCoverage),
}));
"""
    completed = subprocess.run(
        [node, "--input-type=module", "-e", script, str(OVERVIEW_LOG)],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return json.loads(completed.stdout)


def test_timeline_before_the_first_observation_is_no_data(
    timeline_fixture: dict[str, object],
) -> None:
    """Startup and the first transition are separate evidence boundaries."""
    result = timeline_fixture

    assert result["segments"] == [
        {
            "state": "NO_DATA",
            "from": result["midnight"],
            "to": result["serviceStartedAt"],
        },
        {
            "state": "UNKNOWN",
            "from": result["serviceStartedAt"],
            "to": result["firstTransitionAt"],
        },
        {
            "state": "EMPTY",
            "from": result["firstTransitionAt"],
            "to": result["now"],
        },
        {
            "state": "FUTURE",
            "from": result["now"],
            "to": result["nextMidnight"],
        },
    ]


def test_timeline_counts_only_real_state_transitions(
    timeline_fixture: dict[str, object],
) -> None:
    """NO_DATA and pre-start database events must not inflate live counters."""
    assert timeline_fixture["counts"] == {"empty": 1, "occupied": 0}


@pytest.fixture(scope="module")
def multi_runtime_fixture() -> dict[str, object]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the WebUI behavior contract test")

    script = r"""
import fs from "node:fs";

const path = process.argv[1];
const source = fs.readFileSync(path, "utf8")
  + "\nexport {buildTimeline, countStates};\n";
const moduleUrl = `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`;
const {buildTimeline, countStates} = await import(moduleUrl);

const dayStart = Date.UTC(2026, 7, 13, 0, 0, 0) / 1000;
const at = (hours, minutes = 0) => dayStart + hours * 3600 + minutes * 60;
const dayEnd = at(24);
const now = at(12);
const runtimeCoverage = [
  {started_at: at(9), ended_at: at(10)},
  {started_at: at(11), ended_at: null},
];
const events = [
  // Persistent history outside every covered runtime must be ignored.
  {type: "slot", occurred_at: at(8, 30), old_state: "EMPTY", new_state: "OCCUPIED"},
  {type: "slot", occurred_at: at(9, 5), old_state: "UNKNOWN", new_state: "EMPTY"},
  // This row is in the known 10:00-11:00 downtime gap.
  {type: "slot", occurred_at: at(10, 30), old_state: "EMPTY", new_state: "OCCUPIED"},
  {type: "slot", occurred_at: at(11, 10), old_state: "UNKNOWN", new_state: "OCCUPIED"},
  // A future timestamp cannot affect either the bar or today's counters.
  {type: "slot", occurred_at: at(12, 30), old_state: "OCCUPIED", new_state: "EMPTY"},
];

process.stdout.write(JSON.stringify({
  dayStart,
  dayEnd,
  now,
  segments: buildTimeline(
    events,
    dayStart,
    dayEnd,
    "OCCUPIED",
    at(11),
    now,
    runtimeCoverage,
  ),
  counts: countStates(events, at(11), now, runtimeCoverage),
}));
"""
    completed = subprocess.run(
        [node, "--input-type=module", "-e", script, str(OVERVIEW_LOG)],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return json.loads(completed.stdout)


def test_timeline_preserves_downtime_between_multiple_runtimes(
    multi_runtime_fixture: dict[str, object],
) -> None:
    result = multi_runtime_fixture
    day_start = int(result["dayStart"])

    def at(hours: int, minutes: int = 0) -> int:
        return day_start + hours * 3600 + minutes * 60

    assert result["segments"] == [
        {"state": "NO_DATA", "from": at(0), "to": at(9)},
        {"state": "UNKNOWN", "from": at(9), "to": at(9, 5)},
        {"state": "EMPTY", "from": at(9, 5), "to": at(10)},
        {"state": "NO_DATA", "from": at(10), "to": at(11)},
        {"state": "UNKNOWN", "from": at(11), "to": at(11, 10)},
        {"state": "OCCUPIED", "from": at(11, 10), "to": at(12)},
        {"state": "FUTURE", "from": at(12), "to": at(24)},
    ]


def test_counts_only_include_events_inside_runtime_coverage(
    multi_runtime_fixture: dict[str, object],
) -> None:
    assert multi_runtime_fixture["counts"] == {"empty": 1, "occupied": 1}
