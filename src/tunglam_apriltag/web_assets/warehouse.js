/**
 * Trình biên tập sơ đồ kho và bảng trạng thái runtime.
 *
 * ID AprilTag được cấp theo thứ tự trái sang phải, trên xuống dưới. Số ô luôn
 * bị giới hạn đồng thời bởi dung lượng family, ID bắt đầu và giới hạn an toàn
 * của lưới WebUI.
 */
const STATE_CLASSES = ["empty", "occupied", "unknown", "fault", "misaligned", "candidate"];
const FALLBACK_FAMILY = {
  name: "tagStandard41h12",
  id_count: 2115,
  maximum_id: 2114,
  grid_limit: 1000,
};

// Keep the first paint of the warehouse grid aligned with the last runtime
// snapshot.  A missing snapshot is the only case where UNKNOWN is appropriate.
export function stateForWarehousePosition(warehouseStatus, row, column) {
  return warehouseStatus?.matrix?.[row - 1]?.[column - 1] || "UNKNOWN";
}

export class WarehouseView {
  constructor({getConfig, getStatus, setConfig, request, text, toast}) {
    this.getConfig = getConfig;
    this.getStatus = getStatus || (() => ({}));
    this.setConfig = setConfig;
    this.request = request;
    this.text = text;
    this.toast = toast;
    // Fail closed until /api/v1/me explicitly grants warehouse.write.
    this.readOnly = true;
    this.form = document.getElementById("warehouseForm");
    this.view = document.getElementById("view-warehouse");
    this.pageHint = document.getElementById("warehousePageHint");
    this.pageTitle = document.querySelector("#view-warehouse [data-i18n='warehousePageTitle']");
    this.readOnlyNotice = document.getElementById("warehouseReadOnlyNotice");
    this.grid = document.getElementById("warehouseGrid");
    this.overviewGrid = document.getElementById("overviewWarehouseGrid");
    this.rows = document.getElementById("warehouseRows");
    this.columns = document.getElementById("warehouseColumns");
    this.start = document.getElementById("warehouseStart");
    this.name = document.getElementById("warehouseName");
    this.displayName = document.getElementById("warehouseDisplayName");
    this.family = document.getElementById("warehouseFamily");
    this.familySample = document.getElementById("warehouseFamilySample");
    this.familyName = document.getElementById("warehouseFamilyName");
    this.familyCapacity = document.getElementById("warehouseFamilyCapacity");
    this.familyLimit = document.getElementById("warehouseFamilyLimit");
    this.gridConstraint = document.getElementById("warehouseGridConstraint");
    this.count = document.getElementById("warehouseCount");
    this.gridTitle = document.getElementById("warehouseGridTitle");
    this.gridHint = document.getElementById("warehouseGridHint");
    this.historyPanel = document.getElementById("slotHistoryPanel");
    this.adaptiveReferencePanel = document.getElementById("adaptiveReferencePanel");
    this.adaptiveReferenceList = document.getElementById("adaptiveReferenceList");
    this.notice = document.getElementById("warehouseNotice");
    this.saveButton = document.getElementById("warehouseSave");
    this.historySlot = document.getElementById("slotHistorySlot");
    this.historyState = document.getElementById("slotHistoryState");
    this.historyList = document.getElementById("slotHistoryList");
    this.historyStorage = document.getElementById("slotHistoryStorage");
    this.historyMore = document.getElementById("slotHistoryMore");
    this.historyRefresh = document.getElementById("slotHistoryRefresh");
    this.historyDate = document.getElementById("slotHistoryDate");
    this.historyClearDate = document.getElementById("slotHistoryClearDate");
    this.currentBadge = document.getElementById("slotHistoryCurrentBadge");
    this.historyOffset = 0;
    this.historyLoading = false;
    this.historyRequest = 0;
    this.lastSelectedRuntimeState = null;
    this.adaptiveReferenceRequest = 0;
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
    this.family.addEventListener("change", () => this.changeFamily());
    [this.rows, this.columns, this.start].forEach(input => {
      input.addEventListener("input", () => this.updateGridConstraint());
    });
    this.name.addEventListener("input", () => this.renderWarehouseName());
    this.form.addEventListener("submit", event => this.save(event));
    if (this.historySlot) {
      this.historySlot.addEventListener("change", () => {
        this.renderCurrentSlotBadge();
        this.syncSelectedCellFromHistorySlot();
        this.loadSlotHistory();
        this.loadAdaptiveReferences();
      });
    }
    if (this.historyState) {
      this.historyState.addEventListener("change", () => this.loadSlotHistory());
    }
    if (this.historyRefresh) {
      this.historyRefresh.addEventListener("click", () => this.loadSlotHistory());
    }
    if (this.historyDate) {
      this.historyDate.max = this.localDateValue(new Date());
      this.historyDate.addEventListener("change", () => {
        this.historyClearDate.disabled = !this.historyDate.value;
        this.loadSlotHistory();
      });
    }
    if (this.historyClearDate) {
      this.historyClearDate.addEventListener("click", () => {
        this.historyDate.value = "";
        this.historyClearDate.disabled = true;
        this.loadSlotHistory();
        this.historyDate.focus({preventScroll: true});
      });
    }
    if (this.historyMore) {
      this.historyMore.addEventListener("click", () => this.loadSlotHistory({append: true}));
    }
  }

  /** Apply capability-based presentation without treating hidden controls as security. */
  setReadOnly(readOnly) {
    this.readOnly = Boolean(readOnly);
    this.form.hidden = this.readOnly;
    this.form.setAttribute("aria-hidden", String(this.readOnly));
    this.readOnlyNotice.hidden = !this.readOnly;
    this.view.classList.toggle("is-read-only", this.readOnly);
    this.pageHint.dataset.i18n = this.readOnly ? "warehouseOperatorHint" : "warehouseAdminHint";
    this.pageHint.textContent = this.text(this.pageHint.dataset.i18n);
    this.grid.querySelectorAll("[data-warehouse-cell]").forEach(input => {
      input.readOnly = this.readOnly;
      input.tabIndex = this.readOnly ? -1 : 0;
      input.setAttribute("aria-readonly", String(this.readOnly));
    });
  }

