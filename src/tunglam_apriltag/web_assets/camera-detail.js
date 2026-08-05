import {renderDetectionOverlay} from "./detection-overlay.js";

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
    this.customProfileToggle = document.getElementById("cameraCustomProfile");
    this.profileSettings = document.getElementById("cameraProfileSettings");
    this.automaticPerformanceToggle = document.getElementById("cameraAutomaticPerformance");
    this.automaticPerformanceSettings = document.getElementById(
      "cameraAutomaticPerformanceSettings",
    );
    this.performanceSettings = document.getElementById("cameraPerformanceSettings");
    this.previewResizeObserver = new ResizeObserver(() => this.renderDetectionOverlay());
    this.previewResizeObserver.observe(this.preview);

    this.form.addEventListener("submit", event => this.save(event));
    this.deleteButton.addEventListener("click", () => this.delete());
    this.setupButton.addEventListener("click", () => this.beginSelection());
    this.finishButton.addEventListener("click", () => this.finishSelection());
    this.resetButton.addEventListener("click", () => this.resetFullFrame());
    this.overlayToggle.addEventListener("change", () => this.toggleDetectionOverlay());
    this.debugToggle.addEventListener("change", () => this.toggleDebug());
    this.customProfileToggle.addEventListener("change", () => this.toggleProfileSettings());
    this.automaticPerformanceToggle.addEventListener(
      "change",
      () => this.togglePerformanceSettings(),
    );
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
      resolution_mode: "auto",
      width: 3840,
      height: 2160,
      fps: 15,
      enabled: true,
      performance_mode: "auto",
      detector_max_width: 1280,
      minimum_working_tag_edge_px: 14,
      threads: 1,
      quad_decimate: 1,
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

  pausePreview() {
    this.streams.pause(this.preview);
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
    renderDetectionOverlay(frame, this.drawDetections ? this.debugData : null);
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
    this.renderAdaptiveMetrics();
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
    const runtime = (this.getStatus().cameras || []).find(camera => camera.id === this.cameraId);
    const quadDecimate = Math.max(1, Number(runtime?.effective_quad_decimate || 1));
    const scroll = document.createElement("div");
    scroll.className = "camera-debug-table-scroll";
    const table = document.createElement("table");
    table.className = "camera-debug-table";
    const headers = [
      "cameraDebugId", "cameraDebugFamily", "cameraDebugSourceEdge", "cameraDebugDetectorEdge", "cameraDebugBounds",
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
        `${(Number(detection.edge_px) / quadDecimate).toFixed(1)} px`,
        `${detection.width_px} × ${detection.height_px} px`,
        `${detection.area_px2} px²`,
        `${detection.coverage_pct}%`,
        `${detection.center_x_px}, ${detection.center_y_px}`,
        detection.margin,
        detection.hamming,
      ];
      values.forEach((value, index) => {
        const cell = document.createElement("td");
        if (index === values.length - 1) {
          const hamming = this.hammingStatus(detection.hamming);
          cell.className = `camera-debug-hamming ${hamming.className}`;
          cell.textContent = hamming.label;
          cell.title = hamming.description;
          cell.setAttribute("aria-label", hamming.description);
        } else {
          cell.textContent = String(value);
          if (index === 3) {
            cell.title = this.text("cameraDebugDetectorEdgeHint", {
              decimate: quadDecimate.toFixed(1),
            });
          }
        }
        row.append(cell);
      });
      body.append(row);
    });
    table.append(head, body);
    scroll.append(table);
    this.debugContent.append(scroll);
  }

  renderAdaptiveMetrics() {
    const runtime = (this.getStatus().cameras || []).find(camera => camera.id === this.cameraId);
    if (!runtime) return;
    const detectorWidth = Number(runtime.effective_detector_width || 0);
    const detectorHeight = Number(runtime.effective_detector_height || 0);
    const detectorResolution = detectorWidth && detectorHeight
      ? `${detectorWidth} × ${detectorHeight}`
      : this.runtimeResolution(runtime.working_resolution);
    const sourceWidth = Number(runtime.source_width || 0);
    const sourceHeight = Number(runtime.source_height || 0);
    const sourceResolution = sourceWidth && sourceHeight
      ? `${sourceWidth} × ${sourceHeight}`
      : this.runtimeResolution(runtime.source_resolution);
    const decodeBackendValue = runtime.decode_backend ?? runtime.hardware_decode_backend;
    const decodeBackend = this.decodeBackendLabel(decodeBackendValue);
    const decodeFallbackReason = (
      runtime.decode_fallback_reason ?? runtime.hardware_decode_fallback_reason
    );
    const detectorBackend = {
      cpp: "C++",
      "python-ctypes": "Python/ctypes",
    }[runtime.detector_backend] || runtime.detector_backend;
    const effectiveThreads = (
      runtime.effective_detector_threads ?? runtime.effective_threads
    );
    const effectiveDecimate = (
      runtime.effective_quad_decimate ?? runtime.quad_decimate_effective
    );
    const entries = [
      ["runtimePerformanceMode", this.performanceModeLabel(runtime.performance_mode)],
      ["runtimeAdaptiveState", this.adaptiveStateLabel(runtime.adaptive_state)],
      ["runtimeDecodeBackend", decodeBackend],
      ["runtimeDetectorBackend", detectorBackend],
      ["runtimeDetectorResolution", detectorResolution],
      ["runtimeSourceResolution", sourceResolution],
      [
        "runtimeDetectorThreads",
        Number(effectiveThreads) > 0
          ? this.text("runtimeDetectorThreadValue", {count: effectiveThreads})
          : null,
      ],
      [
        "runtimeDetectorDecimate",
        Number(effectiveDecimate) > 0
          ? this.text("runtimeDetectorDecimateValue", {
            value: Number(effectiveDecimate).toFixed(1),
          })
          : null,
      ],
    ].filter(([, value]) => value !== null && value !== undefined && value !== "");
    if (!entries.length && !decodeFallbackReason) return;

    const metrics = document.createElement("dl");
    metrics.className = "camera-runtime-metrics";
    metrics.setAttribute("aria-label", this.text("runtimeMetricsLabel"));
    entries.forEach(([labelKey, value]) => {
      const item = document.createElement("div");
      const label = document.createElement("dt");
      const output = document.createElement("dd");
      label.textContent = this.text(labelKey);
      output.textContent = String(value);
      item.append(label, output);
      metrics.append(item);
    });
    this.debugContent.append(metrics);

    if (decodeFallbackReason) {
      const fallback = document.createElement("p");
      fallback.className = "camera-decode-fallback";
      fallback.textContent = this.text("runtimeDecodeFallback", {
        reason: decodeFallbackReason,
      });
      this.debugContent.append(fallback);
    }

    if (runtime.adaptive_reason) {
      const reason = document.createElement("p");
      reason.className = "camera-adaptive-reason";
      reason.textContent = this.text("runtimeAdaptiveReason", {
        reason: this.adaptiveReasonLabel(runtime.adaptive_reason),
      });
      this.debugContent.append(reason);
    }
  }

  runtimeResolution(value) {
    if (Array.isArray(value) && value.length >= 2) return `${value[0]} × ${value[1]}`;
    if (value && typeof value === "object") {
      const width = value.width ?? value[0];
      const height = value.height ?? value[1];
      if (Number(width) > 0 && Number(height) > 0) return `${width} × ${height}`;
    }
    if (typeof value !== "string") return null;
    return value.replace(/^(\d+)\s*x\s*(\d+)$/i, "$1 × $2");
  }

  decodeBackendLabel(backend) {
    if (backend === null || backend === undefined || backend === "") return null;
    const normalized = String(backend).trim().toLowerCase();
    if (normalized === "software") return this.text("decodeBackendSoftware");
    return this.text("decodeBackendHardware", {
      backend: String(backend).trim().toUpperCase(),
    });
  }

  performanceModeLabel(mode) {
    if (mode === "auto") return this.text("performanceModeAuto");
    if (mode === "manual") return this.text("performanceModeManual");
    return mode;
  }

  adaptiveStateLabel(state) {
    const key = {
      warming: "adaptiveStateWarming",
      balanced: "adaptiveStateBalanced",
      cpu_limited: "adaptiveStateCpuLimited",
      quality_limited: "adaptiveStateQualityLimited",
      manual: "adaptiveStateManual",
    }[state];
    return key ? this.text(key) : state;
  }

  adaptiveReasonLabel(reason) {
    const key = {
      manual_override: "adaptiveReasonManualOverride",
      minimum_tag_edge: "adaptiveReasonMinimumTagEdge",
      collecting_runtime_evidence: "adaptiveReasonCollectingEvidence",
      detector_latency_above_budget: "adaptiveReasonLatencyAboveBudget",
      within_latency_budget: "adaptiveReasonWithinBudget",
    }[reason];
    return key ? this.text(key) : reason;
  }

  hammingStatus(value) {
    const hamming = Number(value) || 0;
    if (hamming === 0) {
      return {
        className: "is-clean",
        label: this.text("cameraDebugHammingClean", {count: hamming}),
        description: this.text("cameraDebugHammingCleanHint"),
      };
    }
    if (hamming === 1) {
      return {
        className: "is-corrected",
        label: this.text("cameraDebugHammingCorrected", {count: hamming}),
        description: this.text("cameraDebugHammingCorrectedHint"),
      };
    }
    return {
      className: "is-warning",
      label: this.text("cameraDebugHammingWarning", {count: hamming}),
      description: this.text("cameraDebugHammingWarningHint", {count: hamming}),
    };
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
    this.customProfileToggle.checked = camera.resolution_mode === "manual";
    document.getElementById("cameraProfile").value = `${camera.width}x${camera.height}`;
    this.toggleProfileSettings();
    document.getElementById("cameraFps").value = String(camera.fps);
    this.automaticPerformanceToggle.checked = camera.performance_mode !== "manual";
    document.getElementById("cameraDetectorMaxWidth").value = String(
      camera.detector_initial_width ?? camera.detector_max_width ?? 1280,
    );
    document.getElementById("cameraMinimumTagEdge").value = String(
      camera.minimum_working_tag_edge_px ?? 14,
    );
    document.getElementById("cameraDetectorThreads").value = String(camera.threads || 1);
    document.getElementById("cameraQuadDecimate").value = String(camera.quad_decimate || 1);
    this.togglePerformanceSettings();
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

  toggleProfileSettings() {
    const custom = this.customProfileToggle.checked;
    this.profileSettings.hidden = !custom;
    this.customProfileToggle.setAttribute("aria-expanded", String(custom));
  }

  togglePerformanceSettings() {
    const automatic = this.automaticPerformanceToggle.checked;
    this.automaticPerformanceSettings.hidden = !automatic;
    this.performanceSettings.hidden = automatic;
    this.automaticPerformanceToggle.setAttribute("aria-expanded", String(!automatic));
  }

  cameraFromForm() {
    const config = this.getConfig();
    const previous = config.cameras.find(camera => camera.id === this.cameraId);
    const label = document.getElementById("cameraLabel").value.trim();
    const resolutionMode = this.customProfileToggle.checked ? "manual" : "auto";
    const [width, height] = resolutionMode === "manual"
      ? document.getElementById("cameraProfile").value.split("x").map(Number)
      : [3840, 2160];
    const id = previous?.id || this.uniqueCameraId(label);
    const automaticPerformance = this.automaticPerformanceToggle.checked;
    return {
      id,
      label,
      zone: document.getElementById("cameraZone").value.trim(),
      source: document.getElementById("cameraSource").value.trim(),
      resolution_mode: resolutionMode,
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
      performance_mode: automaticPerformance ? "auto" : "manual",
      detector_max_width: Number(
        document.getElementById("cameraDetectorMaxWidth").value,
      ),
      minimum_working_tag_edge_px: Number(
        document.getElementById("cameraMinimumTagEdge").value,
      ),
      threads: Number(document.getElementById("cameraDetectorThreads").value),
      quad_decimate: Number(document.getElementById("cameraQuadDecimate").value),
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
