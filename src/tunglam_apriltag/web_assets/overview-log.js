/**
 * overview-log.js — Bảng lưới tổng quan kho theo ngày hiện tại.
 *
 * Thay thế danh sách nhật ký sự kiện cũ bằng một lưới các ô kho, mỗi ô là
 * một hàng có:
 *   - tên ô + trạng thái hiện tại
 *   - dải timeline 24h (giờ địa phương), màu: xanh = trống, cam = có hàng,
 *     xám = chưa xác định, đỏ = lỗi, kẻ sọc = không có dữ liệu quá khứ,
 *     nền nhạt = thời gian chưa tới
 *   - thống kê trong ngày: số lần trống, số lần có hàng
 *
 * Dữ liệu lấy từ:
 *   - GET /api/v1/events?type=slot&since=<0h hôm nay> (cần quyền đăng nhập)
 *   - status.warehouse (ma trận trạng thái hiện tại, từ /api/status)
 */

const SLOT_EVENTS_LIMIT = 1000;
const SEARCH_DEBOUNCE_MS = 120;
const EVENTS_REFRESH_TTL_MS = 5000;
const FILTER_STATES = new Set(["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT", "NO_DATA"]);

function normalizeTimelineSearch(value) {
  return String(value || "")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/Đ/g, "D")
    .replace(/đ/g, "d")
    .toLowerCase()
    .trim()
    .replace(/\s+/g, " ");
}

function timelineRowMatches(row, filters) {
  const query = normalizeTimelineSearch(filters && filters.query);
  const requestedState = filters && filters.state;
  const state = requestedState === undefined || requestedState === null || requestedState === ""
    ? "ALL"
    : requestedState;
  if (state !== "ALL" && !FILTER_STATES.has(state)) return false;
  const changedOnly = Boolean(filters && filters.changedOnly);
  const searchable = normalizeTimelineSearch(`${row.slotId || ""} ${row.label || ""}`);
  if (query && !searchable.includes(query)) return false;
  if (state !== "ALL" && !(row.segments || []).some(segment => segment.state === state)) {
    return false;
  }
  return !changedOnly || Number(row.transitionCount) > 0;
}

function segmentColor(state) {
  switch (state) {
    case "EMPTY": return "empty";
    case "OCCUPIED": return "occupied";
    case "FAULT": return "fault";
    case "NO_DATA": return "no-data";
    case "FUTURE": return "future";
    default: return "unknown"; // UNKNOWN / candidate states
  }
}

function timelineState(state) {
  return ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"].includes(state)
    ? state
    : "UNKNOWN";
}

function finiteNumber(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") {
    return null;
  }
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function appendTimelineSegment(segments, state, from, to) {
  if (!(to > from)) return;
  const previous = segments[segments.length - 1];
  if (previous && previous.state === state && previous.to === from) {
    previous.to = to;
    return;
  }
  segments.push({state, from, to});
}

function normalizeRuntimeCoverage(runtimeCoverage, serviceStartedAt, now, since, until) {
  const observedUntil = finiteNumber(now);
  if (observedUntil === null) return [];
  const source = Array.isArray(runtimeCoverage)
    ? runtimeCoverage
    : [{started_at: serviceStartedAt, ended_at: null}];
  const intervals = source
    .map(interval => {
      const startedAt = finiteNumber(interval && interval.started_at);
      const rawEndedAt = interval && interval.ended_at;
      const endedAt = rawEndedAt === null
        ? observedUntil
        : finiteNumber(rawEndedAt);
      if (startedAt === null || endedAt === null) return null;
      return {
        from: Math.max(since, startedAt),
        to: Math.min(until, observedUntil, endedAt),
        active: rawEndedAt === null,
      };
    })
    .filter(interval => interval && interval.to > interval.from)
    .sort((left, right) => left.from - right.from);

  const normalized = [];
  intervals.forEach(interval => {
    const previous = normalized[normalized.length - 1];
    if (previous && interval.from < previous.to) {
      previous.to = interval.from;
      if (!(previous.to > previous.from)) normalized.pop();
    }
    normalized.push(interval);
  });
  return normalized;
}

function eventEntries(events, now, since = -Infinity, until = Infinity) {
  const observedUntil = finiteNumber(now);
  if (observedUntil === null) return [];
  return [...(events || [])]
    .map(event => ({event, occurredAt: finiteNumber(event.occurred_at)}))
    .filter(({occurredAt}) => (
      occurredAt !== null
      && occurredAt >= since
      && occurredAt <= observedUntil
      && occurredAt <= until
    ))
    .sort((left, right) => left.occurredAt - right.occurredAt);
}