  /** Separate the operational state/history screen from administrator setup. */
  setMode(mode, canWrite = false) {
    const settingsMode = mode === "settings";
    this.readOnly = !settingsMode || !canWrite;
    this.form.hidden = !settingsMode || !canWrite;
    this.form.setAttribute("aria-hidden", String(this.form.hidden));
    this.historyPanel.hidden = settingsMode;
    this.adaptiveReferencePanel.hidden = !settingsMode || !canWrite;
    this.readOnlyNotice.hidden = true;
    this.view.classList.toggle("is-read-only", this.readOnly);
    this.view.classList.toggle("is-monitoring", !settingsMode);
    this.pageTitle.dataset.i18n = settingsMode
      ? "warehouseSettingsPageTitle"
      : "warehousePageTitle";
    this.pageHint.dataset.i18n = settingsMode
      ? "warehouseSettingsHint"
      : "warehouseOperatorHint";
    this.gridTitle.dataset.i18n = settingsMode
      ? "warehouseGridTitle"
      : "warehouseStatusGridTitle";
    this.gridHint.dataset.i18n = settingsMode
      ? "warehouseGridHint"
      : "warehouseStatusGridHint";
    [this.pageTitle, this.pageHint, this.gridTitle, this.gridHint].forEach(element => {
      element.textContent = this.text(element.dataset.i18n);
    });
    this.grid.querySelectorAll("[data-warehouse-cell]").forEach(input => {
      input.readOnly = this.readOnly;
      input.tabIndex = this.readOnly ? -1 : 0;
      input.setAttribute("aria-readonly", String(this.readOnly));
    });
  }

  renderEditor() {
    // Khi chưa có kho, dựng giá trị gợi ý nhưng không tự ghi cấu hình xuống server.
    const warehouse = this.getConfig().warehouse || {
      name: this.text("warehouseDefaultName"),
      family: FALLBACK_FAMILY.name,
      rows: 0,
      columns: 0,
      start_tag_id: 0,
      cells: [],
    };
    this.name.value = warehouse.name || this.text("warehouseDefaultName");
    this.renderWarehouseName();
    this.populateFamilies(warehouse.family || FALLBACK_FAMILY.name);
    this.rows.value = warehouse.rows || 4;
    this.columns.value = warehouse.columns || 6;
    this.start.value = warehouse.start_tag_id ?? 0;
    this.renderFamilySummary();
    this.notice.textContent = "";
    if (!warehouse.rows || !warehouse.columns) {
      this.showUnconfigured(this.grid);
      this.count.textContent = this.text("positions", {count: 0});
      this.renderHistorySlots();
      return;
    }
    const overrides = Object.fromEntries(
      (warehouse.cells || []).map(cell => [`${cell.row}:${cell.column}`, cell.tag_id]),
    );
    this.buildGrid(overrides);
    this.renderHistorySlots();
  }

  familyCatalog() {
    const catalog = this.getConfig().tag_families;
    return Array.isArray(catalog) && catalog.length ? catalog : [FALLBACK_FAMILY];
  }

  selectedFamily() {
    return this.familyCatalog().find(item => item.name === this.family.value) || FALLBACK_FAMILY;
  }

  populateFamilies(selectedName) {
    const catalog = this.familyCatalog();
    const options = catalog.map(item => {
      const option = document.createElement("option");
      option.value = item.name;
      option.textContent = this.text("warehouseFamilyOption", {
        family: item.name,
        count: this.formatNumber(item.id_count),
      });
      return option;
    });
    this.family.replaceChildren(...options);
    this.family.value = catalog.some(item => item.name === selectedName)
      ? selectedName
      : catalog.find(item => item.name === FALLBACK_FAMILY.name)?.name || catalog[0].name;
  }

  renderFamilySummary() {
    const family = this.selectedFamily();
    this.familyName.textContent = family.name;
    this.familyCapacity.textContent = this.text("warehouseFamilyCapacity", {
      count: this.formatNumber(family.id_count),
      max: this.formatNumber(family.maximum_id),
    });
    this.familyLimit.textContent = this.text("warehouseFamilyGridLimit", {
      count: this.formatNumber(family.grid_limit),
    });
    this.familySample.src = `/assets/apriltag-sample-${family.name}.png`;
    this.familySample.alt = this.text("warehouseFamilySampleAlt", {family: family.name});
    this.start.max = String(family.maximum_id);
    this.updateGridConstraint();
    this.grid.querySelectorAll("[data-warehouse-cell]").forEach(input => {
      input.max = String(family.maximum_id);
    });
  }

  changeFamily() {
    this.renderFamilySummary();
    this.grid.replaceChildren();
    this.count.textContent = this.text("positions", {count: 0});
    this.notice.textContent = this.text("warehouseFamilyRegenerate");
  }

  renderWarehouseName() {
    const name = this.name.value.trim();
    this.displayName.textContent = name ? ` - ${name}` : "";
  }

