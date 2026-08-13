"""Behavioral contract tests for warehouse timeline filtering."""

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
def filter_results() -> dict[str, object]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the WebUI behavior contract test")

    script = r"""
import fs from "node:fs";

const path = process.argv[1];
const source = fs.readFileSync(path, "utf8")
  + "\nexport {normalizeTimelineSearch, timelineRowMatches, countRuntimeTransitions};\n";
const moduleUrl = `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`;
const {
  normalizeTimelineSearch,
  timelineRowMatches,
  countRuntimeTransitions,
} = await import(moduleUrl);

const rows = [
  {
    slotId: "R01C01",
    label: "Ô Nhập Hàng",
    segments: [{state: "EMPTY"}, {state: "FUTURE"}],
    transitionCount: 1,
  },
  {
    slotId: "R01C02",
    label: "Kệ phía Bắc",
    segments: [{state: "OCCUPIED"}, {state: "FUTURE"}],
    transitionCount: 0,
  },
  {
    slotId: "R02C01",
    label: "Kệ lỗi",
    segments: [{state: "FAULT"}, {state: "NO_DATA"}, {state: "FUTURE"}],
    transitionCount: 1,
  },
  {
    slotId: "R02C02",
    label: "Chưa gán",
    segments: [{state: "UNKNOWN"}, {state: "FUTURE"}],
    transitionCount: 0,
  },
  {
    slotId: "R03C01",
    label: "Chỉ tương lai",
    segments: [{state: "FUTURE"}],
    transitionCount: 0,
  },
];

const apply = filters => rows
  .filter(row => timelineRowMatches(row, filters))
  .map(row => row.slotId);
const runtimeStart = 1000;
const runtimeEnd = 2000;
const transitionEvents = [
  {type: "slot", occurred_at: 1100, old_state: "UNKNOWN", new_state: "FAULT"},
  {type: "slot", occurred_at: 1200, old_state: "FAULT", new_state: "UNKNOWN"},
  {type: "slot", occurred_at: 1300, old_state: "UNKNOWN", new_state: "EMPTY"},
  {type: "slot", occurred_at: 1400, old_state: "EMPTY", new_state: "OCCUPIED"},
  {type: "slot", occurred_at: 2100, old_state: "OCCUPIED", new_state: "EMPTY"},
];

process.stdout.write(JSON.stringify({
  normalized: [
    normalizeTimelineSearch("  Ô NHẬP   Hàng "),
    normalizeTimelineSearch("Kệ phía Bắc"),
  ],
  searchByLabel: apply({query: "o nhap", state: "ALL", changedOnly: false}),
  searchBySlot: apply({query: "r01c02", state: "ALL", changedOnly: false}),
  stateResults: Object.fromEntries(
    ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT", "NO_DATA"]
      .map(state => [state, apply({query: "", state, changedOnly: false})]),
  ),
  futureAsState: apply({query: "", state: "FUTURE", changedOnly: false}),
  changedOnly: apply({query: "", state: "ALL", changedOnly: true}),
  combinedAnd: apply({query: "ke", state: "FAULT", changedOnly: true}),
  zeroResults: apply({query: "khong ton tai", state: "EMPTY", changedOnly: true}),
  realTransitionCount: countRuntimeTransitions(
    transitionEvents,
    runtimeStart,
    2500,
    [{started_at: runtimeStart, ended_at: runtimeEnd}],
  ),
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


def test_search_matches_slot_or_label_without_case_or_diacritics(
    filter_results: dict[str, object],
) -> None:
    assert filter_results["normalized"] == ["o nhap hang", "ke phia bac"]
    assert filter_results["searchByLabel"] == ["R01C01"]
    assert filter_results["searchBySlot"] == ["R01C02"]


def test_state_filter_matches_real_segments_and_never_future(
    filter_results: dict[str, object],
) -> None:
    assert filter_results["stateResults"] == {
        "EMPTY": ["R01C01"],
        "OCCUPIED": ["R01C02"],
        "UNKNOWN": ["R02C02"],
        "FAULT": ["R02C01"],
        "NO_DATA": ["R02C01"],
    }
    assert filter_results["futureAsState"] == []


def test_changed_only_and_combined_filters_use_and_semantics(
    filter_results: dict[str, object],
) -> None:
    assert filter_results["changedOnly"] == ["R01C01", "R02C01"]
    assert filter_results["combinedAnd"] == ["R02C01"]
    assert filter_results["zeroResults"] == []
    assert filter_results["realTransitionCount"] == 2


def test_filter_controls_expose_count_and_zero_result_contract() -> None:
    page = OVERVIEW_LOG.with_name("app.html").read_text(encoding="utf-8")
    script = OVERVIEW_LOG.read_text(encoding="utf-8")

    for element_id in (
        "overviewLogFilters",
        "overviewLogSearch",
        "overviewLogStateFilter",
        "overviewLogChangedOnly",
        "overviewLogResultCount",
        "overviewLogFilterEmpty",
        "overviewLogClearFilters",
    ):
        assert f'id="{element_id}"' in page
    assert 'value="FUTURE"' not in page
    assert "overviewLogResultCount" in script
    assert "overviewLogFilterEmpty" in script


def test_filter_controls_survive_render_and_refresh_without_losing_focus() -> None:
    page = OVERVIEW_LOG.with_name("app.html").read_text(encoding="utf-8")
    script = OVERVIEW_LOG.read_text(encoding="utf-8")

    # The toolbar is a sibling of the replaceable result host. Re-rendering
    # eventList therefore cannot replace the focused search input or its caret.
    assert page.index('id="overviewLogFilters"') < page.index('id="eventList"')
    assert script.count('this._filters = {query: "", state: "ALL", changedOnly: false};') == 2
    assert "this._host = host;" in script
    assert "this._status = status;" in script
    assert "if (this._controlsBound) return;" in script
    assert "this._controlsBound = true;" in script
    assert 'host.replaceChildren(wrapper);' in script
    assert 'controls.search.focus({preventScroll: true});' in script


def test_search_is_debounced_and_refresh_is_single_flight_with_ttl() -> None:
    script = OVERVIEW_LOG.read_text(encoding="utf-8")

    assert "const SEARCH_DEBOUNCE_MS = 120;" in script
    assert "clearTimeout(this._searchTimer);" in script
    assert "setTimeout(() => this._renderResults(), SEARCH_DEBOUNCE_MS)" in script
    assert "const EVENTS_REFRESH_TTL_MS = 5000;" in script
    assert "if (this._refreshPromise) return this._refreshPromise;" in script
    assert "Date.now() - this._lastRefreshAt < EVENTS_REFRESH_TTL_MS" in script
    assert "this._refreshPromise = null;" in script


def test_clear_and_empty_result_controls_remain_actionable() -> None:
    page = OVERVIEW_LOG.with_name("app.html").read_text(encoding="utf-8")
    script = OVERVIEW_LOG.read_text(encoding="utf-8")

    clear_button = page.split('id="overviewLogClearFilters"', 1)[1].split(">", 1)[0]
    assert "hidden" not in clear_button
    assert "disabled" in clear_button
    assert "controls.clear.disabled = !this._filtersActive();" in script
    assert "controls.empty.hidden = visibleRows.length !== 0;" in script
    assert "if (!visibleRows.length)" in script
    assert "host.replaceChildren();" in script