function entryIsCovered(entry, coverage) {
  return coverage.some(interval => (
    entry.occurredAt >= interval.from && entry.occurredAt <= interval.to
  ));
}

/** Trả về epoch giây của 00:00:00 hôm nay theo giờ địa phương. */
function midnightLocal() {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.floor(start.getTime() / 1000);
}

/** Sự kiện slot từ API (events_since) — tạo map slot_id -> [chuyển trạng thái]. */
function groupSlotEvents(events) {
  const bySlot = new Map();
  (events || []).forEach(event => {
    if (event.type !== "slot") return;
    const list = bySlot.get(event.slot_id) || [];
    list.push(event);
    bySlot.set(event.slot_id, list);
  });
  bySlot.forEach(list => {
    list.sort((a, b) => Number(a.occurred_at) - Number(b.occurred_at));
  });
  return bySlot;
}

/**
 * Tính dải thời gian trạng thái cho một slot từ sự kiện.
 * Trả về mảng các đoạn {state, from, to} (giây epoch).
 *
 * - Trước lúc dịch vụ khởi động là NO_DATA; sau hiện tại là FUTURE.
 * - Từ lúc dịch vụ chạy đến sự kiện đầu tiên dùng old_state của sự kiện làm
 *   mốc; nếu chưa có sự kiện thì dùng trạng thái hiện tại của runtime.
 */
function buildTimeline(
  events,
  since,
  until,
  currentState,
  serviceStartedAt,
  now,
  runtimeCoverage,
) {
  const segments = [];
  const dayStart = finiteNumber(since);
  const dayEnd = finiteNumber(until);
  const rawNow = finiteNumber(now);
  if (dayStart === null || dayEnd === null || !(dayEnd > dayStart)) {
    return segments;
  }

  const observedUntil = rawNow !== null
    ? Math.max(dayStart, Math.min(dayEnd, rawNow))
    : dayStart;
  const coverage = normalizeRuntimeCoverage(
    runtimeCoverage,
    serviceStartedAt,
    observedUntil,
    dayStart,
    observedUntil,
  );
  const observedEvents = eventEntries(events, observedUntil, dayStart, observedUntil);

  let cursor = dayStart;
  coverage.forEach(interval => {
    appendTimelineSegment(segments, "NO_DATA", cursor, interval.from);
    const intervalEvents = observedEvents.filter(entry => (
      entry.occurredAt >= interval.from && entry.occurredAt <= interval.to
    ));
    let current = intervalEvents.length
      ? timelineState(intervalEvents[0].event.old_state)
      : interval.active
        ? timelineState(currentState)
        : "UNKNOWN";
    let currentFrom = interval.from;
    intervalEvents.forEach(({event, occurredAt}) => {
      const next = timelineState(event.new_state);
      appendTimelineSegment(segments, current, currentFrom, occurredAt);
      current = next;
      currentFrom = occurredAt;
    });
    appendTimelineSegment(segments, current, currentFrom, interval.to);
    cursor = interval.to;
  });
  appendTimelineSegment(segments, "NO_DATA", cursor, observedUntil);
  appendTimelineSegment(segments, "FUTURE", observedUntil, dayEnd);
  return segments;
}

function formatHour(epochSeconds) {
  const date = new Date(epochSeconds * 1000);
  return date.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
}

function slotIdToLabel(slotId) {
  // "R01C01" -> "Ô 1-1" (nếu đúng dạng), ngược lại giữ nguyên
  const match = /^R(\d+)C(\d+)$/i.exec(String(slotId || ""));
  if (match) return `${Number(match[1])}-${Number(match[2])}`;
  return String(slotId || "");
}

export class OverviewLog {
  constructor({request, getStatus, text}) {
    this.request = request;
    this.getStatus = getStatus;
    this.text = text;
    this._slotEvents = [];
    this._serviceStartedAt = null;
    this._runtimeCoverage = null;
    this._filters = {query: "", state: "ALL", changedOnly: false};
    this._host = null;
    this._status = null;
    this._searchTimer = null;
    this._controlsBound = false;
    this._refreshPromise = null;
    this._lastRefreshAt = 0;
    this._storageBound = false;
  }

  _controls() {
    return {
      filters: document.getElementById("overviewLogFilters"),
      search: document.getElementById("overviewLogSearch"),
      state: document.getElementById("overviewLogStateFilter"),
      changedOnly: document.getElementById("overviewLogChangedOnly"),
      count: document.getElementById("overviewLogResultCount"),
      empty: document.getElementById("overviewLogFilterEmpty"),
      clear: document.getElementById("overviewLogClearFilters"),
      storage: document.getElementById("overviewLogStorageEnabled"),
      storageHint: document.getElementById("overviewLogStorageHint"),
    };
  }

