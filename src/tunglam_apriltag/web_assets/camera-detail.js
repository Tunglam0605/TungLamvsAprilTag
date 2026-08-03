const FULL_FRAME = Object.freeze({x: 0, y: 0, width: 1, height: 1});

export class CameraDetail {
  constructor({
    getConfig,
    setConfig,
    getStatus,
    request,
    fetchImage,
    text,
    toast,
    streams,
    refreshStatus,
    navigate,
  }) {
    this.getConfig = getConfig;
    this.setConfig = setConfig;
    this.getStatus = getStatus;
    this.request = request;
    this.fetchImage = fetchImage;
    this.text = text;
    this.toast = toast;
    this.streams = streams;
    this.refreshStatus = refreshStatus;
    this.navigate = navigate;
    this.cameraId = null;
    this.mode = "idle";
    this.savedRoi = {...FULL_FRAME};
    this.draftRoi = {...FULL_FRAME};
    this.roiBeforeSelection = {...FULL_FRAME};
    this.firstPoint = null;
    this.previewRoi = null;
    this.canvas = null;
    this.sourceImage = null;
    this.snapshotUrl = null;
    this.wasStreamActive = false;
    this.showingDraft = false;
    this.debugData = null;
    this.debugLoading = false;
    this.debugRequestId = 0;
    this.debugEnabled = false;
    this.drawDetections = false;

    this.form = document.getElementById("cameraForm");
    this.previewPanel = document.getElementById("detailPreviewPanel");
    this.preview = document.getElementById("detailPreview");
    this.roiSettings = document.getElementById("roiSettings");
    this.setupButton = document.getElementById("roiSetup");
    this.finishButton = document.getElementById("roiFinish");
    this.resetButton = document.getElementById("roiReset");
    this.dirtyChip = document.getElementById("roiDirty");
    this.saveButton = document.getElementById("cameraSave");
    this.deleteButton = document.getElementById("deleteCamera");
    this.notice = document.getElementById("formNotice");
    this.debugPanel = document.getElementById("cameraDebugPanel");
    this.debugStatus = document.getElementById("cameraDebugStatus");
    this.debugContent = document.getElementById("cameraDebugContent");
    this.debugSetting = document.getElementById("debugSetting");
    this.debugToggle = document.getElementById("cameraDebugEnabled");
    this.overlaySetting = document.getElementById("detectionOverlaySetting");
    this.overlayToggle = document.getElementById("cameraDrawDetections");
    this.previewResizeObserver = new ResizeObserver(() => this.renderDetectionOverlay());
    this.previewResizeObserver.observe(this.preview);

    this.form.addEventListener("submit", event => this.save(event));
    this.deleteButton.addEventListener("click", () => this.delete());
    this.setupButton.addEventListener("click", () => this.beginSelection());
    this.finishButton.addEventListener("click", () => this.finishSelection());
    this.resetButton.addEventListener("click", () => this.resetFullFrame());
    this.overlayToggle.addEventListener("change", () => this.toggleDetectionOverlay());
    this.debugToggle.addEventListener("change", () => this.toggleDebug());
  }

  open(cameraId) {
    this.cleanupSelection();
    if (this.cameraId !== cameraId) this.suspendPreview();
    this.debugRequestId += 1;
    this.debugData = null;
    this.debugLoading = false;
    this.cameraId = cameraId;
    this.drawDetections = localStorage.getItem(this.overlayPreferenceKey()) === "true";
    this.overlayToggle.checked = this.drawDetections;
    this.debugEnabled = localStorage.getItem(this.debugPreferenceKey()) === "true";
    this.debugToggle.checked = this.debugEnabled;
    this.mode = "idle";
    this.showingDraft = false;
    this.wasStreamActive = false;
    const camera = this.getConfig().cameras.find(item => item.id === cameraId);
    const isCreating = !camera;
    const value = camera || {
      id: "",
      label: "",
      zone: "",
      source: "",
      width: 1920,
      height: 1080,
      fps: 15,
      enabled: true,
      tag_ids: [],
      discovery_mode: false,
      roi: FULL_FRAME,
    };
    this.savedRoi = this.cloneRoi(value.roi);
    this.draftRoi = this.cloneRoi(value.roi);
    this.fillForm(value);
    document.getElementById("detailTitle").textContent = isCreating
      ? this.text("newCameraTitle")
      : value.label;
    document.getElementById("cameraDetailLayout").classList.toggle(
      "creating-camera",
      isCreating,
    );
    this.previewPanel.hidden = isCreating;
    this.roiSettings.hidden = isCreating;
    this.overlaySetting.hidden = isCreating;
    this.deleteButton.hidden = isCreating;
    this.debugSetting.hidden = isCreating;
    this.debugPanel.hidden = isCreating || !this.debugEnabled;
    this.notice.textContent = "";
    if (!isCreating) {
      this.renderPreview();
      this.renderDebug();
      this.refreshDebug();
    }
    else {
      this.previewPanel.classList.remove("is-online");
      this.preview.replaceChildren();
    }
    this.updateControls();
  }