  updateGridConstraint() {
    const family = this.selectedFamily();
    const startValue = Number(this.start.value);
    const start = Number.isInteger(startValue) && startValue >= 0
      ? Math.min(startValue, family.maximum_id)
      : 0;
    const availableIds = Math.max(0, family.maximum_id - start + 1);
    const limit = Math.min(family.grid_limit, availableIds);
    const rows = Number(this.rows.value);
    const columns = Number(this.columns.value);
    const validRows = Number.isInteger(rows) && rows > 0 ? rows : 1;
    const validColumns = Number.isInteger(columns) && columns > 0 ? columns : 1;
    // Giá trị max của một chiều phụ thuộc tức thời vào chiều còn lại.
    const maximumRows = Math.max(1, Math.floor(limit / validColumns));
    const maximumColumns = Math.max(1, Math.floor(limit / validRows));
    this.rows.max = String(maximumRows);
    this.columns.max = String(maximumColumns);
    const count = Number.isInteger(rows) && Number.isInteger(columns) && rows > 0 && columns > 0
      ? rows * columns
      : 0;
    const exceeded = count > limit;
    this.gridConstraint.classList.toggle("is-invalid", exceeded);
    this.gridConstraint.textContent = exceeded
      ? this.text("warehouseGridUsageExceeded", {
        count: this.formatNumber(count),
        limit: this.formatNumber(limit),
        over: this.formatNumber(count - limit),
        rows: this.formatNumber(validRows),
        columns: this.formatNumber(validColumns),
        maximumRows: this.formatNumber(maximumRows),
        maximumColumns: this.formatNumber(maximumColumns),
      })
      : this.text("warehouseGridUsage", {
        count: this.formatNumber(count),
        limit: this.formatNumber(limit),
        start: this.formatNumber(start),
        rows: this.formatNumber(validRows),
        columns: this.formatNumber(validColumns),
        maximumRows: this.formatNumber(maximumRows),
        maximumColumns: this.formatNumber(maximumColumns),
      });
  }