  _bindControls() {
    if (this._controlsBound) return;
    const controls = this._controls();
    if (!controls.search || !controls.state || !controls.changedOnly || !controls.clear) return;
    controls.search.addEventListener("input", () => {
      this._filters.query = controls.search.value;
      clearTimeout(this._searchTimer);
      this._searchTimer = setTimeout(() => this._renderResults(), SEARCH_DEBOUNCE_MS);
    });
    controls.state.addEventListener("change", () => {
      this._filters.state = FILTER_STATES.has(controls.state.value)
        ? controls.state.value
        : "ALL";
      this._renderResults();
    });
    controls.changedOnly.addEventListener("change", () => {
      this._filters.changedOnly = controls.changedOnly.checked;
      this._renderResults();
    });
    controls.clear.addEventListener("click", () => {
      clearTimeout(this._searchTimer);
      this._filters = {query: "", state: "ALL", changedOnly: false};
      controls.search.value = "";
      controls.state.value = "ALL";
      controls.changedOnly.checked = false;
      this._renderResults();
      controls.search.focus({preventScroll: true});
    });
    this._controlsBound = true;
  }

  _bindStorageControl() {
    if (this._storageBound) return;
    const {storage} = this._controls();
    if (!storage) return;
    storage.addEventListener("change", async () => {
      const enabled = storage.checked;
      storage.disabled = true;
      try {
        const saved = await this.request("/api/history/config", {
          method: "POST",
          body: JSON.stringify({enabled}),
        });
        storage.checked = Boolean(saved && saved.enabled);
        if (this._status) this._status.local_history_enabled = storage.checked;
        this._lastRefreshAt = 0;
        this._updateStorageControl();
        window.dispatchEvent(new CustomEvent("history-storage-changed", {
          detail: {enabled: storage.checked},
        }));
      } catch (error) {
        storage.checked = !enabled;
        this._updateStorageControl();
      } finally {
        storage.disabled = false;
      }
    });
    this._storageBound = true;
  }

  _updateStorageControl() {
    const {storage, storageHint} = this._controls();
    if (!storage) return;
    const enabled = Boolean(this._status && this._status.local_history_enabled);
    if (document.activeElement !== storage && !storage.disabled) storage.checked = enabled;
    if (storageHint) {
      storageHint.textContent = this.text(
        enabled ? "overviewLogStorageEnabledHint" : "overviewLogStorageDisabledHint",
      );
    }
  }

  _filtersActive() {
    return Boolean(normalizeTimelineSearch(this._filters.query))
      || this._filters.state !== "ALL"
      || this._filters.changedOnly;
  }

  applyLanguage() {
    if (this._host && this._status) this._renderResults();
  }

  /** Gọi mỗi lần vào view events (hoặc refresh): lấy sự kiện slot hôm nay. */
  async refreshEvents() {
    if (this._refreshPromise) return this._refreshPromise;
    if (Date.now() - this._lastRefreshAt < EVENTS_REFRESH_TTL_MS) {
      return this._slotEvents;
    }
    const since = midnightLocal();
    this._refreshPromise = (async () => {
      try {
        const response = await this.request(
          `/api/v1/events?type=slot&limit=${SLOT_EVENTS_LIMIT}&since=${since}`,
        );
        this._slotEvents = (response && response.events) || [];
        this._serviceStartedAt = finiteNumber(response && response.service_started_at);
        this._runtimeCoverage = Array.isArray(response && response.runtime_coverage)
          ? response.runtime_coverage
          : null;
      } catch (error) {
        // Không làm gián đoạn view khi API lỗi — giữ dữ liệu cũ.
      } finally {
        this._lastRefreshAt = Date.now();
      }
      return this._slotEvents;
    })();
    try {
      return await this._refreshPromise;
    } finally {
      this._refreshPromise = null;
    }
  }

  render(host, status) {
    this._host = host;
    this._status = status;
    this._bindControls();
    this._bindStorageControl();
    this._updateStorageControl();
    this._renderResults();
  }