  updateRuntime() {
    if (!this.cameraId || this.mode === "selecting" || this.mode === "loading") return;
    if (!this.showingDraft) this.renderPreview();
    this.refreshDebug();
  }

  suspendPreview() {
    this.streams.suspend(this.preview);
  }

  applyLanguage() {
    this.updateControls();
    if (this.cameraId && !this.showingDraft && this.mode === "idle") this.renderPreview();
    if (this.cameraId) this.renderDebug();
  }

  renderPreview() {
    const camera = this.getConfig().cameras.find(item => item.id === this.cameraId);
    if (!camera) return;
    const runtime = this.getStatus().cameras.find(item => item.id === this.cameraId) || {
      ...camera,
      state: camera.enabled ? "starting" : "disabled",
      fps: 0,
      has_frame: false,
      detections: [],
    };
    this.previewPanel.classList.toggle("is-online", runtime.state === "online");
    this.streams.renderGrid(this.preview, [{...runtime, ...camera, fps: runtime.fps}], {
      detail: true,
    });
    this.renderDetectionOverlay();
  }

  toggleDetectionOverlay() {
    this.drawDetections = this.overlayToggle.checked;
    localStorage.setItem(this.overlayPreferenceKey(), String(this.drawDetections));
    this.renderDetectionOverlay();
  }

  toggleDebug() {
    this.debugEnabled = this.debugToggle.checked;
    localStorage.setItem(this.debugPreferenceKey(), String(this.debugEnabled));
    this.debugPanel.hidden = !this.debugEnabled;
    if (!this.debugEnabled) return;
    this.debugData = null;
    this.renderDebug();
    this.refreshDebug();
  }

  overlayPreferenceKey() {
    return `apriltag_draw_detections:${this.cameraId || "new"}`;
  }

  debugPreferenceKey() {
    return `apriltag_debug_enabled:${this.cameraId || "new"}`;
  }

  renderDetectionOverlay() {
    const frame = this.preview.querySelector(".camera-frame");
    if (!frame) return;
    frame.querySelectorAll(".detection-overlay").forEach(overlay => overlay.remove());
    if (!this.drawDetections || !this.debugData?.has_frame) return;
    const detections = this.debugData.detections || [];
    if (!detections.length) return;
    const image = frame.querySelector("img.preview");
    if (!image) return;
    if (!image.complete || !image.clientWidth || !image.clientHeight) {
      if (!image.dataset.overlayLoadListener) {
        image.dataset.overlayLoadListener = "true";
        image.addEventListener("load", () => {
          delete image.dataset.overlayLoadListener;
          this.renderDetectionOverlay();
        }, {once: true});
      }
      return;
    }
    const frameBounds = frame.getBoundingClientRect();
    const imageBounds = image.getBoundingClientRect();
    const width = this.debugData.frame_width;
    const height = this.debugData.frame_height;
    if (!width || !height) return;
    const namespace = "http://www.w3.org/2000/svg";
    const overlay = document.createElementNS(namespace, "svg");
    overlay.classList.add("detection-overlay");
    overlay.setAttribute("viewBox", `0 0 ${width} ${height}`);
    overlay.setAttribute("width", String(imageBounds.width));
    overlay.setAttribute("height", String(imageBounds.height));
    overlay.style.left = `${imageBounds.left - frameBounds.left}px`;
    overlay.style.top = `${imageBounds.top - frameBounds.top}px`;
    detections.forEach(detection => {
      if (!Array.isArray(detection.corners_px) || detection.corners_px.length !== 4) return;
      const polygon = document.createElementNS(namespace, "polygon");
      polygon.setAttribute("points", detection.corners_px.map(point => point.join(",")).join(" "));
      overlay.append(polygon);
      const text = document.createElementNS(namespace, "text");
      text.setAttribute("x", String(detection.corners_px[0][0]));
      text.setAttribute("y", String(Math.max(20, detection.corners_px[0][1] - 7)));
      text.textContent = `ID ${detection.id}`;
      overlay.append(text);
    });
    frame.append(overlay);
  }