  renderOverview(warehouseStatus) {
    // Matrix runtime là nguồn trạng thái; cấu hình chỉ cung cấp hình học và tag ID.
    if (!warehouseStatus?.rows || !warehouseStatus?.columns) {
      this.showUnconfigured(this.overviewGrid);
      return;
    }
    const existingTable = this.overviewGrid.querySelector(".warehouse-status-table");
    if (
      existingTable
      && existingTable.tBodies[0]?.rows.length === warehouseStatus.rows
      && existingTable.tHead?.rows[0]?.cells.length === warehouseStatus.columns + 1
    ) {
      const rows = existingTable.tBodies[0].rows;
      warehouseStatus.matrix.forEach((states, rowIndex) => {
        const row = rows[rowIndex];
        if (!row) return;
        states.forEach((state, columnIndex) => {
          const cell = row.cells[columnIndex + 1];
          if (!cell) return;
          const targetClass = this.stateClass(state);
          if (cell.className !== targetClass) {
            cell.className = targetClass;
          }
          const content = cell.querySelector(".warehouse-state-content");
          if (content) {
            const label = content.querySelector(".warehouse-state-label");
            const newLabel = this.stateLabel(state);
            if (label && label.textContent !== newLabel) {
              label.textContent = newLabel;
            }
            this.updateEmptyDuration(
              content,
              state,
              warehouseStatus.state_age_s?.[rowIndex]?.[columnIndex],
            );
          } else {
            this.renderStateContent(
              cell,
              state,
              warehouseStatus.state_age_s?.[rowIndex]?.[columnIndex],
            );
          }
        });
      });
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
        this.renderStateContent(
          cell,
          state,
          warehouseStatus.state_age_s?.[rowIndex]?.[columnIndex],
        );
        this.renderCameraAssignments(
          cell,
          rowIndex + 1,
          columnIndex + 1,
          warehouseStatus.view_health?.[rowIndex]?.[columnIndex] || [],
          state,
        );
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

  renderCameraAssignments(cell, row, column, cameraHealth = [], slotState = "UNKNOWN") {
    const config = this.getConfig();
    const slot = (config.slots || []).find(item => item.row === row && item.column === column);
    const cameraLabels = new Map(
      (config.cameras || []).map(camera => [camera.id, camera.label || camera.id]),
    );
    const cameraIds = [...new Set((slot?.views || []).map(view => view.camera_id))];
    const assignments = document.createElement("span");
    assignments.className = "slot-camera-assignments";
    if (!cameraIds.length) {
      const unassigned = document.createElement("span");
      unassigned.className = "slot-camera-unassigned";
      unassigned.textContent = this.text("slotNoCamera");
      assignments.append(unassigned);
    } else {
      const healthByCamera = new Map(cameraHealth.map(item => [item.camera_id, item]));
      cameraIds.forEach(cameraId => {
        const health = healthByCamera.get(cameraId);
        const badge = document.createElement("span");
        badge.className = `slot-camera-badge ${this.cameraReportClass(health?.status, slotState)}`;
        badge.dataset.cameraId = cameraId;
        badge.textContent = cameraLabels.get(cameraId) || cameraId;
        badge.title = health
          ? `${health.label || cameraId}: ${this.cameraHealthLabel(health.status, slotState)}`
          : cameraId;
        assignments.append(badge);
      });
    }
    assignments.setAttribute(
      "aria-label",
      cameraIds.length
        ? this.text("slotObservedBy", {cameras: cameraIds.join(", ")})
        : this.text("slotNoCamera"),
    );
    cell.append(assignments);
  }

  updateStates(warehouseStatus) {
    // Cập nhật trạng thái/timer tại chỗ để không làm mất focus của ô nhập tag ID.
    const matrix = warehouseStatus?.matrix;
    if (!matrix) return;
    this.grid.querySelectorAll("[data-position]").forEach(cell => {
      const [row, column] = cell.dataset.position.split(":").map(Number);
      const state = stateForWarehousePosition(warehouseStatus, row, column);
      const age = warehouseStatus.state_age_s?.[row - 1]?.[column - 1];
      cell.classList.remove(...STATE_CLASSES);
      cell.classList.add(this.stateClass(state));
      const label = cell.querySelector(".cell-state");
      if (label) label.textContent = this.stateLabel(state);
      this.updateStateDuration(cell.querySelector(".cell-state-content"), state, age);
      this.updateCameraHealth(
        cell,
        warehouseStatus.view_health?.[row - 1]?.[column - 1] || [],
        state,
      );
    });
    const selected = this.historySlot.selectedOptions[0];
    if (selected?.dataset.row && selected?.dataset.column) {
      const state = stateForWarehousePosition(
        warehouseStatus,
        Number(selected.dataset.row),
        Number(selected.dataset.column),
      );
      if (this.lastSelectedRuntimeState && this.lastSelectedRuntimeState !== state) {
        window.clearTimeout(this._historyReloadTimer);
        this._historyReloadTimer = window.setTimeout(() => this.loadSlotHistory(), 500);
      }
      this.lastSelectedRuntimeState = state;
    }
  }

  buildGrid(overrides = {}) {
    // `overrides` chỉ chứa ID đã sửa; các ô còn lại được sinh tuần tự.
    const warehouseStatus = this.getStatus()?.warehouse;
    const family = this.selectedFamily();
    const rows = this.numberValue(this.rows, this.text("warehouseRows"), 1, family.grid_limit);
    const columns = this.numberValue(
      this.columns, this.text("warehouseColumns"), 1, family.grid_limit,
    );
    const start = this.numberValue(this.start, this.text("warehouseStart"), 0, family.maximum_id);
    this.validateWarehouseRange(rows, columns, start, family);
    const usedTagIds = new Set(
      Object.values(overrides)
        .map(Number)
        .filter(value => Number.isInteger(value) && value >= 0),
    );
    const missingPositions = [];
    for (let row = 1; row <= rows; row += 1) {
      for (let column = 1; column <= columns; column += 1) {
        if (!Object.hasOwn(overrides, `${row}:${column}`)) missingPositions.push([row, column]);
      }
    }
    const sequentialFill = missingPositions.some(([row, column]) => (
      usedTagIds.has(this.defaultId(row, column, columns, start))
    ));
    let nextAvailableTagId = start;
    const generatedTagId = (row, column) => {
      const preferred = this.defaultId(row, column, columns, start);
      if (!sequentialFill && !usedTagIds.has(preferred)) {
        usedTagIds.add(preferred);
        return preferred;
      }
      while (usedTagIds.has(nextAvailableTagId)) nextAvailableTagId += 1;
      const selected = nextAvailableTagId;
      usedTagIds.add(selected);
      nextAvailableTagId += 1;
      return selected;
    };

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
        const slotState = stateForWarehousePosition(warehouseStatus, rowNumber, column);
        const slotAge = warehouseStatus?.state_age_s?.[rowNumber - 1]?.[column - 1];
        const cell = row.insertCell();
        cell.dataset.position = key;
        cell.className = this.stateClass(slotState);
        cell.tabIndex = 0;
        cell.role = "button";
        cell.addEventListener("click", () => this.selectSlot(rowNumber, column));
        cell.addEventListener("keydown", event => {
          if ((event.key === "Enter" || event.key === " ") && event.target === cell) {
            event.preventDefault();
            this.selectSlot(rowNumber, column);
          }
        });
        const label = document.createElement("label");
        const inputId = `warehouseCell-${rowNumber}-${column}`;
        label.htmlFor = inputId;
        label.append(document.createTextNode(`H${rowNumber} · C${column}`));
        const stateContent = document.createElement("span");
        stateContent.className = "cell-state-content";
        const state = document.createElement("span");
        state.className = "cell-state";
        state.textContent = this.stateLabel(slotState);
        stateContent.append(state);
        this.updateStateDuration(stateContent, slotState, slotAge);
        label.append(stateContent);
        const input = document.createElement("input");
        input.id = inputId;
        input.type = "number";
        input.min = "0";
        input.max = String(family.maximum_id);
        input.dataset.warehouseCell = "";
        input.dataset.row = String(rowNumber);
        input.dataset.column = String(column);
        input.value = String(overrides[key] ?? generatedTagId(rowNumber, column));
        input.readOnly = this.readOnly;
        input.tabIndex = this.readOnly ? -1 : 0;
        input.setAttribute("aria-readonly", String(this.readOnly));
        input.setAttribute(
          "aria-label",
          `${this.text("row")} ${rowNumber}, ${this.text("column")} ${column}`,
        );
        input.addEventListener("focus", () => this.selectSlot(rowNumber, column));
        cell.append(label, input);
      }
    }
    this.grid.replaceChildren(table);
    this.count.textContent = this.text("positions", {count: rows * columns});
    this.syncSelectedCellFromHistorySlot();
  }

