/**
 * overview-log.js — Bảng lưới tổng quan kho theo ngày hiện tại.
 *
 * Thay thế danh sách nhật ký sự kiện cũ bằng một lưới các ô kho, mỗi ô là
 * một hàng có:
 *   - tên ô + trạng thái hiện tại
 *   - dải timeline 24h (giờ địa phương), màu: xanh = trống, cam = có hàng,
 *     xám = không rõ (UNKNOWN/FAULT), xám nhạt = chưa có dữ liệu
 *   - thống kê trong ngày: số lần trống, số lần có hàng
 *
 * Dữ liệu lấy từ:
 *   - GET /api/v1/events?type=slot&since=<0h hôm nay> (cần quyền đăng nhập)
 *   - status.warehouse (ma trận trạng thái hiện tại, từ /api/status)
 */

const SLOT_EVENTS_LIMIT = 1000;

function segmentColor(state) {
  switch (state) {
    case "EMPTY": return "empty";
    case "OCCUPIED": return "occupied";
    default: return "unknown"; // UNKNOWN / FAULT / UNKNOWN_CANDIDATE...
  }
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
 * - currentState: trạng thái HIỆN TẠI của ô (từ status matrix). Nếu ô trống
 *   cả ngày mà không có sự kiện, timeline vẫn hiển thị màu trống.
 * - Đoạn trước sự kiện đầu tiên dùng currentState (nếu currentState là
 *   EMPTY/OCCUPIED), ngược lại UNKNOWN.
 */
function buildTimeline(events, since, until, currentState) {
  const segments = [];
  let current = currentState === "EMPTY" || currentState === "OCCUPIED"
    ? currentState
    : "UNKNOWN";
  let currentFrom = since;
  events.forEach(event => {
    const occurredAt = Number(event.occurred_at);
    if (!Number.isFinite(occurredAt) || occurredAt < since || occurredAt > until) return;
    if (occurredAt >= currentFrom && event.new_state !== current) {
      if (occurredAt > currentFrom) {
        segments.push({state: current, from: currentFrom, to: occurredAt});
      }
      current = event.new_state;
      currentFrom = occurredAt;
    }
  });
  if (until > currentFrom) {
    segments.push({state: current, from: currentFrom, to: until});
  }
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
  }

  /** Gọi mỗi lần vào view events (hoặc refresh): lấy sự kiện slot hôm nay. */
  async refreshEvents() {
    const since = midnightLocal();
    try {
      const response = await this.request(
        `/api/v1/events?type=slot&limit=${SLOT_EVENTS_LIMIT}&since=${since}`,
      );
      this._slotEvents = (response && response.events) || [];
    } catch (error) {
      // Không làm gián đoạn view khi API lỗi — giữ dữ liệu cũ.
    }
    return this._slotEvents;
  }

  render(host, status) {
    const warehouse = (status && status.warehouse) || {};
    const matrix = warehouse.matrix || [];
    const events = this._slotEvents;
    const bySlot = groupSlotEvents(events);
    const since = midnightLocal();
    const until = since + 24 * 3600;
    const rows = warehouse.rows || 0;
    const columns = warehouse.columns || 0;

    if (!matrix.length) {
      host.replaceChildren();
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = this.text("noWarehouseGrid");
      host.append(empty);
      return;
    }

    const wrapper = document.createElement("div");
    wrapper.className = "overview-log";
    const title = document.createElement("div");
    title.className = "overview-log-title";
    title.textContent = this.text("overviewLogTitle");
    wrapper.append(title);

    const table = document.createElement("div");
    table.className = "overview-log-table";
    table.setAttribute("role", "grid");
    table.setAttribute("aria-label", this.text("overviewLogTableLabel"));

    // Header: cột đầu (ô) + các mốc giờ 0h,6h,12h,18h,24h
    const headerRow = document.createElement("div");
    headerRow.className = "overview-log-row overview-log-header";
    const corner = document.createElement("div");
    corner.className = "overview-log-cell overview-log-corner";
    headerRow.append(corner);
    for (let hour = 0; hour <= 24; hour += 6) {
      const label = document.createElement("div");
      label.className = "overview-log-hour";
      label.textContent = `${String(hour).padStart(2, "0")}:00`;
      headerRow.append(label);
    }
    table.append(headerRow);

    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < columns; c++) {
        const row = document.createElement("div");
        row.className = "overview-log-row";

        // Tên ô: RxxCyy
        const nameCell = document.createElement("div");
        nameCell.className = "overview-log-cell overview-log-slot-name";
        const slotId = slotIdForPosition(r, c);
        nameCell.textContent = slotIdToLabel(slotId);
        row.append(nameCell);

      // Timeline cell: dải màu theo segment
      const timeline = document.createElement("div");
      timeline.className = "overview-log-cell overview-log-timeline";
      const bar = document.createElement("div");
      bar.className = "overview-log-bar";
      const eventsForSlot = bySlot.get(slotId) || [];
      const currentState = (matrix[r] && matrix[r][c]) || "UNKNOWN";
      const segments = buildTimeline(eventsForSlot, since, until, currentState);
      segments.forEach(segment => {
        const seg = document.createElement("div");
        seg.className = `overview-log-segment is-${segmentColor(segment.state)}`;
        const left = ((segment.from - since) / (until - since)) * 100;
        const width = ((segment.to - segment.from) / (until - since)) * 100;
        seg.style.left = `${Math.max(0, left)}%`;
        seg.style.width = `${Math.max(0, width)}%`;
        const stateLabelKey = {
          EMPTY: "empty",
          OCCUPIED: "occupied",
        }[segment.state] || "unknown";
        seg.title = `${this.text(stateLabelKey)}: ${formatHour(segment.from)} - ${formatHour(segment.to)}`;
        bar.append(seg);
      });
      // Nếu chưa có sự kiện nào: vẽ nền xám "chưa rõ"
      if (!segments.length) {
        const unknown = document.createElement("div");
        unknown.className = "overview-log-segment is-unknown";
        unknown.style.left = "0%";
        unknown.style.width = "100%";
        unknown.title = this.text("noSlotDataToday");
        bar.append(unknown);
      }
      timeline.append(bar);
      row.append(timeline);

      // Thống kê: số lần trống, số lần có hàng
      const stats = document.createElement("div");
      stats.className = "overview-log-cell overview-log-stats";
      const counts = countStates(eventsForSlot);
      const emptyCount = document.createElement("span");
      emptyCount.className = "overview-log-stat empty";
      emptyCount.textContent = `${this.text("statEmpty")}: ${counts.empty}`;
      const occupiedCount = document.createElement("span");
      occupiedCount.className = "overview-log-stat occupied";
      occupiedCount.textContent = `${this.text("statOccupied")}: ${counts.occupied}`;
      stats.append(emptyCount, occupiedCount);
      row.append(stats);

      table.append(row);
      }
    }
    wrapper.append(table);

    const legend = document.createElement("div");
    legend.className = "overview-log-legend";
    [["empty", this.text("legendEmpty")], ["occupied", this.text("legendOccupied")], ["unknown", this.text("legendUnknown")]]
      .forEach(([className, label]) => {
        const item = document.createElement("span");
        item.className = "overview-log-legend-item";
        const swatch = document.createElement("span");
        swatch.className = `overview-log-swatch is-${className}`;
        item.append(swatch, document.createTextNode(label));
        legend.append(item);
      });
    wrapper.append(legend);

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
 */
function countStates(events) {
  let empty = 0;
  let occupied = 0;
  (events || []).forEach(event => {
    if (event.type !== "slot") return;
    if (event.new_state === "EMPTY") empty++;
    else if (event.new_state === "OCCUPIED") occupied++;
  });
  return {empty, occupied};
}