  _renderResults() {
    const host = this._host;
    const status = this._status;
    if (!host) return;
    const controls = this._controls();
    const warehouse = (status && status.warehouse) || {};
    const matrix = warehouse.matrix || [];
    const events = this._slotEvents;
    const bySlot = groupSlotEvents(events);
    const since = midnightLocal();
    const until = since + 24 * 3600;
    const rows = warehouse.rows || 0;
    const columns = warehouse.columns || 0;
    const statusStartedAt = finiteNumber(status && status.service_started_at);
    const serviceStartedAt = statusStartedAt !== null
      ? statusStartedAt
      : this._serviceStartedAt;
    const now = Date.now() / 1000;
    const total = rows * columns;
    if (controls.clear) controls.clear.disabled = !this._filtersActive();

    if (!matrix.length) {
      host.replaceChildren();
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = this.text("noWarehouseGrid");
      host.append(empty);
      if (controls.count) {
        controls.count.textContent = this.text("overviewLogResultCount", {visible: 0, total: 0});
      }
      if (controls.empty) controls.empty.hidden = true;
      return;
    }

    const visibleRows = [];
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < columns; c++) {
        const slotId = slotIdForPosition(r, c);
        const label = slotIdToLabel(slotId);
        // Search is intentionally evaluated before timeline reconstruction so
        // large warehouses do not build segments for rows that cannot match.
        if (!timelineRowMatches(
          {slotId, label, segments: [], transitionCount: 0},
          {query: this._filters.query, state: "ALL", changedOnly: false},
        )) continue;
        const eventsForSlot = bySlot.get(slotId) || [];
        const currentState = (matrix[r] && matrix[r][c]) || "UNKNOWN";
        const segments = buildTimeline(
          eventsForSlot,
          since,
          until,
          currentState,
          serviceStartedAt,
          now,
          this._runtimeCoverage,
        );
        const transitionCount = countRuntimeTransitions(
          eventsForSlot,
          serviceStartedAt,
          now,
          this._runtimeCoverage,
        );
        const record = {
          slotId,
          label,
          segments,
          transitionCount,
          counts: countStates(
            eventsForSlot,
            serviceStartedAt,
            now,
            this._runtimeCoverage,
          ),
        };
        if (timelineRowMatches(record, this._filters)) visibleRows.push(record);
      }
    }

    if (controls.count) {
      controls.count.textContent = this.text("overviewLogResultCount", {
        visible: visibleRows.length,
        total,
      });
    }
    if (controls.empty) controls.empty.hidden = visibleRows.length !== 0;
    if (!visibleRows.length) {
      host.replaceChildren();
      return;
    }

    const wrapper = document.createElement("div");
    wrapper.className = "overview-log";

    const table = document.createElement("div");
    table.className = "overview-log-table";
    table.setAttribute("role", "grid");
    table.setAttribute("aria-label", this.text("overviewLogTableLabel"));

    // Header dùng đúng ba cột như các dòng dữ liệu. Năm mốc giờ nằm trong
    // riêng một trục để không bị grid ngoài tự động wrap sai vị trí.
    const headerRow = document.createElement("div");
    headerRow.className = "overview-log-row overview-log-header";
    const corner = document.createElement("div");
    corner.className = "overview-log-cell overview-log-corner";
    headerRow.append(corner);

    const axisCell = document.createElement("div");
    axisCell.className = "overview-log-cell overview-log-axis-cell";
    const axis = document.createElement("div");
    axis.className = "overview-log-axis";
    for (let hour = 0; hour <= 24; hour += 6) {
      const label = document.createElement("div");
      label.className = "overview-log-hour";
      label.style.left = `${(hour / 24) * 100}%`;
      label.textContent = `${String(hour).padStart(2, "0")}:00`;
      axis.append(label);
    }
    axisCell.append(axis);
    headerRow.append(axisCell);

    const statsHeader = document.createElement("div");
    statsHeader.className = "overview-log-cell overview-log-stats-header";
    statsHeader.setAttribute("aria-hidden", "true");
    headerRow.append(statsHeader);
    table.append(headerRow);

    visibleRows.forEach(record => {
      const row = document.createElement("div");
      row.className = "overview-log-row";

      const nameCell = document.createElement("div");
      nameCell.className = "overview-log-cell overview-log-slot-name";
      nameCell.textContent = record.label;
      nameCell.title = record.slotId;
      row.append(nameCell);

      // Timeline cell: dải màu theo segment
      const timeline = document.createElement("div");
      timeline.className = "overview-log-cell overview-log-timeline";
      const bar = document.createElement("div");
      bar.className = "overview-log-bar";
      record.segments.forEach(segment => {
        const seg = document.createElement("div");
        seg.className = `overview-log-segment is-${segmentColor(segment.state)}`;
        const left = ((segment.from - since) / (until - since)) * 100;
        const width = ((segment.to - segment.from) / (until - since)) * 100;
        seg.style.left = `${Math.max(0, left)}%`;
        seg.style.width = `${Math.max(0, width)}%`;
        const stateLabelKey = {
          EMPTY: "empty",
          OCCUPIED: "occupied",
          FAULT: "fault",
          NO_DATA: "noData",
          FUTURE: "future",
        }[segment.state] || "unknown";
        const description = `${this.text(stateLabelKey)}: ${formatHour(segment.from)} - ${formatHour(segment.to)}`;
        seg.title = description;
        seg.setAttribute("role", "img");
        seg.setAttribute("aria-label", description);
        bar.append(seg);
      });
      timeline.append(bar);
      row.append(timeline);

      // Thống kê: số lần trống, số lần có hàng
      const stats = document.createElement("div");
      stats.className = "overview-log-cell overview-log-stats";
      const emptyCount = document.createElement("span");
      emptyCount.className = "overview-log-stat empty";
      emptyCount.textContent = `${this.text("statEmpty")}: ${record.counts.empty}`;
      const occupiedCount = document.createElement("span");
      occupiedCount.className = "overview-log-stat occupied";
      occupiedCount.textContent = `${this.text("statOccupied")}: ${record.counts.occupied}`;
      stats.append(emptyCount, occupiedCount);
      row.append(stats);

      table.append(row);
    });
    wrapper.append(table);

    const legend = document.createElement("div");
    legend.className = "overview-log-legend";
    [
      ["empty", this.text("legendEmpty"), this.text("legendEmptyHint")],
      ["occupied", this.text("legendOccupied"), this.text("legendOccupiedHint")],
      ["unknown", this.text("legendUnknown"), this.text("legendUnknownHint")],
      ["fault", this.text("legendFault"), this.text("legendFaultHint")],
      ["no-data", this.text("legendNoData"), this.text("legendNoDataHint")],
      ["future", this.text("legendFuture"), this.text("legendFutureHint")],
    ]
      .forEach(([className, label, hint]) => {
        const item = document.createElement("span");
        item.className = "overview-log-legend-item";
        item.title = hint;
        const swatch = document.createElement("span");
        swatch.className = `overview-log-swatch is-${className}`;
        swatch.setAttribute("aria-hidden", "true");
        item.append(swatch, document.createTextNode(label));
        legend.append(item);
      });
    wrapper.append(legend);

    const meaning = document.createElement("p");
    meaning.className = "overview-log-legend-note";
    meaning.textContent = this.text("overviewLogDataMeaning");
    wrapper.append(meaning);

    host.replaceChildren(wrapper);
  }
}