  async save(event) {
    event.preventDefault();
    if (this.readOnly) {
      this.notice.textContent = this.text("warehouseReadOnlyNotice");
      return;
    }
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
    const family = this.selectedFamily();
    const rows = this.numberValue(this.rows, this.text("warehouseRows"), 1, family.grid_limit);
    const columns = this.numberValue(
      this.columns, this.text("warehouseColumns"), 1, family.grid_limit,
    );
    const start = this.numberValue(this.start, this.text("warehouseStart"), 0, family.maximum_id);
    this.validateWarehouseRange(rows, columns, start, family);
    const inputs = [...this.grid.querySelectorAll("[data-warehouse-cell]")];
    if (inputs.length !== rows * columns) throw new Error(this.text("warehouseRegenerate"));
    const seen = new Set();
    const cells = inputs.map(input => {
      const tagId = Number(input.value);
      if (!Number.isInteger(tagId) || tagId < 0 || tagId > family.maximum_id) {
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
      name: this.name.value.trim(),
      family: family.name,
      rows,
      columns,
      start_tag_id: start,
      // Chỉ gửi ngoại lệ so với dãy mặc định để cấu hình TOML gọn và dễ đọc.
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

  validateWarehouseRange(rows, columns, start, family) {
    const positions = rows * columns;
    if (positions > family.grid_limit) {
      throw new Error(this.text("warehouseTooLarge", {
        count: this.formatNumber(positions),
        max: this.formatNumber(family.grid_limit),
      }));
    }
    if (start + positions - 1 > family.maximum_id) {
      throw new Error(this.text("warehouseIdRangeExceeded", {
        family: family.name,
        start: this.formatNumber(start),
        available: this.formatNumber(family.maximum_id - start + 1),
        count: this.formatNumber(positions),
      }));
    }
  }

  formatNumber(value) {
    return Number(value).toLocaleString();
  }

  defaultId(row, column, columns, start) {
    // Row-major: trái sang phải rồi từ hàng trên xuống hàng dưới.
    return start + (row - 1) * columns + column - 1;
  }

  stateClass(state) {
    return String(state || "UNKNOWN").toLowerCase().replaceAll("_", "-");
  }

  cameraHealthClass(status) {
    return `is-${String(status || "UNVERIFIED").toLowerCase()}`;
  }

  cameraReportClass(status, slotState) {
    if (slotState === "EMPTY" && status === "VISIBLE") return "is-confirms-empty";
    if (slotState === "OCCUPIED" && status === "MISSING") return "is-confirms-occupied";
    return this.cameraHealthClass(status);
  }

  cameraHealthLabel(status, slotState = "UNKNOWN") {
    if (slotState === "EMPTY" && status === "VISIBLE") return this.text("slotCameraReportsEmpty");
    if (slotState === "OCCUPIED" && status === "MISSING") return this.text("slotCameraReportsOccupied");
    return this.text({
      VISIBLE: "slotCameraVisible",
      MISSING: "slotCameraMissing",
      STALE: "slotCameraStale",
      UNAVAILABLE: "slotCameraUnavailable",
      UNVERIFIED: "slotCameraUnverified",
      DISABLED: "slotCameraUnavailable",
    }[status] || "slotCameraUnverified");
  }

  updateCameraHealth(cell, cameraHealth, slotState = "UNKNOWN") {
    const byId = new Map(cameraHealth.map(item => [item.camera_id, item]));
    cell.querySelectorAll(".slot-camera-badge").forEach(badge => {
      const health = byId.get(badge.dataset.cameraId);
      if (!health) return;
      badge.className = `slot-camera-badge ${this.cameraReportClass(health.status, slotState)}`;
      badge.title = `${health.label || health.camera_id}: ${this.cameraHealthLabel(health.status, slotState)}`;
    });
  }

  stateLabel(state) {
    return this.text({
      EMPTY: "empty",
      OCCUPIED: "occupied",
      FAULT: "fault",
      MISALIGNED: "misaligned",
      PENDING_VERIFICATION: "pendingVerification",
      EMPTY_CANDIDATE: "emptyCandidate",
      OCCUPIED_CANDIDATE: "occupiedCandidate",
      UNKNOWN: "unknown",
    }[state] || "unknown");
  }

  formatDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const remainingSeconds = total % 60;
    return [hours, minutes, remainingSeconds]
      .map(value => String(value).padStart(2, "0"))
      .join(":");
  }

  renderStateContent(cell, state, age) {
    const content = document.createElement("span");
    content.className = "warehouse-state-content";
    const label = document.createElement("span");
    label.className = "warehouse-state-label";
    label.textContent = this.stateLabel(state);
    content.append(label);
    this.updateStateDuration(content, state, age);
    cell.replaceChildren(content);
  }

  updateStateDuration(content, state, age) {
    if (!content) return;
    content.querySelector(".state-duration")?.remove();
    if (!["EMPTY", "OCCUPIED"].includes(state) || age == null || !Number.isFinite(Number(age))) return;
    const duration = this.formatDuration(age);
    const timer = document.createElement("span");
    timer.className = "state-duration";
    timer.dataset.ageBaseSeconds = String(Math.max(0, Number(age)));
    timer.dataset.ageSampledAt = String(Date.now());
    timer.dataset.durationLabelKey = state === "EMPTY" ? "emptyDuration" : "occupiedDuration";
    timer.textContent = duration;
    timer.title = this.text(timer.dataset.durationLabelKey, {duration});
    timer.setAttribute("aria-label", timer.title);
    content.append(timer);
  }

  /** Advance visible state timers locally without polling or rebuilding the grid. */
  tickDurations(now = Date.now()) {
    document.querySelectorAll(".state-duration[data-age-sampled-at]").forEach(timer => {
      const baseSeconds = Number(timer.dataset.ageBaseSeconds);
      const sampledAt = Number(timer.dataset.ageSampledAt);
      if (!Number.isFinite(baseSeconds) || !Number.isFinite(sampledAt)) return;
      const elapsedSeconds = Math.max(0, now - sampledAt) / 1000;
      const duration = this.formatDuration(baseSeconds + elapsedSeconds);
      if (timer.textContent !== duration) timer.textContent = duration;
      timer.title = this.text(timer.dataset.durationLabelKey || "emptyDuration", {duration});
      timer.setAttribute("aria-label", timer.title);
    });
  }

  renderHistorySlots() {
    const previous = this.historySlot.value;
    const slots = [...(this.getConfig().slots || [])]
      .filter(slot => slot.enabled !== false)
      .sort((left, right) => left.row - right.row || left.column - right.column);
    const options = slots.map(slot => {
      const option = document.createElement("option");
      option.value = slot.id;
      option.dataset.row = String(slot.row);
      option.dataset.column = String(slot.column);
      option.textContent = this.text("slotHistoryOption", {
        slot: slot.id,
        tag: slot.tag_id,
        row: slot.row,
        column: slot.column,
      });
      return option;
    });
    this.historySlot.replaceChildren(...options);
    if (slots.some(slot => slot.id === previous)) this.historySlot.value = previous;
    this.historySlot.disabled = !slots.length;
    this.historyRefresh.disabled = !slots.length;
    this.lastSelectedRuntimeState = null;
    if (!slots.length) {
      this.renderHistoryEmpty(this.text("slotHistoryNoSlots"));
      this.historyStorage.textContent = "";
      this.historyMore.hidden = true;
      this.renderCurrentSlotBadge();
      this.syncSelectedCellFromHistorySlot();
      return;
    }
    this.renderCurrentSlotBadge();
    this.loadSlotHistory();
    this.loadAdaptiveReferences();
    this.syncSelectedCellFromHistorySlot();
  }

  async loadAdaptiveReferences() {
    const slotId = this.historySlot.value;
    if (this.adaptiveReferencePanel.hidden || !slotId) return;
    const requestId = ++this.adaptiveReferenceRequest;
    this.adaptiveReferenceList.textContent = this.text("adaptiveReferenceLoading");
    try {
      const payload = await this.request(
        `/api/adaptive-references?slot_id=${encodeURIComponent(slotId)}`,
      );
      if (requestId !== this.adaptiveReferenceRequest) return;
      this.renderAdaptiveReferences(payload.references || []);
    } catch (error) {
      if (requestId === this.adaptiveReferenceRequest) {
        this.adaptiveReferenceList.textContent = error.message;
      }
    }
  }

  renderAdaptiveReferences(references) {
    if (!references.length) {
      this.adaptiveReferenceList.textContent = this.text("adaptiveReferenceEmpty");
      return;
    }
    const labels = new Map(
      (this.getConfig().cameras || []).map(camera => [camera.id, camera.label || camera.id]),
    );
    const cards = references.map(reference => {
      const card = document.createElement("article");
      card.className = "adaptive-reference-card";
      const title = document.createElement("h4");
      title.textContent = labels.get(reference.camera_id) || reference.camera_id;
      const meta = document.createElement("p");
      const updatedAt = reference.updated_at
        ? new Date(reference.updated_at * 1000).toLocaleString()
        : this.text("adaptiveReferenceNoTimestamp");
      meta.textContent = this.text("adaptiveReferenceMeta", {
        samples: reference.samples,
        threshold: Number(reference.similarity_threshold || 0.96).toFixed(2),
        time: updatedAt,
      });
      card.append(title, meta);
      const initialCount = Number(
        reference.initial_thumbnail_count ?? reference.thumbnail_count ?? 0,
      );
      const recentCount = Number(reference.recent_thumbnail_count ?? 0);
      if (!initialCount && !recentCount) {
        const unavailable = document.createElement("p");
        unavailable.className = "field-hint";
        unavailable.textContent = this.text("adaptiveReferenceLegacy");
        card.append(unavailable);
        return card;
      }
      const appendGallery = (headingKey, count, offset) => {
        if (!count) return;
        const heading = document.createElement("strong");
        heading.className = "adaptive-reference-gallery-heading";
        heading.textContent = this.text(headingKey, {count});
        const gallery = document.createElement("div");
        gallery.className = "adaptive-reference-gallery";
        for (let index = 0; index < count; index += 1) {
          const image = document.createElement("img");
          image.loading = "lazy";
          image.decoding = "async";
          image.src = `/api/adaptive-references/${encodeURIComponent(reference.reference_id)}/thumbnails/${offset + index}.jpg`;
          image.alt = this.text("adaptiveReferenceThumbnailAlt", {
            camera: title.textContent,
            index: offset + index + 1,
          });
          gallery.append(image);
        }
        card.append(heading, gallery);
      };
      appendGallery("adaptiveReferenceInitialSamples", initialCount, 0);
      appendGallery("adaptiveReferenceRecentSamples", recentCount, initialCount);
      return card;
    });
    this.adaptiveReferenceList.replaceChildren(...cards);
  }

  async loadSlotHistory({append = false} = {}) {
    const slotId = this.historySlot.value;
    if (!slotId || (append && this.historyLoading)) return;
    this.historyLoading = true;
    const requestId = ++this.historyRequest;
    const offset = append ? this.historyOffset : 0;
    this.historyRefresh.disabled = true;
    this.historyMore.disabled = true;
    if (!append) this.renderHistoryEmpty(this.text("slotHistoryLoading"));
    try {
      const state = this.historyState.value;
      const query = new URLSearchParams({limit: "20", offset: String(offset)});
      if (state) query.set("state", state);
      const dateRange = this.selectedHistoryDateRange();
      if (dateRange) {
        query.set("start_at", String(dateRange.startAt));
        query.set("end_at", String(dateRange.endAt));
      }
      const history = await this.request(
        `/api/v1/slots/${encodeURIComponent(slotId)}/history?${query}`,
      );
      if (requestId !== this.historyRequest || slotId !== this.historySlot.value) return;
      const cards = history.events.map(event => this.renderHistoryEvent(event));
      if (append) this.historyList.append(...cards);
      else if (cards.length) this.historyList.replaceChildren(...cards);
      else this.renderHistoryEmpty(this.text(
        dateRange ? "slotHistoryEmptyForDate" : "slotHistoryEmpty",
      ));
      this.historyOffset = offset + history.events.length;
      this.historyMore.hidden = !history.has_more;
      this.historyStorage.textContent = this.text("slotHistoryPolicy", {
        days: history.retention_days,
        used: this.formatBytes(history.storage_bytes),
        maximum: this.formatBytes(history.max_storage_bytes),
      });
    } catch (error) {
      if (requestId === this.historyRequest) this.renderHistoryEmpty(error.message);
    } finally {
      if (requestId === this.historyRequest) {
        this.historyLoading = false;
        this.historyRefresh.disabled = false;
        this.historyMore.disabled = false;
      }
    }
  }

  localDateValue(date) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  }

  selectedHistoryDateRange() {
    const parts = String(this.historyDate?.value || "").split("-").map(Number);
    if (parts.length !== 3 || parts.some(value => !Number.isInteger(value))) return null;
    const [year, month, day] = parts;
    const start = new Date(year, month - 1, day);
    if (
      start.getFullYear() !== year
      || start.getMonth() !== month - 1
      || start.getDate() !== day
    ) return null;
    const end = new Date(year, month - 1, day + 1);
    return {
      startAt: start.getTime() / 1000,
      endAt: end.getTime() / 1000,
    };
  }

  renderHistoryEvent(event) {
    const card = document.createElement("article");
    card.className = `slot-history-event ${this.stateClass(event.state)}`;
    const body = document.createElement("div");
    body.className = "slot-history-event-body";
    const heading = document.createElement("div");
    heading.className = "slot-history-event-heading";
    const badge = document.createElement("strong");
    badge.className = "slot-history-state";
    badge.textContent = this.stateLabel(event.state);
    const timestamp = document.createElement("time");
    const occurredAt = new Date(event.occurred_at * 1000);
    timestamp.dateTime = occurredAt.toISOString();
    timestamp.textContent = occurredAt.toLocaleString();
    heading.append(badge, timestamp);
    const meta = document.createElement("p");
    const cameraLabels = new Map(
      (this.getConfig().cameras || []).map(camera => [camera.id, camera.label || camera.id]),
    );
    meta.textContent = this.text("slotHistoryEventMeta", {
      tag: event.tag_id,
      camera: cameraLabels.get(event.camera_id) || event.camera_id || "-",
    });
    const reason = document.createElement("p");
    reason.className = "slot-history-reason";
    reason.textContent = this.text("slotHistoryReason", {
      reason: this.historyReasonLabel(event.reason),
    });
    body.append(heading, meta, reason);
    const diagnosticGrid = this.renderHistoryDiagnostics(event);
    if (diagnosticGrid) {
      const technicalDetails = document.createElement("details");
      technicalDetails.className = "slot-history-diagnostics";
      const summary = document.createElement("summary");
      summary.textContent = this.text("slotHistoryTechnicalDetails");
      technicalDetails.append(summary, diagnosticGrid);
      body.append(technicalDetails);
    }
    card.append(body);
    if (event.has_image) {
      const image = document.createElement("img");
      image.loading = "lazy";
      image.decoding = "async";
      image.src = `/api/slot-history/${event.id}/image.jpg`;
      const altText = this.text("slotHistoryImageAlt", {
        slot: this.historySlot.value,
        state: this.stateLabel(event.state),
        time: timestamp.textContent,
      });
      const zoomLabel = this.text("slotHistoryZoomImage", {description: altText});
      image.alt = altText;
      image.title = zoomLabel;
      image.tabIndex = 0;
      image.role = "button";
      image.setAttribute("aria-label", zoomLabel);
      image.style.cursor = "zoom-in";
      image.addEventListener("click", () => {
        this.openImageLightbox(image.src, altText, event);
      });
      image.addEventListener("keydown", event => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          this.openImageLightbox(image.src, altText, event);
        }
      });
      card.append(image);
    }
    return card;
  }