  async refreshDebug() {
    if (!this.cameraId || this.debugPanel.hidden || this.debugLoading) return;
    const cameraId = this.cameraId;
    const requestId = ++this.debugRequestId;
    this.debugLoading = true;
    this.renderDebug();
    try {
      const debug = await this.request(`/api/cameras/${encodeURIComponent(cameraId)}/debug`);
      if (this.cameraId === cameraId && requestId === this.debugRequestId) {
        this.debugData = debug;
      }
    } catch (error) {
      if (this.cameraId === cameraId && requestId === this.debugRequestId) {
        this.debugData = {error: error.message};
      }
    } finally {
      if (this.cameraId === cameraId && requestId === this.debugRequestId) {
        this.debugLoading = false;
        this.renderDebug();
        this.renderDetectionOverlay();
      }
    }
  }

  renderDebug() {
    if (!this.debugPanel || this.debugPanel.hidden) return;
    this.debugContent.replaceChildren();
    if (this.debugLoading && !this.debugData) {
      this.renderDebugEmpty(this.text("cameraDebugLoading"));
      this.debugStatus.textContent = "";
      return;
    }
    if (this.debugData?.error) {
      this.renderDebugEmpty(this.text("cameraDebugLoadFailed"));
      this.debugStatus.textContent = "";
      return;
    }
    if (!this.debugData?.has_frame) {
      this.renderDebugEmpty(this.text("cameraDebugNoFrame"));
      this.debugStatus.textContent = "";
      return;
    }
    const detections = this.debugData.detections || [];
    this.debugStatus.textContent = `${this.text("cameraDebugFrame", {
      width: this.debugData.frame_width,
      height: this.debugData.frame_height,
    })} · ${this.text("cameraDebugDetectionCount", {count: detections.length})}`;
    if (!detections.length) {
      this.renderDebugEmpty(this.text("cameraDebugNoTags"));
      return;
    }
    const scroll = document.createElement("div");
    scroll.className = "camera-debug-table-scroll";
    const table = document.createElement("table");
    table.className = "camera-debug-table";
    const headers = [
      "cameraDebugId", "cameraDebugFamily", "cameraDebugEdge", "cameraDebugBounds",
      "cameraDebugArea", "cameraDebugCoverage", "cameraDebugCenter", "cameraDebugMargin",
      "cameraDebugHamming",
    ];
    const head = document.createElement("thead");
    const headerRow = document.createElement("tr");
    headers.forEach(key => {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = this.text(key);
      headerRow.append(cell);
    });
    head.append(headerRow);
    const body = document.createElement("tbody");
    detections.forEach(detection => {
      const row = document.createElement("tr");
      const values = [
        detection.id,
        detection.family,
        `${detection.edge_px} px`,
        `${detection.width_px} × ${detection.height_px} px`,
        `${detection.area_px2} px²`,
        `${detection.coverage_pct}%`,
        `${detection.center_x_px}, ${detection.center_y_px}`,
        detection.margin,
        detection.hamming,
      ];
      values.forEach(value => {
        const cell = document.createElement("td");
        cell.textContent = String(value);
        row.append(cell);
      });
      body.append(row);
    });
    table.append(head, body);
    scroll.append(table);
    this.debugContent.append(scroll);
  }

  renderDebugEmpty(message) {
    const empty = document.createElement("p");
    empty.className = "camera-debug-empty";
    empty.textContent = message;
    this.debugContent.append(empty);
  }

