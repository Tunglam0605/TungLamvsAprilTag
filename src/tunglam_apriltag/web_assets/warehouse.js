const STATE_CLASSES = ["empty", "occupied", "unknown", "fault", "candidate"];

export class WarehouseView {
  constructor({getConfig, setConfig, request, text, toast}) {
    this.getConfig = getConfig;
    this.setConfig = setConfig;
    this.request = request;
    this.text = text;
    this.toast = toast;
    this.form = document.getElementById("warehouseForm");
    this.grid = document.getElementById("warehouseGrid");
    this.overviewGrid = document.getElementById("overviewWarehouseGrid");
    this.rows = document.getElementById("warehouseRows");
    this.columns = document.getElementById("warehouseColumns");
    this.start = document.getElementById("warehouseStart");
    this.count = document.getElementById("warehouseCount");
    this.notice = document.getElementById("warehouseNotice");
    this.saveButton = document.getElementById("warehouseSave");
    this.slotDetail = document.createElement("aside");
    this.slotDetail.className = "slot-detail";
    document.getElementById("warehouseGenerate").addEventListener("click", () => {
      try {
        this.buildGrid();
        this.notice.textContent = "";
      } catch (error) {
        this.notice.textContent = error.message;
      }
    });
    this.form.addEventListener("submit", event => this.save(event));
  }

  renderEditor() {
    const warehouse = this.getConfig().warehouse || {
      rows: 0,
      columns: 0,
      start_tag_id: 1,
      cells: [],
    };
    this.rows.value = warehouse.rows || 4;
    this.columns.value = warehouse.columns || 6;
    this.start.value = warehouse.start_tag_id ?? 1;
    this.notice.textContent = "";
    if (!warehouse.rows || !warehouse.columns) {
      this.showUnconfigured(this.grid);
      this.count.textContent = this.text("positions", {count: 0});
      return;
    }
    const overrides = Object.fromEntries(
      (warehouse.cells || []).map(cell => [`${cell.row}:${cell.column}`, cell.tag_id]),
    );
    this.buildGrid(overrides);
  }