  openImageLightbox(src, caption = "", historyEvent = null) {
    let dialog = document.getElementById("imageLightboxDialog");
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.id = "imageLightboxDialog";
      dialog.className = "image-lightbox-dialog";
      dialog.innerHTML = `
        <div class="image-lightbox-container">
          <button type="button" class="image-lightbox-close" aria-label="Đóng" title="Đóng">&times;</button>
          <img class="image-lightbox-img" src="" alt="">
          <p class="image-lightbox-caption"></p>
          <section class="image-lightbox-diagnostics" hidden></section>
        </div>
      `;
      dialog.addEventListener("click", event => {
        if (
          event.target === dialog ||
          event.target.classList.contains("image-lightbox-close") ||
          event.target.closest(".image-lightbox-close")
        ) {
          dialog.close();
        }
      });
      document.body.append(dialog);
    }
    const img = dialog.querySelector(".image-lightbox-img");
    const p = dialog.querySelector(".image-lightbox-caption");
    const diagnostics = dialog.querySelector(".image-lightbox-diagnostics");
    const closeButton = dialog.querySelector(".image-lightbox-close");
    img.src = src;
    img.alt = caption;
    p.textContent = caption;
    const diagnosticGrid = historyEvent
      ? this.renderHistoryDiagnostics(historyEvent, {includeHeading: true})
      : null;
    diagnostics.replaceChildren(...(diagnosticGrid ? [diagnosticGrid] : []));
    diagnostics.hidden = !diagnosticGrid;
    closeButton.setAttribute("aria-label", this.text("slotHistoryCloseImage"));
    closeButton.title = this.text("slotHistoryCloseImage");
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
  }

  historyReasonLabel(reason) {
    const key = {
      tag_visible_confirmed: "slotHistoryReasonTagVisible",
      tag_visible_recovery: "slotHistoryReasonTagRecovered",
      tag_missing_confirmed: "slotHistoryReasonTagMissing",
      confirmed: "slotHistoryReasonConfirmed",
    }[reason];
    return key ? this.text(key) : (reason || this.text("noData"));
  }

  renderHistoryDiagnostics(event, {includeHeading = false} = {}) {
    const diagnostics = event?.diagnostics;
    if (!diagnostics || typeof diagnostics !== "object") return null;
    const decision = diagnostics.decision || {};
    const geometry = diagnostics.geometry || {};
    const rows = [];
    const add = (labelKey, value) => {
      if (value == null || value === "") return;
      rows.push([this.text(labelKey), String(value)]);
    };
    add("slotHistoryTechnicalReason", this.historyReasonLabel(decision.reason || event.reason));
    add("slotHistoryTechnicalMode", diagnostics.mode === "bit_match"
      ? this.text("slotHistoryModeBitMatch")
      : this.text("slotHistoryModeAprilTag"));
    if (diagnostics.matched_bits != null) {
      add("slotHistoryTechnicalMatchedBits", this.text("slotHistoryBitsValue", {
        value: diagnostics.matched_bits,
        total: diagnostics.total_bits,
        required: diagnostics.required_matched_bits,
      }));
    }
    if (diagnostics.readable_bits != null) {
      add("slotHistoryTechnicalReadableBits", `${diagnostics.readable_bits}/${diagnostics.total_bits}`);
    }
    add("slotHistoryTechnicalVisibility", this.historyPercent(diagnostics.visibility_percent));
    add("slotHistoryTechnicalMatch", this.historyPercent(diagnostics.match_percent));
    add("slotHistoryTechnicalContrast", this.historyPercent(diagnostics.contrast_percent));
    add("slotHistoryTechnicalSharpness", this.historyPercent(diagnostics.sharpness_percent));
    if (diagnostics.decision_margin != null) {
      add("slotHistoryTechnicalMargin", `${diagnostics.decision_margin} / ${diagnostics.minimum_decision_margin}`);
    }
    add("slotHistoryTechnicalGeometry", geometry.status);
    add("slotHistoryTechnicalCenterShift", this.historyPercent(geometry.center_shift_percent));
    if (geometry.rotation_delta_deg != null) {
      add("slotHistoryTechnicalRotation", `${geometry.rotation_delta_deg}°`);
    }
    add("slotHistoryTechnicalScale", this.historyPercent(geometry.scale_percent));
    add("slotHistoryTechnicalRoi", this.historyPercent(geometry.roi_coverage_percent));
    if (diagnostics.matcher_latency_ms != null) {
      add("slotHistoryTechnicalLatency", `${diagnostics.matcher_latency_ms} ms`);
    }
    add("slotHistoryTechnicalConfidence", this.historyPercent(decision.confidence_percent));
    if (event.state === "EMPTY" && decision.empty_confirm_frames != null) {
      add("slotHistoryTechnicalConfirmRule", this.text("slotHistoryEmptyRule", {
        frames: decision.empty_confirm_frames,
      }));
    } else if (event.state === "OCCUPIED" && decision.occupied_confirm_s != null) {
      add("slotHistoryTechnicalConfirmRule", this.text("slotHistoryOccupiedRule", {
        seconds: decision.occupied_confirm_s,
      }));
    }
    if (!rows.length) return null;
    const container = document.createElement("div");
    container.className = "slot-history-technical-panel";
    if (includeHeading) {
      const heading = document.createElement("h3");
      heading.textContent = this.text("slotHistoryTechnicalSnapshot");
      container.append(heading);
    }
    const grid = document.createElement("dl");
    grid.className = "slot-history-technical-grid";
    rows.forEach(([label, value]) => {
      const item = document.createElement("div");
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value;
      item.append(term, description);
      grid.append(item);
    });
    container.append(grid);
    return container;
  }

  historyPercent(value) {
    return value == null || !Number.isFinite(Number(value)) ? null : `${Number(value).toFixed(1)}%`;
  }

  renderHistoryEmpty(message) {
    const empty = document.createElement("p");
    empty.className = "slot-history-empty";
    empty.textContent = message;
    this.historyList.replaceChildren(empty);
  }

  formatBytes(value) {
    const bytes = Math.max(0, Number(value) || 0);
    if (bytes < 1024) return `${Math.round(bytes)} B`;
    const units = ["KB", "MB", "GB"];
    let amount = bytes / 1024;
    let unit = units[0];
    for (let index = 1; index < units.length && amount >= 1024; index += 1) {
      amount /= 1024;
      unit = units[index];
    }
    return `${amount.toFixed(amount >= 10 ? 1 : 2)} ${unit}`;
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

  selectSlot(row, column) {
    const targetOption = [...this.historySlot.options].find(
      option => Number(option.dataset.row) === row && Number(option.dataset.column) === column,
    );
    if (targetOption) {
      if (this.historySlot.value !== targetOption.value) {
        this.historySlot.value = targetOption.value;
        this.lastSelectedRuntimeState = null;
        this.renderCurrentSlotBadge();
        this.loadSlotHistory();
        this.loadAdaptiveReferences();
      }
    }
    this.highlightSelectedCell(row, column);
  }

  renderCurrentSlotBadge() {
    if (!this.currentBadge) return;
    const selected = this.historySlot.selectedOptions[0];
    if (selected && this.historySlot.options.length) {
      this.currentBadge.textContent = selected.textContent;
      this.currentBadge.hidden = false;
    } else {
      this.currentBadge.textContent = "";
      this.currentBadge.hidden = true;
    }
  }

  highlightSelectedCell(row, column) {
    this.grid.querySelectorAll("[data-position]").forEach(cell => {
      const isTarget = cell.dataset.position === `${row}:${column}`;
      cell.classList.toggle("is-selected", isTarget);
    });
  }

  syncSelectedCellFromHistorySlot() {
    const selected = this.historySlot.selectedOptions[0];
    if (selected?.dataset.row && selected?.dataset.column) {
      this.highlightSelectedCell(
        Number(selected.dataset.row),
        Number(selected.dataset.column),
      );
    } else {
      this.grid.querySelectorAll("[data-position].is-selected").forEach(cell => {
        cell.classList.remove("is-selected");
      });
    }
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