  fillForm(camera) {
    document.getElementById("cameraId").value = camera.id;
    document.getElementById("cameraLabel").value = camera.label;
    document.getElementById("cameraZone").value = camera.zone;
    document.getElementById("cameraSource").value = camera.source;
    document.getElementById("cameraProfile").value = `${camera.width}x${camera.height}`;
    document.getElementById("cameraFps").value = String(camera.fps);
    document.getElementById("cameraEnabled").checked = camera.enabled;
  }

  async save(event) {
    event.preventDefault();
    if (this.mode !== "idle") return;
    this.mode = "saving";
    this.notice.textContent = "";
    this.updateControls();
    try {
      const item = this.cameraFromForm();
      const config = this.getConfig();
      const cameras = this.cameraId
        ? config.cameras.map(camera => camera.id === this.cameraId ? item : camera)
        : [...config.cameras, item];
      const resumeStream = this.wasStreamActive || this.streams.isActive(this.preview, item.id);
      const savedConfig = await this.request("/api/config", {
        method: "POST",
        body: JSON.stringify({cameras}),
      });
      this.setConfig(savedConfig);
      this.cameraId = item.id;
      const saved = savedConfig.cameras.find(camera => camera.id === item.id);
      this.savedRoi = this.cloneRoi(saved.roi);
      this.draftRoi = this.cloneRoi(saved.roi);
      this.showingDraft = false;
      this.wasStreamActive = false;
      this.streams.reload(this.preview, item.id);
      if (resumeStream) this.streams.setActive(this.preview, item.id, true);
      await this.refreshStatus();
      this.toast(this.text("cameraSaved"));
      this.mode = "idle";
      this.navigate(`camera/${encodeURIComponent(item.id)}`, {replace: true});
    } catch (error) {
      this.mode = "idle";
      this.notice.textContent = error.message;
      this.updateControls();
    }
  }

  async delete() {
    if (!this.cameraId || !confirm(this.text("confirmDelete"))) return;
    this.deleteButton.disabled = true;
    this.notice.textContent = "";
    try {
      const config = this.getConfig();
      const saved = await this.request("/api/config", {
        method: "POST",
        body: JSON.stringify({
          cameras: config.cameras.filter(camera => camera.id !== this.cameraId),
        }),
      });
      this.streams.setActive(this.preview, this.cameraId, false);
      this.setConfig(saved);
      this.toast(this.text("cameraDeleted"));
      this.navigate("cameras");
    } catch (error) {
      this.notice.textContent = error.message;
    } finally {
      this.deleteButton.disabled = false;
    }
  }

  cameraFromForm() {
    const config = this.getConfig();
    const previous = config.cameras.find(camera => camera.id === this.cameraId);
    const label = document.getElementById("cameraLabel").value.trim();
    const [width, height] = document.getElementById("cameraProfile").value
      .split("x")
      .map(Number);
    const id = previous?.id || this.uniqueCameraId(label);
    return {
      id,
      label,
      zone: document.getElementById("cameraZone").value.trim(),
      source: document.getElementById("cameraSource").value.trim(),
      width,
      height,
      fps: Number(document.getElementById("cameraFps").value),
      enabled: document.getElementById("cameraEnabled").checked,
      // Retain legacy configuration data without using it as a detection
      // filter. Slot views and ROIs are the authoritative assignment model.
      tag_ids: previous?.tag_ids || [],
      discovery_mode: previous?.discovery_mode || false,
      // A warehouse has one printed tag family. Prefer its selected family so
      // newly added cameras and edits stay aligned with the warehouse default.
      family: config.warehouse?.family || previous?.family || "tagStandard41h12",
      threads: previous?.threads || 1,
      quad_decimate: previous?.quad_decimate || 1,
      refine_edges: previous?.refine_edges || false,
      minimum_decision_margin: previous?.minimum_decision_margin ?? 35,
      roi: this.cloneRoi(this.draftRoi),
    };
  }