/** Lấy slot_id tại vị trí (r,c) theo quy ước RxxCyy (1-based). */
function slotIdForPosition(rowIndex, columnIndex) {
  return `R${String(rowIndex + 1).padStart(2, "0")}C${String(columnIndex + 1).padStart(2, "0")}`;
}

/**
 * Đếm số LẦN chuyển vào trạng thái trống/có hàng trong ngày.
 * Tính từ các sự kiện chuyển trạng thái (không phải số segment):
 * mỗi sự kiện new_state=EMPTY là 1 lần trống, new_state=OCCUPIED là 1 lần có hàng.
 * Bản ghi từ runtime cũ hoặc có timestamp trong tương lai luôn bị loại bỏ.
 */
function countStates(events, serviceStartedAt, now, runtimeCoverage) {
  let empty = 0;
  let occupied = 0;
  const observedUntil = finiteNumber(now);
  if (observedUntil === null) return {empty, occupied};
  const coverage = normalizeRuntimeCoverage(
    runtimeCoverage,
    serviceStartedAt,
    observedUntil,
    -Infinity,
    observedUntil,
  );
  eventEntries(events, observedUntil)
    .filter(entry => entryIsCovered(entry, coverage))
    .forEach(({event}) => {
      if (event.type !== "slot") return;
      if (event.new_state === "EMPTY") empty++;
      else if (event.new_state === "OCCUPIED") occupied++;
    });
  return {empty, occupied};
}

function countRuntimeTransitions(events, serviceStartedAt, now, runtimeCoverage) {
  const observedUntil = finiteNumber(now);
  if (observedUntil === null) return 0;
  const coverage = normalizeRuntimeCoverage(
    runtimeCoverage,
    serviceStartedAt,
    observedUntil,
    -Infinity,
    observedUntil,
  );
  return eventEntries(events, observedUntil)
    .filter(entry => (
      entry.event.type === "slot"
      && ["EMPTY", "OCCUPIED"].includes(entry.event.new_state)
      && entryIsCovered(entry, coverage)
    ))
    .length;
}