  renderOverview(warehouseStatus) {
    if (!warehouseStatus?.rows || !warehouseStatus?.columns) {
      this.showUnconfigured(this.overviewGrid);
      return;
    }
    const table = document.createElement("table");
    table.className = "warehouse-status-table";
    const head = table.createTHead().insertRow();
    head.append(document.createElement("th"));
    for (let column = 1; column <= warehouseStatus.columns; column += 1) {
      const heading = document.createElement("th");
      heading.scope = "col";
      heading.textContent = `${this.text("column")} ${column}`;
      head.append(heading);
    }
    const body = table.createTBody();
    warehouseStatus.matrix.forEach((states, rowIndex) => {
      const row = body.insertRow();
      const heading = document.createElement("th");
      heading.scope = "row";
      heading.className = "row-label";
      heading.textContent = `${this.text("row")} ${rowIndex + 1}`;
      row.append(heading);
      states.forEach((state, columnIndex) => {
        const cell = row.insertCell();
        cell.className = this.stateClass(state);
        cell.textContent = this.stateLabel(state);
        cell.tabIndex = 0;
        cell.role = "button";
        cell.addEventListener("click", () => this.showSlotDetail(rowIndex + 1, columnIndex + 1));
        cell.addEventListener("keydown", event => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            this.showSlotDetail(rowIndex + 1, columnIndex + 1);
          }
        });
      });
    });
    this.overviewGrid.replaceChildren(table, this.slotDetail);
  }

  updateStates(warehouseStatus) {
    const matrix = warehouseStatus?.matrix;
    if (!matrix) return;
    this.grid.querySelectorAll("[data-position]").forEach(cell => {
      const [row, column] = cell.dataset.position.split(":").map(Number);
      const state = matrix[row - 1]?.[column - 1] || "UNKNOWN";
      cell.classList.remove(...STATE_CLASSES);
      cell.classList.add(this.stateClass(state));
      const label = cell.querySelector(".cell-state");
      if (label) label.textContent = this.stateLabel(state);
    });
  }

  buildGrid(overrides = {}) {
    const rows = this.numberValue(this.rows, this.text("warehouseRows"), 1, 50);
    const columns = this.numberValue(this.columns, this.text("warehouseColumns"), 1, 50);
    const start = this.numberValue(this.start, this.text("warehouseStart"), 0, 2147483647);
    if (rows * columns > 1000) throw new Error(this.text("warehouseTooLarge"));

    const table = document.createElement("table");
    table.className = "warehouse-table";
    const header = table.createTHead().insertRow();
    header.append(document.createElement("th"));
    for (let column = 1; column <= columns; column += 1) {
      const heading = document.createElement("th");
      heading.scope = "col";
      heading.textContent = `${this.text("column")} ${column}`;
      header.append(heading);
    }
    const body = table.createTBody();
    for (let rowNumber = 1; rowNumber <= rows; rowNumber += 1) {
      const row = body.insertRow();
      const rowHeading = document.createElement("th");
      rowHeading.scope = "row";
      rowHeading.className = "row-label";
      rowHeading.textContent = `${this.text("row")} ${rowNumber}`;
      row.append(rowHeading);
      for (let column = 1; column <= columns; column += 1) {
        const key = `${rowNumber}:${column}`;
        const cell = row.insertCell();
        cell.dataset.position = key;
        cell.className = "unknown";
        const label = document.createElement("label");
        const inputId = `warehouseCell-${rowNumber}-${column}`;
        label.htmlFor = inputId;
        label.append(document.createTextNode(`H${rowNumber} · C${column}`));
        const state = document.createElement("span");
        state.className = "cell-state";
        state.textContent = this.text("unknown");
        label.append(state);
        const input = document.createElement("input");
        input.id = inputId;
        input.type = "number";
        input.min = "0";
        input.max = "2147483647";
        input.dataset.warehouseCell = "";
        input.dataset.row = String(rowNumber);
        input.dataset.column = String(column);
        input.value = String(
          overrides[key] ?? this.defaultId(rowNumber, column, columns, start),
        );
        input.setAttribute(
          "aria-label",
          `${this.text("row")} ${rowNumber}, ${this.text("column")} ${column}`,
        );
        cell.append(label, input);
      }
    }
    this.grid.replaceChildren(table);
    this.count.textContent = this.text("positions", {count: rows * columns});
  }

  async save(event) {
    event.preventDefault();
    this.notice.textContent = "";
    this.saveButton.disabled = true;
    this.saveButton.textContent = this.text("warehouseSaving");
    try {
      const warehouse = this.payload();
      const saved = await this.request("/api/config", {
        method: "POST",
        body: JSON.stringify({warehouse}),
      });
      this.setConfig(saved);
      this.renderEditor();
      this.toast(this.text("warehouseSaved"));
    } catch (error) {
      this.notice.textContent = error.message;
    } finally {
      this.saveButton.disabled = false;
      this.saveButton.textContent = this.text("warehouseSave");
    }
  }

  payload() {
    const rows = this.numberValue(this.rows, this.text("warehouseRows"), 1, 50);
    const columns = this.numberValue(this.columns, this.text("warehouseColumns"), 1, 50);
    const start = this.numberValue(this.start, this.text("warehouseStart"), 0, 2147483647);
    const inputs = [...this.grid.querySelectorAll("[data-warehouse-cell]")];
    if (inputs.length !== rows * columns) throw new Error(this.text("warehouseRegenerate"));
    const seen = new Set();
    const cells = inputs.map(input => {
      const tagId = Number(input.value);
      if (!Number.isInteger(tagId) || tagId < 0 || tagId > 2147483647) {
        throw new Error(this.text("warehouseInvalidCode"));
      }
      if (seen.has(tagId)) {
        throw new Error(this.text("warehouseDuplicateCode", {id: tagId}));
      }
      seen.add(tagId);
      return {
        row: Number(input.dataset.row),
        column: Number(input.dataset.column),
        tag_id: tagId,
      };
    });
    return {
      rows,
      columns,
      start_tag_id: start,
      cells: cells.filter(cell => (
        cell.tag_id !== this.defaultId(cell.row, cell.column, columns, start)
      )),
    };
  }

  numberValue(input, label, minimum, maximum) {
    const value = Number(input.value);
    if (!Number.isInteger(value) || value < minimum || value > maximum) {
      throw new Error(this.text("rangeError", {label, min: minimum, max: maximum}));
    }
    return value;
  }

  defaultId(row, column, columns, start) {
    return start + (row - 1) * columns + column - 1;
  }

  stateClass(state) {
    return String(state || "UNKNOWN").toLowerCase().replaceAll("_", "-");
  }

  stateLabel(state) {
    return this.text({
      EMPTY: "empty",
      OCCUPIED: "occupied",
      FAULT: "fault",
      EMPTY_CANDIDATE: "emptyCandidate",
      OCCUPIED_CANDIDATE: "occupiedCandidate",
      UNKNOWN: "unknown",
    }[state] || "unknown");
  }

  async showSlotDetail(row, column) {
    const slot = (this.getConfig().slots || []).find(item => item.row === row && item.column === column);
    const slotId = slot?.id || `R${String(row).padStart(2, "0")}C${String(column).padStart(2, "0")}`;
    try {
      const detail = await this.request(`/api/v1/slots/${encodeURIComponent(slotId)}`);
      this.slotDetail.replaceChildren(
        this.detailLine("Slot", detail.slot_id),
        this.detailLine("State", detail.state),
        this.detailLine("Confidence", detail.confidence),
        this.detailLine("Reason", detail.reason),
        this.detailLine("Changed", detail.changed_at),
        this.detailLine("Last observation", detail.last_observation_at),
        this.detailLine("Cameras", (detail.cameras || []).join(", ") || "-"),
      );
    } catch (error) {
      this.slotDetail.textContent = error.message;
    }
  }

  detailLine(label, value) {
    const line = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = `${label}: `;
    line.append(name, document.createTextNode(value ?? "-"));
    return line;
  }

  showUnconfigured(host) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const content = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = this.text("warehouseUnconfigured");
    const hint = document.createElement("p");
    hint.textContent = this.text("warehouseUnconfiguredHint");
    content.append(title, hint);
    empty.append(content);
    host.replaceChildren(empty);
  }
}