  uniqueCameraId(label) {
    let base = label
      .replaceAll("Đ", "D")
      .replaceAll("đ", "d")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 32);
    if (!base) base = "camera";
    const ids = new Set(this.getConfig().cameras.map(camera => camera.id));
    let candidate = base;
    let suffix = 2;
    while (ids.has(candidate)) {
      candidate = `${base.slice(0, 35)}-${suffix}`;
      suffix += 1;
    }
    return candidate;
  }

  async beginSelection() {
    if (!this.cameraId || this.mode !== "idle") return;
    this.mode = "loading";
    this.notice.textContent = this.text("roiLoading");
    this.updateControls();
    try {
      const blob = await this.fetchImage(
        `/api/cameras/${encodeURIComponent(this.cameraId)}/snapshot.jpg?ts=${Date.now()}`,
      );
      this.releaseSnapshot();
      this.snapshotUrl = URL.createObjectURL(blob);
      const image = await this.loadImage(this.snapshotUrl);
      this.wasStreamActive = this.wasStreamActive
        || this.streams.isActive(this.preview, this.cameraId);
      this.streams.setActive(this.preview, this.cameraId, false);
      this.roiBeforeSelection = this.cloneRoi(this.draftRoi);
      this.firstPoint = null;
      this.previewRoi = null;
      this.sourceImage = image;
      this.mode = "selecting";
      this.showingDraft = false;
      this.installCanvas();
      this.notice.textContent = "";
      this.updateControls();
    } catch (_error) {
      this.mode = "idle";
      this.notice.textContent = this.text("roiSnapshotFailed");
      this.updateControls();
    }
  }

  installCanvas() {
    const frame = this.preview.querySelector(".camera-frame");
    if (!frame || !this.sourceImage) return;
    frame.replaceChildren();
    frame.dataset.mode = "roi";
    const canvas = document.createElement("canvas");
    canvas.className = "roi-canvas";
    canvas.width = this.sourceImage.naturalWidth;
    canvas.height = this.sourceImage.naturalHeight;
    canvas.setAttribute("aria-label", this.text("roiSelecting"));
    const label = document.createElement("span");
    label.className = "selection-label";
    label.textContent = this.text("roiFirstPoint");
    frame.append(canvas, label);
    this.canvas = canvas;
    this.paintCanvas();

    canvas.addEventListener("pointermove", event => {
      if (!this.firstPoint) return;
      const roi = this.roiFromPoints(this.firstPoint, this.canvasPoint(event));
      this.previewRoi = {
        x: roi.x,
        y: roi.y,
        width: Math.max(roi.width, .001),
        height: Math.max(roi.height, .001),
      };
      this.paintCanvas();
    });
    canvas.addEventListener("pointerdown", event => this.selectPoint(event));
  }

  selectPoint(event) {
    if (event.button !== 0 || this.mode !== "selecting") return;
    event.preventDefault();
    const point = this.canvasPoint(event);
    const label = this.preview.querySelector(".selection-label");
    if (!this.firstPoint) {
      this.firstPoint = point;
      this.previewRoi = {x: point.x, y: point.y, width: .001, height: .001};
      if (label) label.textContent = this.text("roiSecondPoint");
      this.paintCanvas();
      return;
    }
    const roi = this.roiFromPoints(this.firstPoint, point);
    if (roi.width < .015 || roi.height < .015) {
      this.notice.textContent = this.text("roiTooSmall");
      return;
    }
    this.draftRoi = roi;
    this.firstPoint = null;
    this.previewRoi = null;
    this.notice.textContent = "";
    if (label) label.textContent = this.text("roiFirstPoint");
    this.paintCanvas();
    this.updateControls();
  }

  finishSelection() {
    if (this.mode !== "selecting") return;
    if (this.firstPoint) this.draftRoi = this.cloneRoi(this.roiBeforeSelection);
    this.firstPoint = null;
    this.previewRoi = null;
    this.mode = "idle";
    if (this.isDirty()) {
      this.renderDraftPreview();
      this.showingDraft = true;
      this.notice.textContent = "";
      this.toast(this.text("roiSavedRequired"));
    } else {
      this.showingDraft = false;
      if (this.wasStreamActive) this.streams.setActive(this.preview, this.cameraId, true);
      this.renderPreview();
    }
    this.cleanupSelection();
    this.updateControls();
  }

  resetFullFrame() {
    if (this.mode !== "selecting") return;
    this.firstPoint = null;
    this.previewRoi = null;
    this.draftRoi = {...FULL_FRAME};
    const label = this.preview.querySelector(".selection-label");
    if (label) label.textContent = this.text("roiFirstPoint");
    this.paintCanvas();
    this.updateControls();
  }

  renderDraftPreview() {
    if (!this.sourceImage) return;
    const source = this.sourceImage;
    const roi = this.draftRoi;
    const left = Math.round(roi.x * source.naturalWidth);
    const top = Math.round(roi.y * source.naturalHeight);
    const width = Math.max(1, Math.round(roi.width * source.naturalWidth));
    const height = Math.max(1, Math.round(roi.height * source.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    canvas.getContext("2d").drawImage(
      source,
      left,
      top,
      width,
      height,
      0,
      0,
      width,
      height,
    );
    const frame = this.preview.querySelector(".camera-frame");
    if (!frame) return;
    const image = document.createElement("img");
    image.className = "preview";
    image.alt = this.text("roiDraft");
    image.src = canvas.toDataURL("image/jpeg", .9);
    const label = document.createElement("span");
    label.className = "selection-label draft-label";
    label.textContent = this.text("roiDraft");
    frame.dataset.mode = "draft";
    frame.replaceChildren(image, label);
  }

  paintCanvas() {
    if (!this.canvas || !this.sourceImage) return;
    const context = this.canvas.getContext("2d");
    const width = this.canvas.width;
    const height = this.canvas.height;
    const roi = this.previewRoi || this.draftRoi;
    const left = Math.round(roi.x * width);
    const top = Math.round(roi.y * height);
    const roiWidth = Math.max(1, Math.round(roi.width * width));
    const roiHeight = Math.max(1, Math.round(roi.height * height));
    context.clearRect(0, 0, width, height);
    context.drawImage(this.sourceImage, 0, 0, width, height);
    context.fillStyle = "rgba(2,6,23,.5)";
    context.fillRect(0, 0, width, top);
    context.fillRect(0, top, left, height - top);
    context.fillRect(left + roiWidth, top, width - left - roiWidth, height - top);
    context.fillRect(left, top + roiHeight, roiWidth, height - top - roiHeight);
    context.strokeStyle = "#34d399";
    context.lineWidth = Math.max(3, Math.round(width / 700));
    context.strokeRect(left, top, roiWidth, roiHeight);
  }

  updateControls() {
    const selecting = this.mode === "selecting";
    const busy = this.mode === "loading" || this.mode === "saving";
    this.setupButton.hidden = selecting;
    this.finishButton.hidden = !selecting;
    this.resetButton.hidden = !selecting;
    this.dirtyChip.hidden = !this.isDirty();
    this.setupButton.disabled = busy;
    this.finishButton.disabled = busy;
    this.resetButton.disabled = busy;
    this.saveButton.disabled = busy || selecting;
    this.saveButton.textContent = this.mode === "saving"
      ? this.text("saving")
      : this.cameraId ? this.text("saveConfiguration") : this.text("createAndConnect");
  }

  isDirty() {
    return this.roiSignature(this.savedRoi) !== this.roiSignature(this.draftRoi);
  }

  cloneRoi(roi = FULL_FRAME) {
    return {
      x: Number(roi.x ?? 0),
      y: Number(roi.y ?? 0),
      width: Number(roi.width ?? 1),
      height: Number(roi.height ?? 1),
    };
  }

  roiSignature(roi) {
    return [roi.x, roi.y, roi.width, roi.height]
      .map(value => Number(value).toFixed(5))
      .join("|");
  }

  roiFromPoints(first, second) {
    return {
      x: Math.min(first.x, second.x),
      y: Math.min(first.y, second.y),
      width: Math.abs(first.x - second.x),
      height: Math.abs(first.y - second.y),
    };
  }

  canvasPoint(event) {
    const bounds = this.canvas.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
      y: Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height)),
    };
  }

  loadImage(source) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      image.addEventListener("load", () => resolve(image), {once: true});
      image.addEventListener("error", reject, {once: true});
      image.src = source;
    });
  }

  cleanupSelection() {
    this.canvas = null;
    this.sourceImage = null;
    this.firstPoint = null;
    this.previewRoi = null;
    this.releaseSnapshot();
  }

  releaseSnapshot() {
    if (this.snapshotUrl) URL.revokeObjectURL(this.snapshotUrl);
    this.snapshotUrl = null;
  }
}
