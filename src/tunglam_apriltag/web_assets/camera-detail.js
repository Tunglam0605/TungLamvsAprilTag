import {CAMERA_SCAN_TIMEOUT_MS} from "./api.js";
import {renderDetectionOverlay} from "./detection-overlay.js";
import {mergeRoiAssignments} from "./roi-assignments.js";
import {
  clampRoi,
  isConvexQuad,
  moveQuadCorner,
  normalizedCanvasPoint,
  orderQuadCorners,
  polygonArea,
  resizeRoiFromHandle,
  roiFromCorners,
  translateRoi,
} from "./roi-geometry.js";

/**
 * Trang tạo/sửa camera, theo dõi debug detector và biên tập nhiều vùng ROI.
 *
 * ROI được lưu theo tọa độ chuẩn hóa 0..1 nên không phụ thuộc độ phân giải
 * snapshot. `savedRois` là dữ liệu từ server, còn `draftRois` là bản người dùng
 * đang chỉnh; chỉ khi lưu form bản nháp mới trở thành cấu hình detector.
 */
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
    confirmAction,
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
    this.confirmAction = confirmAction;
    this.streams = streams;
    this.refreshStatus = refreshStatus;
    this.navigate = navigate;
    this.cameraId = null;
    this.mode = "idle";
    this.savedRois = [this.cloneRoi()];
    this.draftRois = [this.cloneRoi()];
    this.savedRoiAssignments = [""];
    this.draftRoiAssignments = [""];
    this.draftScanDetections = [null];
    this.removedRoiSlotIds = new Set();
    this.removedRoiSlotIdsBeforeSelection = new Set();
    this.roiBeforeSelection = [this.cloneRoi()];
    this.assignmentsBeforeSelection = [""];
    this.scanDetectionsBeforeSelection = [null];
    this.cornerPoints = [];
    this.previewPoint = null;
    this.roiAdjustment = null;
    this.canvas = null;
    this.sourceImage = null;
    this.snapshotUrl = null;
    this.wasStreamActive = false;
    this.showingDraft = false;
    this.scanning = false;
    this.pendingScanDetections = [];
    this.lastScanSummary = null;
    this.selectedRoiIndex = null;
    this.hoverRoiIndex = null;
    this.debugData = null;
    this.debugLoading = false;
    this.debugRequestId = 0;
    this.debugRefreshIntervalMs = 1000;
    this.nextDebugRefreshAt = 0;
    this.debugRefreshTimer = null;
    this.debugEnabled = false;
    this.drawDetections = false;
    this.preferenceSaveChain = Promise.resolve();
    this.lifecycleEpoch = 0;
    // Debug được làm mới liên tục; giữ lựa chọn mở/đóng của người dùng qua mỗi lần render.
    this.openMatcherDetails = new Set();
    this.openRelocationHistory = new Set();
    this.relocationHistoryCache = new Map();
    this.relocationHistoryLoading = new Set();
    this.relocationHistoryVersion = null;

    this.form = document.getElementById("cameraForm");
    this.previewPanel = document.getElementById("detailPreviewPanel");
    this.preview = document.getElementById("detailPreview");
    this.roiSettings = document.getElementById("roiSettings");
    this.setupButton = document.getElementById("roiSetup");
    this.finishButton = document.getElementById("roiFinish");
    this.resetButton = document.getElementById("roiReset");
    this.scanButton = document.getElementById("roiScan");
    this.refreshSnapshotButton = document.getElementById("roiRefreshSnapshot");
    this.scanSelectedButton = document.getElementById("roiScanSelected");
    this.manualReferenceButton = document.getElementById("roiManualReference");
    this.deleteRoiButton = document.getElementById("roiDelete");
    this.assignmentEditor = document.getElementById("roiAssignmentEditor");
    this.assignmentSelect = document.getElementById("roiSlotAssignment");
    this.assignmentHint = document.getElementById("roiAssignmentHint");
    this.roiReview = document.getElementById("roiReview");
    this.roiReviewSummary = document.getElementById("roiReviewSummary");
    this.roiReviewList = document.getElementById("roiReviewList");
    this.nextRoiIssueButton = document.getElementById("roiNextIssue");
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
    this.setupModeToggle = document.getElementById("cameraAutomaticSetup");
    this.manualSettings = document.getElementById("cameraManualSettings");
    this.previewResizeObserver = new ResizeObserver(() => this.renderDetectionOverlay());
    this.previewResizeObserver.observe(this.preview);

    this.form.addEventListener("submit", event => this.save(event));
    this.deleteButton.addEventListener("click", () => this.delete());
    this.setupButton.addEventListener("click", () => this.beginSelection());
    this.finishButton.addEventListener("click", () => this.finishSelection());
    this.resetButton.addEventListener("click", () => this.resetFullFrame());
    this.scanButton.addEventListener("click", () => this.scanForTags());
    this.refreshSnapshotButton.addEventListener("click", () => this.refreshSelectionSnapshot());
    this.scanSelectedButton.addEventListener("click", () => this.scanSelectedRoi());
    this.manualReferenceButton.addEventListener("click", () => this.createManualReference());
    this.deleteRoiButton.addEventListener("click", () => this.deleteSelectedRoi());
    this.assignmentSelect.addEventListener("change", () => this.assignSelectedRoi());
    this.nextRoiIssueButton.addEventListener("click", () => this.selectNextRoiIssue());
    this.overlayToggle.addEventListener("change", () => this.toggleDetectionOverlay());
    this.debugToggle.addEventListener("change", () => this.toggleDebug());
    this.setupModeToggle.addEventListener("change", () => this.toggleSetupSettings());
  }

  open(cameraId) {
    this.lifecycleEpoch += 1;
    // Mỗi lần mở tăng request ID để bỏ qua response debug muộn của camera trước.
    this.cleanupSelection();
    if (this.cameraId !== cameraId) this.suspendPreview();
    if (this.cameraId !== cameraId) {
      this.openRelocationHistory.clear();
      this.relocationHistoryCache.clear();
      this.relocationHistoryLoading.clear();
      this.relocationHistoryVersion = null;
    }
    this.debugRequestId += 1;
    this.debugData = null;
    this.debugLoading = false;
    this.cameraId = cameraId;
    this.mode = "idle";
    this.pendingScanDetections = [];
    this.lastScanSummary = null;
    this.removedRoiSlotIds.clear();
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
      role: "warehouse_vision",
      performance_mode: "auto",
      detector_max_width: 1280,
      minimum_working_tag_edge_px: 14,
      threads: 1,
      quad_decimate: 1,
      tag_ids: [],
      discovery_mode: false,
      detector_mode: "apriltag",
      bit_match_visible_threshold: 0.5,
      bit_match_minimum_matched_bits: 18,
      draw_detections: false,
      debug_enabled: false,
      roi: FULL_FRAME,
      rois: [],
    };
    this.drawDetections = Boolean(value.draw_detections);
    this.overlayToggle.checked = this.drawDetections;
    this.debugEnabled = Boolean(value.debug_enabled);
    this.debugToggle.checked = this.debugEnabled;
    const rois = Array.isArray(value.rois) && value.rois.length
      ? value.rois
      : [value.roi || FULL_FRAME];
    this.savedRois = rois.map(roi => this.cloneRoi(roi));
    this.draftRois = rois.map(roi => this.cloneRoi(roi));
    this.savedRoiAssignments = this.assignmentsForRois(this.savedRois, cameraId);
    this.draftRoiAssignments = [...this.savedRoiAssignments];
    this.draftScanDetections = this.draftRois.map(() => null);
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
      this.scheduleDebugRefresh({immediate: true});
    }
    else {
      this.previewPanel.classList.remove("is-online");
      this.preview.replaceChildren();
    }
    this.updateControls();
  }

  updateRuntime() {
    if (!this.cameraId || this.mode === "selecting" || this.mode === "loading") return;
    const runtime = (this.getStatus().cameras || []).find(camera => camera.id === this.cameraId);
    const historyVersion = runtime?.reference_rescan?.last_completed_at ?? null;
    if (historyVersion !== this.relocationHistoryVersion) {
      this.relocationHistoryVersion = historyVersion;
      this.relocationHistoryCache.clear();
    }
    if (!this.showingDraft) this.renderPreview();
    this.scheduleDebugRefresh();
  }

  suspendPreview() {
    this.streams.suspend(this.preview);
  }

  clearScheduledDebugRefresh() {
    if (this.debugRefreshTimer !== null) window.clearTimeout(this.debugRefreshTimer);
    this.debugRefreshTimer = null;
    this.nextDebugRefreshAt = 0;
  }

  requestContext(cameraId = this.cameraId) {
    return {epoch: this.lifecycleEpoch, cameraId};
  }

  isRequestCurrent(context) {
    return context.epoch === this.lifecycleEpoch && context.cameraId === this.cameraId;
  }

  isEpochCurrent(epoch) {
    return epoch === this.lifecycleEpoch;
  }

  /** Invalidate async editor work when navigation leaves the private page. */
  deactivate() {
    this.lifecycleEpoch += 1;
    this.debugRequestId += 1;
    this.clearScheduledDebugRefresh();
    this.mode = "idle";
    this.scanning = false;
    this.debugLoading = false;
    this.deleteButton.disabled = false;
    this.cleanupSelection();
    this.suspendPreview();
    this.updateControls();
  }

  /** Remove administrator-only configuration and diagnostics from memory/DOM. */
  clearPrivateState() {
    this.lifecycleEpoch += 1;
    this.suspendPreview();
    this.clearScheduledDebugRefresh();
    this.cleanupSelection();
    this.debugRequestId += 1;
    this.cameraId = null;
    this.debugData = null;
    this.debugLoading = false;
    this.debugEnabled = false;
    this.drawDetections = false;
    this.mode = "idle";
    this.scanning = false;
    this.pendingScanDetections = [];
    this.draftScanDetections = [null];
    this.savedRois = [this.cloneRoi()];
    this.draftRois = [this.cloneRoi()];
    this.savedRoiAssignments = [""];
    this.draftRoiAssignments = [""];
    this.removedRoiSlotIds.clear();
    this.openMatcherDetails.clear();
    this.openRelocationHistory.clear();
    this.relocationHistoryCache.clear();
    this.relocationHistoryLoading.clear();
    this.relocationHistoryVersion = null;
    this.form.reset();
    this.deleteButton.disabled = false;
    this.saveButton.disabled = false;
    this.debugContent.replaceChildren();
    this.debugStatus.textContent = "";
    this.debugPanel.hidden = true;
    this.notice.textContent = "";
    this.updateControls();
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
    this.renderDetectionOverlay();
    this.persistDisplayPreferences();
  }

  toggleDebug() {
    this.debugEnabled = this.debugToggle.checked;
    this.debugPanel.hidden = !this.debugEnabled;
    if (this.debugEnabled) {
      this.debugData = null;
      this.renderDebug();
      this.scheduleDebugRefresh({immediate: true});
    } else {
      this.clearScheduledDebugRefresh();
    }
    this.persistDisplayPreferences();
  }

  persistDisplayPreferences() {
    const cameraId = this.cameraId;
    const context = this.requestContext(cameraId);
    const drawDetections = this.drawDetections;
    const debugEnabled = this.debugEnabled;
    if (!cameraId) return;
    this.preferenceSaveChain = this.preferenceSaveChain
      .catch(() => undefined)
      .then(async () => {
        if (!this.isRequestCurrent(context)) return;
        const config = this.getConfig();
        const cameras = config.cameras.map(camera => camera.id === cameraId
          ? {
              ...camera,
              draw_detections: drawDetections,
              debug_enabled: debugEnabled,
            }
          : camera);
        const saved = await this.request("/api/config", {
          method: "POST",
          body: JSON.stringify({cameras}),
        });
        if (!this.isRequestCurrent(context)) return;
        this.setConfig(saved);
      })
      .catch(error => {
        if (this.isRequestCurrent(context)) this.notice.textContent = error.message;
      });
  }

  renderDetectionOverlay() {
    const frame = this.preview.querySelector(".camera-frame");
    renderDetectionOverlay(frame, this.drawDetections ? this.debugData : null);
  }

  scheduleDebugRefresh({immediate = false} = {}) {
    if (!this.cameraId || this.debugPanel.hidden) return;
    if (this.debugRefreshTimer !== null) return;
    const now = Date.now();
    const delay = immediate ? 0 : Math.max(0, this.nextDebugRefreshAt - now);
    this.debugRefreshTimer = window.setTimeout(() => {
      this.debugRefreshTimer = null;
      this.nextDebugRefreshAt = Date.now() + this.debugRefreshIntervalMs;
      this.refreshDebug();
    }, delay);
  }

  async refreshDebug() {
    if (!this.cameraId || this.debugPanel.hidden || this.debugLoading) return;
    const cameraId = this.cameraId;
    const context = this.requestContext(cameraId);
    const requestId = ++this.debugRequestId;
    this.debugLoading = true;
    this.renderDebug();
    try {
      const debug = await this.request(`/api/cameras/${encodeURIComponent(cameraId)}/debug`);
      // Chỉ nhận response còn thuộc đúng camera và vòng request hiện hành.
      if (this.isRequestCurrent(context) && requestId === this.debugRequestId) {
        this.debugData = debug;
      }
    } catch (error) {
      if (this.isRequestCurrent(context) && requestId === this.debugRequestId) {
        this.debugData = {error: error.message};
      }
    } finally {
      if (this.isRequestCurrent(context) && requestId === this.debugRequestId) {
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
    const matcherDebug = detections.some(
      detection => detection.tag_visibility_percent !== undefined,
    );
    this.debugStatus.textContent = `${this.text("cameraDebugFrame", {
      width: this.debugData.frame_width,
      height: this.debugData.frame_height,
    })} · ${this.text(
      matcherDebug ? "matcherDebugCount" : "cameraDebugDetectionCount",
      {
        count: detections.length,
        visible: detections.filter(detection => detection.visible).length,
      },
    )}`;
    if (!detections.length) {
      this.renderDebugEmpty(this.text("cameraDebugNoTags"));
      return;
    }
    if (matcherDebug) {
      this.renderMatcherDebug(detections);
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

  renderMatcherDebug(detections) {
    const list = document.createElement("div");
    list.className = "matcher-debug-list";
    detections.forEach(detection => {
      const card = document.createElement("article");
      card.className = "matcher-debug-card";
      const heading = document.createElement("div");
      heading.className = "matcher-debug-heading";
      const title = document.createElement("h4");
      title.textContent = `${this.text("matcherSlot")} ${detection.slot_id} · ID ${detection.id}`;
      const decision = document.createElement("span");
      decision.className = `matcher-decision ${detection.visible ? "is-visible" : "is-hidden"}`;
      decision.textContent = detection.visible
        ? this.text("matcherSeen")
        : this.text("matcherNotSeen");
      heading.append(title, decision);

      const requiredBits = Number(detection.required_matched_bits ?? 18);
      const primary = document.createElement("dl");
      primary.className = "matcher-primary-metrics";
      primary.append(
        this.matcherMetric(
          "matcherMatchedBitsShort",
          `${detection.matched_bits} / ${detection.total_bits}`,
          this.text("matcherRequiredBits", {count: requiredBits}),
          detection.visible ? "is-good" : "is-warning",
        ),
        this.matcherMetric(
          "matcherReadableBits",
          `${detection.readable_bits} / ${detection.total_bits}`,
        ),
        this.matcherMetric(
          "geometryStatus",
          this.geometryStatusLabel(detection.geometry?.status),
          this.geometryReasonLabel(detection.geometry?.reason),
          `geometry-${String(detection.geometry?.status || "UNVERIFIED").toLowerCase()}`,
        ),
        this.matcherMetric(
          "matcherLatency",
          `${Number(detection.matcher_latency_ms || 0).toFixed(3)} ms`,
        ),
      );

      const groups = document.createElement("div");
      groups.className = "matcher-debug-groups";
      groups.append(
        this.matcherMetricGroup("matcherImageQuality", [
          ["matcherReadablePercent", `${Number(
            detection.readable_percent ?? Number(detection.coverage_ratio || 0) * 100,
          ).toFixed(1)}%`],
          ["matcherMatchPercent", `${(Number(detection.match_ratio || 0) * 100).toFixed(1)}%`],
          ["matcherContrast", `${(Number(detection.contrast_quality || 0) * 100).toFixed(1)}%`],
          ["matcherSharpness", `${(Number(detection.sharpness_quality || 0) * 100).toFixed(1)}%`],
        ]),
        this.matcherMetricGroup("matcherGeometryGroup", [
          ["geometryCenterShift", this.optionalPercent(detection.geometry?.center_shift_percent)],
          ["geometryRotation", detection.geometry?.rotation_delta_deg == null
            ? "—" : `${Number(detection.geometry.rotation_delta_deg).toFixed(1)}°`],
          ["geometryScale", this.optionalPercent(detection.geometry?.scale_percent)],
          ["geometryRoiCoverage", this.optionalPercent(detection.geometry?.roi_coverage_percent)],
        ]),
      );

      const details = document.createElement("details");
      details.className = "matcher-technical-details";
      const detailsKey = `${this.cameraId}:${detection.slot_id}:${detection.id}`;
      details.open = this.openMatcherDetails.has(detailsKey);
      details.addEventListener("toggle", () => {
        if (details.open) this.openMatcherDetails.add(detailsKey);
        else this.openMatcherDetails.delete(detailsKey);
      });
      const summary = document.createElement("summary");
      summary.textContent = this.text("matcherTechnicalDetails");
      const technical = document.createElement("dl");
      technical.className = "matcher-technical-grid";
      technical.append(
        this.matcherMetric(
          "matcherQualityScore",
          `${Number(
            detection.confidence_percent ?? detection.tag_visibility_percent ?? 0,
          ).toFixed(1)}%`,
          this.text("matcherQualityScoreHint"),
        ),
        this.matcherMetric("matcherMismatchedBits", detection.mismatched_bits),
        this.matcherMetric("matcherUnknownBits", detection.unknown_bits),
      );
      details.append(summary, technical);
      card.append(
        heading,
        primary,
        groups,
        details,
        this.relocationHistoryDetails(detection),
      );
      list.append(card);
    });
    this.debugContent.append(list);
  }

  relocationHistoryDetails(detection) {
    const key = `${this.cameraId}:${detection.slot_id}:${detection.id}`;
    const details = document.createElement("details");
    details.className = "relocation-history";
    details.open = this.openRelocationHistory.has(key);

    const summary = document.createElement("summary");
    const title = document.createElement("span");
    title.textContent = this.text("relocationHistoryTitle");
    const count = document.createElement("span");
    count.className = "relocation-history-count";
    const cached = this.relocationHistoryCache.get(key);
    count.textContent = cached && !cached.error
      ? this.text("relocationHistoryCount", {count: cached.total_count})
      : this.text("relocationHistorySevenDays");
    summary.append(title, count);

    const content = document.createElement("div");
    content.className = "relocation-history-content";
    this.renderRelocationHistoryContent(content, key, detection);
    details.append(summary, content);
    details.addEventListener("toggle", () => {
      if (details.open) {
        this.openRelocationHistory.add(key);
        this.loadRelocationHistory(key, detection);
      } else {
        this.openRelocationHistory.delete(key);
      }
    });
    if (details.open && !cached) {
      queueMicrotask(() => this.loadRelocationHistory(key, detection));
    }
    return details;
  }

  renderRelocationHistoryContent(container, key, detection) {
    const history = this.relocationHistoryCache.get(key);
    if (!history) {
      const message = document.createElement("p");
      message.className = "relocation-history-empty";
      message.textContent = this.relocationHistoryLoading.has(key)
        ? this.text("relocationHistoryLoading")
        : this.text("relocationHistoryOpenHint");
      container.append(message);
      return;
    }
    if (history.error) {
      const message = document.createElement("p");
      message.className = "relocation-history-empty is-error";
      message.textContent = this.text("relocationHistoryLoadFailed");
      container.append(message);
      return;
    }

    const overview = document.createElement("div");
    overview.className = "relocation-history-overview";
    const total = document.createElement("strong");
    total.textContent = this.text("relocationHistoryTotal", {count: history.total_count});
    const retention = document.createElement("span");
    retention.textContent = this.text("relocationHistoryRetention", {
      days: history.retention_days,
    });
    overview.append(total, retention);
    container.append(overview);

    if (!history.events.length) {
      const empty = document.createElement("p");
      empty.className = "relocation-history-empty";
      empty.textContent = this.text("relocationHistoryEmpty");
      container.append(empty);
      return;
    }

    const list = document.createElement("div");
    list.className = "relocation-history-list";
    history.events.forEach(event => {
      const item = document.createElement("article");
      item.className = "relocation-history-item";
      const meta = document.createElement("div");
      meta.className = "relocation-history-meta";
      const occurrence = document.createElement("strong");
      occurrence.textContent = this.text("relocationHistoryOccurrence", {
        number: event.occurrence_number,
      });
      const timestamp = document.createElement("time");
      const date = new Date(Number(event.occurred_at) * 1000);
      timestamp.dateTime = date.toISOString();
      timestamp.textContent = date.toLocaleString();
      meta.append(occurrence, timestamp);
      item.append(meta);
      if (event.has_image) {
        const image = document.createElement("img");
        image.loading = "lazy";
        image.decoding = "async";
        image.src = `/api/reference-relocations/${encodeURIComponent(event.id)}/image.jpg`;
        image.alt = this.text("relocationHistoryImageAlt", {
          id: detection.id,
          time: timestamp.textContent,
        });
        item.append(image);
        const legend = document.createElement("p");
        legend.className = "relocation-history-legend";
        legend.textContent = this.text("relocationHistoryLegend");
        item.append(legend);
      }
      list.append(item);
    });
    container.append(list);

    if (history.has_more) {
      const more = document.createElement("button");
      more.type = "button";
      more.className = "button secondary relocation-history-more";
      more.textContent = this.text("relocationHistoryMore");
      more.addEventListener("click", () => this.loadRelocationHistory(key, detection, true));
      container.append(more);
    }
  }

  async loadRelocationHistory(key, detection, append = false) {
    if (!this.cameraId || this.relocationHistoryLoading.has(key)) return;
    const existing = this.relocationHistoryCache.get(key);
    if (!append && existing && !existing.error) return;
    const cameraId = this.cameraId;
    const context = this.requestContext(cameraId);
    this.relocationHistoryLoading.add(key);
    try {
      const offset = append && existing ? existing.events.length : 0;
      const query = new URLSearchParams({
        slot_id: detection.slot_id,
        tag_id: String(detection.id),
        limit: "20",
        offset: String(offset),
      });
      const page = await this.request(
        `/api/cameras/${encodeURIComponent(cameraId)}/reference-history?${query}`,
      );
      if (!this.isRequestCurrent(context)) return;
      this.relocationHistoryCache.set(key, append && existing
        ? {...page, events: [...existing.events, ...page.events]}
        : page);
    } catch (_error) {
      if (this.isRequestCurrent(context)) {
        this.relocationHistoryCache.set(key, {error: true});
      }
    } finally {
      if (this.isRequestCurrent(context)) {
        this.relocationHistoryLoading.delete(key);
        this.renderDebug();
      }
    }
  }

  matcherMetric(labelKey, value, note = "", className = "") {
    const item = document.createElement("div");
    item.className = `matcher-metric ${className}`.trim();
    const label = document.createElement("dt");
    label.textContent = this.text(labelKey);
    const output = document.createElement("dd");
    output.textContent = String(value ?? "—");
    item.append(label, output);
    if (note) {
      const hint = document.createElement("small");
      hint.textContent = note;
      item.append(hint);
    }
    return item;
  }

  matcherMetricGroup(titleKey, metrics) {
    const group = document.createElement("section");
    group.className = "matcher-metric-group";
    const title = document.createElement("h5");
    title.textContent = this.text(titleKey);
    const list = document.createElement("dl");
    metrics.forEach(([label, value]) => list.append(this.matcherMetric(label, value)));
    group.append(title, list);
    return group;
  }

  optionalPercent(value) {
    return value == null ? "—" : `${Number(value).toFixed(1)}%`;
  }

  geometryStatusLabel(status) {
    const key = {
      OK: "geometryOk",
      SUSPECT: "geometrySuspect",
      CHANGED: "geometryChanged",
      UNVERIFIABLE: "geometryUnverifiable",
      UNVERIFIED: "geometryUnverified",
    }[status];
    return key ? this.text(key) : (status || this.text("geometryUnverified"));
  }

  geometryReasonLabel(reason) {
    const key = {
      within_limits: "geometryReasonWithinLimits",
      tag_not_verified: "geometryReasonNotVerified",
      outside_roi: "geometryReasonOutsideRoi",
      near_roi_boundary: "geometryReasonNearRoi",
      center_shift: "geometryReasonCenterShift",
      rotation_changed: "geometryReasonRotation",
      scale_changed: "geometryReasonScale",
      perspective_changed: "geometryReasonPerspective",
      awaiting_measurements: "geometryReasonAwaiting",
    }[reason];
    return key ? this.text(key) : (reason || "");
  }

  renderAdaptiveMetrics() {
    // Backend giữ alias tên trường cũ/mới để WebUI tương thích gói cấu hình trước.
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
      "partial-bit-match": "So khớp bit ROI",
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
        "runtimeGeometryVerifier",
        runtime.geometry_verifier_latency_ms == null
          ? null
          : `${Number(runtime.geometry_verifier_latency_ms).toFixed(1)} ms / 1 s`,
      ],
      ["runtimeReferenceRescan", this.referenceRescanLabel(runtime.reference_rescan)],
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
      bit_match: "adaptiveStateBitMatch",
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
      commissioned_reference: "adaptiveReasonCommissionedReference",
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

  toggleCameraRoleSettings() {
    const role = document.getElementById("cameraRole")?.value || "warehouse_vision";
    const vision = role === "warehouse_vision";
    const ptzSettings = document.getElementById("cameraPtzSettings");
    if (ptzSettings) ptzSettings.hidden = vision;
    const ptzToggle = document.getElementById("cameraPtzEnabled");
    if (vision && ptzToggle) ptzToggle.checked = false;
    const visionSettings = document.getElementById("cameraVisionSettings");
    if (visionSettings) visionSettings.hidden = !vision;
    const roiSettings = document.getElementById("roiSettings");
    if (roiSettings) roiSettings.hidden = !vision || !this.cameraId;
    this.overlaySetting.hidden = !vision || !this.cameraId;
    this.debugSetting.hidden = !vision || !this.cameraId;
    this.debugPanel.hidden = !vision || !this.cameraId || !this.debugEnabled;
    document.getElementById("cameraOptionsTitle").hidden = !vision;
    if (!vision) {
      this.drawDetections = false;
      this.debugEnabled = false;
      if (this.overlayToggle) this.overlayToggle.checked = false;
      if (this.debugToggle) this.debugToggle.checked = false;
    }
  }

  fillForm(camera) {
    document.getElementById("cameraId").value = camera.id;
    document.getElementById("cameraLabel").value = camera.label;
    document.getElementById("cameraZone").value = camera.zone;
    document.getElementById("cameraSource").value = camera.source;
    const roleSelect = document.getElementById("cameraRole");
    roleSelect.value = camera.role || "warehouse_vision";
    roleSelect.onchange = () => this.toggleCameraRoleSettings();
    document.getElementById("cameraPtzEnabled").checked = Boolean(camera.ptz_enabled);
    document.getElementById("cameraOnvifPort").value = String(camera.onvif_port || 80);
    this.toggleCameraRoleSettings();
    this.setupModeToggle.checked = camera.resolution_mode !== "manual"
      && camera.performance_mode !== "manual";
    document.getElementById("cameraProfile").value = `${camera.width}x${camera.height}`;
    document.getElementById("cameraFps").value = String(camera.fps);
    document.getElementById("cameraDetectorMaxWidth").value = String(
      camera.detector_initial_width ?? camera.detector_max_width ?? 1280,
    );
    document.getElementById("cameraMinimumTagEdge").value = String(
      camera.minimum_working_tag_edge_px ?? 14,
    );
    document.getElementById("cameraDetectorThreads").value = String(camera.threads || 1);
    document.getElementById("cameraQuadDecimate").value = String(camera.quad_decimate || 1);
    document.getElementById("cameraDetectorMode").value = camera.detector_mode || "apriltag";
    document.getElementById("cameraBitMatchMinimumBits").value = String(
      camera.bit_match_minimum_matched_bits ?? 18,
    );
    this.toggleSetupSettings();
    document.getElementById("cameraEnabled").checked = camera.enabled;
  }

  async save(event) {
    event.preventDefault();
    if (this.mode !== "idle") return;
    const requestEpoch = this.lifecycleEpoch;
    this.mode = "saving";
    this.notice.textContent = "";
    this.updateControls();
    try {
      const item = this.cameraFromForm();
      const config = this.getConfig();
      const cameras = this.cameraId
        ? config.cameras.map(camera => camera.id === this.cameraId ? item : camera)
        : [...config.cameras, item];
      const configuredSlots = config.slots || [];
      const baseSlots = configuredSlots.length || !this.pendingScanDetections.length
        ? configuredSlots
        : this.legacySlots(config, cameras);
      const slots = this.applyRoiAssignments(baseSlots, item.id);
      const resumeStream = this.wasStreamActive || this.streams.isActive(this.preview, item.id);
      const savedConfig = await this.request("/api/config", {
        method: "POST",
        body: JSON.stringify({cameras, slots, schema_version: slots.length ? 2 : config.schema_version}),
      });
      if (!this.isEpochCurrent(requestEpoch)) return;
      this.setConfig(savedConfig);
      this.cameraId = item.id;
      const saved = savedConfig.cameras.find(camera => camera.id === item.id);
      const savedRois = Array.isArray(saved.rois) && saved.rois.length
        ? saved.rois
        : [saved.roi || FULL_FRAME];
      this.savedRois = savedRois.map(roi => this.cloneRoi(roi));
      this.draftRois = savedRois.map(roi => this.cloneRoi(roi));
      this.savedRoiAssignments = this.assignmentsForRois(
        this.savedRois,
        item.id,
        savedConfig,
      );
      this.draftRoiAssignments = [...this.savedRoiAssignments];
      this.removedRoiSlotIds.clear();
      this.draftScanDetections = this.draftRois.map(() => null);
      this.showingDraft = false;
      this.wasStreamActive = false;
      this.pendingScanDetections = [];
      this.streams.reload(this.preview, item.id);
      if (resumeStream) this.streams.setActive(this.preview, item.id, true);
      await this.refreshStatus();
      if (!this.isEpochCurrent(requestEpoch)) return;
      this.toast(this.text("cameraSaved"));
      this.mode = "idle";
      this.navigate(`camera/${encodeURIComponent(item.id)}`, {replace: true});
    } catch (error) {
      if (!this.isEpochCurrent(requestEpoch)) return;
      this.mode = "idle";
      this.notice.textContent = error.message;
      this.updateControls();
    }
  }

  async delete() {
    if (!this.cameraId) return;
    const context = this.requestContext();
    const cameraId = context.cameraId;
    const confirmed = await this.confirmAction({
      title: this.text("confirmDeleteTitle"),
      message: this.text("confirmDelete"),
      confirmLabel: this.text("confirmDeleteAction"),
      tone: "danger",
    });
    if (!confirmed || !this.isRequestCurrent(context)) return;
    this.deleteButton.disabled = true;
    this.notice.textContent = "";
    try {
      const config = this.getConfig();
      const remainingSlots = (config.slots || []).map(slot => ({
        ...slot,
        views: (slot.views || []).filter(view => view.camera_id !== cameraId),
      }));
      const saved = await this.request("/api/config", {
        method: "POST",
        body: JSON.stringify({
          cameras: config.cameras.filter(camera => camera.id !== cameraId),
          slots: remainingSlots,
        }),
      });
      if (!this.isRequestCurrent(context)) return;
      this.streams.setActive(this.preview, cameraId, false);
      this.setConfig(saved);
      this.toast(this.text("cameraDeleted"));
      this.navigate("cameras");
    } catch (error) {
      if (this.isRequestCurrent(context)) this.notice.textContent = error.message;
    } finally {
      if (this.isRequestCurrent(context)) this.deleteButton.disabled = false;
    }
  }

  toggleSetupSettings() {
    const automatic = this.setupModeToggle.checked;
    this.manualSettings.hidden = automatic;
    this.setupModeToggle.setAttribute("aria-expanded", String(!automatic));
  }

  cameraFromForm() {
    const config = this.getConfig();
    const previous = config.cameras.find(camera => camera.id === this.cameraId);
    const label = document.getElementById("cameraLabel").value.trim();
    const automaticSetup = this.setupModeToggle.checked;
    const resolutionMode = automaticSetup ? "auto" : "manual";
    const [width, height] = resolutionMode === "manual"
      ? document.getElementById("cameraProfile").value.split("x").map(Number)
      : [3840, 2160];
    const id = previous?.id || this.uniqueCameraId(label);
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
      role: document.getElementById("cameraRole").value || "warehouse_vision",
      ptz_enabled: document.getElementById("cameraRole").value === "live_monitor"
        && document.getElementById("cameraPtzEnabled").checked,
      onvif_port: Number(document.getElementById("cameraOnvifPort").value || 80),
      // Retain legacy configuration data without using it as a detection
      // filter. Slot views and ROIs are the authoritative assignment model.
      tag_ids: previous?.tag_ids || [],
      discovery_mode: previous?.discovery_mode || false,
      // A warehouse has one printed tag family. Prefer its selected family so
      // newly added cameras and edits stay aligned with the warehouse default.
      family: config.warehouse?.family || previous?.family || "tagStandard41h12",
      performance_mode: automaticSetup ? "auto" : "manual",
      detector_max_width: Number(
        document.getElementById("cameraDetectorMaxWidth").value,
      ),
      minimum_working_tag_edge_px: Number(
        document.getElementById("cameraMinimumTagEdge").value,
      ),
      detector_mode: document.getElementById("cameraDetectorMode").value,
      // Retain the legacy score threshold in persisted configurations. Runtime
      // presence is decided only by the explicit minimum matched-bit count.
      bit_match_visible_threshold: previous?.bit_match_visible_threshold ?? 0.5,
      bit_match_minimum_matched_bits: Number(
        document.getElementById("cameraBitMatchMinimumBits").value,
      ),
      draw_detections: this.drawDetections,
      debug_enabled: this.debugEnabled,
      threads: Number(document.getElementById("cameraDetectorThreads").value),
      quad_decimate: Number(document.getElementById("cameraQuadDecimate").value),
      refine_edges: previous?.refine_edges || false,
      minimum_decision_margin: previous?.minimum_decision_margin ?? 35,
      roi: this.cloneRoi(this.draftRois[0] || FULL_FRAME),
      rois: this.draftRois.map(roi => this.cloneRoi(roi)),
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
    // Chụp một frame tĩnh để việc kéo ROI không giữ stream MJPEG chạy ngầm.
    if (!this.cameraId || this.mode !== "idle") return;
    const context = this.requestContext();
    const cameraId = context.cameraId;
    let pendingSnapshotUrl = null;
    this.mode = "loading";
    this.notice.textContent = this.text("roiLoading");
    this.updateControls();
    try {
      const blob = await this.fetchImage(
        `/api/cameras/${encodeURIComponent(cameraId)}/snapshot.jpg?ts=${Date.now()}`,
      );
      if (!this.isRequestCurrent(context)) return;
      pendingSnapshotUrl = URL.createObjectURL(blob);
      const image = await this.loadImage(pendingSnapshotUrl);
      if (!this.isRequestCurrent(context)) {
        URL.revokeObjectURL(pendingSnapshotUrl);
        pendingSnapshotUrl = null;
        return;
      }
      this.releaseSnapshot();
      this.snapshotUrl = pendingSnapshotUrl;
      pendingSnapshotUrl = null;
      this.wasStreamActive = this.wasStreamActive
        || this.streams.isActive(this.preview, cameraId);
      this.streams.setActive(this.preview, cameraId, false);
      this.roiBeforeSelection = this.draftRois.map(roi => this.cloneRoi(roi));
      this.assignmentsBeforeSelection = [...this.draftRoiAssignments];
      this.removedRoiSlotIdsBeforeSelection = new Set(this.removedRoiSlotIds);
      this.scanDetectionsBeforeSelection = [...this.draftScanDetections];
      // The legacy default is one full-frame ROI.  Replace it with the first
      // drawn box so selecting a working area really reduces detector work;
      // keep explicit multi-ROI configurations intact.
      if (
        this.draftRois.length === 1
        && this.roiSignature(this.draftRois) === this.roiSignature([FULL_FRAME])
      ) {
        this.draftRois = [];
        this.draftRoiAssignments = [];
        this.draftScanDetections = [];
      }
      this.cornerPoints = [];
      this.previewPoint = null;
      this.sourceImage = image;
      this.mode = "selecting";
      this.showingDraft = false;
      this.installCanvas();
      this.notice.textContent = "";
      this.updateControls();
    } catch (_error) {
      if (pendingSnapshotUrl) URL.revokeObjectURL(pendingSnapshotUrl);
      if (this.isRequestCurrent(context)) {
        this.mode = "idle";
        this.notice.textContent = this.text("roiSnapshotFailed");
        this.updateControls();
      }
    }
  }

  async refreshSelectionSnapshot() {
    if (!this.cameraId || this.mode !== "selecting" || this.scanning) return;
    const context = this.requestContext();
    this.scanning = true;
    this.notice.textContent = this.text("roiLoading");
    this.updateControls();
    let pendingSnapshotUrl = null;
    try {
      const blob = await this.fetchImage(
        `/api/cameras/${encodeURIComponent(context.cameraId)}/snapshot.jpg?ts=${Date.now()}`,
      );
      if (!this.isRequestCurrent(context) || this.mode !== "selecting") return;
      pendingSnapshotUrl = URL.createObjectURL(blob);
      const image = await this.loadImage(pendingSnapshotUrl);
      if (!this.isRequestCurrent(context) || this.mode !== "selecting") return;
      this.releaseSnapshot();
      this.snapshotUrl = pendingSnapshotUrl;
      pendingSnapshotUrl = null;
      this.sourceImage = image;
      this.cornerPoints = [];
      this.previewPoint = null;
      this.roiAdjustment = null;
      this.installCanvas();
      this.notice.textContent = this.text("roiSnapshotRefreshed");
    } catch (_error) {
      if (this.isRequestCurrent(context)) this.notice.textContent = this.text("roiSnapshotFailed");
    } finally {
      if (pendingSnapshotUrl) URL.revokeObjectURL(pendingSnapshotUrl);
      if (this.isRequestCurrent(context)) {
        this.scanning = false;
        this.updateControls();
      }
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
    // Keep the canvas at the snapshot's aspect ratio so pointer mapping
    // (canvasPoint) stays pixel-accurate even when the panel resizes.
    canvas.style.setProperty(
      "--roi-aspect",
      `${this.sourceImage.naturalWidth} / ${this.sourceImage.naturalHeight}`,
    );
    canvas.setAttribute("aria-label", this.text("roiSelecting"));
    const label = document.createElement("span");
    label.className = "selection-label";
    label.textContent = this.text("roiFirstPoint");
    frame.append(canvas, label);
    this.canvas = canvas;
    this.paintCanvas();

    canvas.addEventListener("pointermove", event => {
      if (this.roiAdjustment) {
        this.updateRoiAdjustment(event);
        return;
      }
      if (this.cornerPoints.length) {
        this.previewPoint = this.canvasPoint(event);
        this.paintCanvas();
        return;
      }
      const point = this.canvasPoint(event);
      const hover = this.roiAtPoint(point);
      if (hover !== this.hoverRoiIndex) {
        this.hoverRoiIndex = hover;
        this.paintCanvas();
      }
    });
    canvas.addEventListener("pointerdown", event => {
      this.beginRoiAdjustment(event);
    });
    canvas.addEventListener("pointerup", event => this.finishRoiAdjustment(event));
    canvas.addEventListener("pointercancel", event => this.finishRoiAdjustment(event));
    canvas.addEventListener("pointerleave", () => {
      if (this.roiAdjustment) return;
      if (!this.cornerPoints.length) return;
      this.previewPoint = null;
      this.paintCanvas();
    });
  }

  beginRoiAdjustment(event) {
    if (event.button !== 0 || this.mode !== "selecting") return;
    const point = this.canvasPoint(event);
    const adjustment = this.roiAdjustmentAt(point);
    if (!adjustment) {
      this.selectPoint(event);
      return;
    }
    event.preventDefault();
    this.roiAdjustment = {
      ...adjustment,
      pointerId: event.pointerId,
      startPoint: point,
      original: this.cloneRoi(this.draftRois[adjustment.index]),
      originalCorners: this.referenceForRoi(adjustment.index)?.corners || null,
    };
    this.canvas.setPointerCapture?.(event.pointerId);
  }

  roiAdjustmentAt(point) {
    const index = this.selectedRoiIndex;
    if (index === null || index >= this.draftRois.length || this.cornerPoints.length) return null;
    const roi = this.draftRois[index];
    const radius = .018;
    const reference = this.referenceForRoi(index);
    const corners = Array.isArray(reference?.corners) ? reference.corners : roi.manual_corners;
    if (Array.isArray(corners) && corners.length === 4) {
      const cornerIndex = corners.findIndex(corner => (
        Math.hypot(point.x - Number(corner[0]), point.y - Number(corner[1])) <= radius
      ));
      if (cornerIndex >= 0) return {index, kind: "quad", cornerIndex};
    }
    const handles = {
      nw: [roi.x, roi.y], ne: [roi.x + roi.width, roi.y],
      se: [roi.x + roi.width, roi.y + roi.height], sw: [roi.x, roi.y + roi.height],
    };
    const handle = Object.entries(handles).find(([, corner]) => (
      Math.hypot(point.x - corner[0], point.y - corner[1]) <= radius
    ));
    if (handle) return {index, kind: "resize", handle: handle[0]};
    if (this.roiAtPoint(point) === index) return {index, kind: "move"};
    return null;
  }

  updateRoiAdjustment(event) {
    const adjustment = this.roiAdjustment;
    if (!adjustment || adjustment.pointerId !== event.pointerId) return;
    const point = this.canvasPoint(event);
    const {index, kind, original} = adjustment;
    if (kind === "resize") {
      this.draftRois[index] = this.cloneRoi({
        ...resizeRoiFromHandle(original, adjustment.handle, point),
        manual_corners: original.manual_corners,
      });
    } else if (kind === "quad") {
      const boundedPoint = {
        x: Math.max(original.x, Math.min(original.x + original.width, point.x)),
        y: Math.max(original.y, Math.min(original.y + original.height, point.y)),
      };
      const corners = moveQuadCorner(
        adjustment.originalCorners,
        adjustment.cornerIndex,
        boundedPoint,
      );
      this.draftRois[index] = this.cloneRoi({
        ...original,
        manual_corners: corners,
      });
      this.setDraftReferenceCorners(index, corners);
    } else {
      const delta = {x: point.x - adjustment.startPoint.x, y: point.y - adjustment.startPoint.y};
      const moved = translateRoi(original, delta);
      const actualDelta = {x: moved.x - original.x, y: moved.y - original.y};
      const manualCorners = Array.isArray(original.manual_corners)
        ? original.manual_corners.map(corner => [
          Math.max(0, Math.min(1, Number(corner[0]) + actualDelta.x)),
          Math.max(0, Math.min(1, Number(corner[1]) + actualDelta.y)),
        ])
        : undefined;
      this.draftRois[index] = this.cloneRoi({...moved, manual_corners: manualCorners});
      if (Array.isArray(adjustment.originalCorners)) {
        this.setDraftReferenceCorners(index, adjustment.originalCorners.map(corner => [
          Math.max(0, Math.min(1, Number(corner[0]) + actualDelta.x)),
          Math.max(0, Math.min(1, Number(corner[1]) + actualDelta.y)),
        ]));
      }
    }
    this.paintCanvas();
    this.renderRoiReview();
  }

  finishRoiAdjustment(event) {
    if (!this.roiAdjustment || this.roiAdjustment.pointerId !== event.pointerId) return;
    this.canvas.releasePointerCapture?.(event.pointerId);
    this.roiAdjustment = null;
    this.updateControls();
  }

  setDraftReferenceCorners(index, corners) {
    const slot = this.slotById(this.draftRoiAssignments[index]);
    const reference = this.referenceForRoi(index);
    if (!slot || !reference || !Array.isArray(corners) || corners.length !== 4) return;
    const savedView = (slot.views || []).find(view => view.camera_id === this.cameraId);
    this.draftScanDetections[index] = {
      ...reference,
      tag_id: slot.tag_id,
      family: reference.family || savedView?.reference_family,
      expected_bits: reference.expected_bits || savedView?.reference_expected_bits,
      corners,
      reference_source: reference.reference_source || savedView?.reference_source || "manual_adjustment",
      reference_status: reference.reference_status || savedView?.reference_status || "ACTIVE",
    };
  }

  selectPoint(event) {
    if (event.button !== 0 || this.mode !== "selecting") return;
    event.preventDefault();
    const point = this.canvasPoint(event);
    const label = this.preview.querySelector(".selection-label");
    // A single click inside an existing ROI selects it for deletion instead of
    // starting a new box.
    if (!this.cornerPoints.length && this.draftRois.length) {
      const hit = this.roiAtPoint(point);
      if (hit >= 0) {
        this.selectedRoiIndex = hit;
        this.previewPoint = null;
        if (label) label.textContent = this.text("roiAdjustHint");
        this.paintCanvas();
        this.updateAssignmentEditor();
        this.updateControls();
        return;
      }
    }
    this.cornerPoints = [...this.cornerPoints, point];
    this.previewPoint = null;
    if (this.cornerPoints.length < 4) {
      if (label) {
        label.textContent = this.text("roiCornerProgress", {
          count: this.cornerPoints.length,
          next: this.cornerPoints.length + 1,
        });
      }
      this.selectedRoiIndex = null;
      this.paintCanvas();
      return;
    }
    const corners = this.orderQuadCorners(this.cornerPoints);
    const roi = this.clampedRoi(this.roiFromCorners(corners));
    if (
      roi.width < .015
      || roi.height < .015
      || this.polygonArea(corners) < .0001
      || !this.isConvexQuad(corners)
    ) {
      this.notice.textContent = this.text("roiInvalidQuad");
      this.cornerPoints = [];
      if (label) label.textContent = this.text("roiFirstPoint");
      this.paintCanvas();
      return;
    }
    this.draftRois = [
      ...this.draftRois,
      this.cloneRoi({...roi, manual_corners: corners}),
    ];
    this.draftRoiAssignments = [...this.draftRoiAssignments, ""];
    this.draftScanDetections = [...this.draftScanDetections, null];
    this.selectedRoiIndex = this.draftRois.length - 1;
    this.cornerPoints = [];
    this.previewPoint = null;
    this.notice.textContent = "";
    if (label) label.textContent = this.text("roiFirstPoint");
    this.paintCanvas();
    this.updateAssignmentEditor();
    this.updateControls();
  }

  roiAtPoint(point) {
    // Return the index of the last ROI containing this normalised point.
    for (let index = this.draftRois.length - 1; index >= 0; index -= 1) {
      const roi = this.draftRois[index];
      if (
        point.x >= roi.x &&
        point.x <= roi.x + roi.width &&
        point.y >= roi.y &&
        point.y <= roi.y + roi.height
      ) {
        return index;
      }
    }
    return -1;
  }

  finishSelection() {
    // Một điểm kéo dở hoặc danh sách rỗng được coi là hủy và khôi phục bản trước.
    if (this.mode !== "selecting") return;
    if (this.cornerPoints.length || !this.draftRois.length) {
      this.draftRois = this.roiBeforeSelection.map(roi => this.cloneRoi(roi));
      this.draftRoiAssignments = [...this.assignmentsBeforeSelection];
      this.draftScanDetections = [...this.scanDetectionsBeforeSelection];
      this.removedRoiSlotIds = new Set(this.removedRoiSlotIdsBeforeSelection);
    }
    this.cornerPoints = [];
    this.previewPoint = null;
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
    this.cornerPoints = [];
    this.previewPoint = null;
    this.pendingScanDetections = [];
    this.draftRois = [this.cloneRoi(FULL_FRAME)];
    this.draftRoiAssignments = [""];
    this.draftScanDetections = [null];
    const label = this.preview.querySelector(".selection-label");
    if (label) label.textContent = this.text("roiFirstPoint");
    this.paintCanvas();
    this.updateControls();
  }

  renderDraftPreview() {
    if (!this.sourceImage) return;
    const frame = this.preview.querySelector(".camera-frame");
    if (!frame) return;
    const image = document.createElement("img");
    image.className = "preview";
    image.alt = this.text("roiDraft");
    image.src = this.snapshotUrl;
    const label = document.createElement("span");
    label.className = "selection-label draft-label";
    label.textContent = `${this.text("roiDraft")} (${this.draftRois.length})`;
    frame.dataset.mode = "draft";
    frame.replaceChildren(image, label);
  }

  paintCanvas() {
    if (!this.canvas || !this.sourceImage) return;
    const context = this.canvas.getContext("2d");
    const width = this.canvas.width;
    const height = this.canvas.height;
    const rois = this.draftRois;
    context.clearRect(0, 0, width, height);
    context.drawImage(this.sourceImage, 0, 0, width, height);
    context.fillStyle = "rgba(2,6,23,.5)";
    // Dim everything outside the union of all ROIs.
    context.save();
    context.beginPath();
    context.rect(0, 0, width, height);
    rois.forEach(roi => {
      const left = Math.round(roi.x * width);
      const top = Math.round(roi.y * height);
      const roiWidth = Math.max(1, Math.round(roi.width * width));
      const roiHeight = Math.max(1, Math.round(roi.height * height));
      context.rect(left, top, roiWidth, roiHeight);
    });
    context.fill("evenodd");
    context.restore();
    rois.forEach((roi, index) => {
      const left = Math.round(roi.x * width);
      const top = Math.round(roi.y * height);
      const roiWidth = Math.max(1, Math.round(roi.width * width));
      const roiHeight = Math.max(1, Math.round(roi.height * height));
      const isHover = index === this.hoverRoiIndex;
      const isSelected = index === this.selectedRoiIndex;
      context.strokeStyle = isSelected
        ? "#ef4444"
        : isHover
          ? "#60a5fa"
          : "#34d399";
      context.lineWidth = Math.max(3, Math.round(width / 700)) * (isSelected || isHover ? 1.6 : 1);
      context.strokeRect(left, top, roiWidth, roiHeight);
      if (isSelected || isHover) {
        context.fillStyle = isSelected ? "rgba(239, 68, 68, .25)" : "rgba(96, 165, 250, .15)";
        context.fillRect(left, top, roiWidth, roiHeight);
      }
      // Show the physical warehouse position once assigned; otherwise keep a
      // neutral ROI number so the operator can select and assign the box.
        const labelFont = Math.max(10, Math.round(Math.min(width, height) / 90));
        context.font = `700 ${labelFont}px system-ui, sans-serif`;
        context.textAlign = "left";
        context.textBaseline = "top";
        context.fillStyle = "rgba(2,6,23,.8)";
        const assignedSlot = this.slotById(this.draftRoiAssignments[index]);
        const status = this.commissioningStatusForRoi(index);
        const baseText = assignedSlot
          ? this.text("roiWarehouseCanvasLabel", {
            position: this.slotPosition(assignedSlot),
          })
          : `ROI ${index + 1}`;
        const text = status === "PENDING_VERIFICATION"
          ? `${baseText} · ${this.text("roiPendingShort")}`
          : baseText;
        const pad = Math.round(labelFont * .3);
        const tw = context.measureText(text).width + pad * 2;
        const th = labelFont + pad * 2;
        context.fillRect(left, top, tw, th);
        context.fillStyle = isSelected ? "#fee2e2" : "#d1fae5";
        context.fillText(text, left + pad, top + pad);
    });
    // The solid box is detector workload; the dashed quadrilateral is the
    // precise tag geometry used by bit matching. Keeping both visible prevents
    // operators from confusing a padded ROI with the tag boundary itself.
    this.draftRois.forEach((roi, index) => {
      const reference = this.referenceForRoi(index);
      const corners = Array.isArray(reference?.corners)
        ? reference.corners
        : roi.manual_corners;
      if (!Array.isArray(corners) || corners.length !== 4) return;
      context.save();
      context.beginPath();
      corners.forEach((point, pointIndex) => {
        const x = Number(point[0]) * width;
        const y = Number(point[1]) * height;
        if (pointIndex === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
      });
      context.closePath();
      context.setLineDash([Math.max(6, width / 150), Math.max(4, width / 220)]);
      context.lineWidth = Math.max(3, width / 500);
      const status = this.commissioningStatusForRoi(index);
      context.strokeStyle = status === "ACTIVE" || status === "RUNTIME_VERIFIED"
        ? "#22c55e"
        : "#f59e0b";
      context.stroke();
      context.restore();
    });
    const selectedIndex = this.selectedRoiIndex;
    if (selectedIndex !== null && this.draftRois[selectedIndex]) {
      const roi = this.draftRois[selectedIndex];
      const handleSize = Math.max(10, Math.round(width / 90));
      const rectangleHandles = [
        [roi.x, roi.y], [roi.x + roi.width, roi.y],
        [roi.x + roi.width, roi.y + roi.height], [roi.x, roi.y + roi.height],
      ];
      context.save();
      context.fillStyle = "#f8fafc";
      context.strokeStyle = "#ef4444";
      context.lineWidth = Math.max(2, Math.round(width / 650));
      rectangleHandles.forEach(([x, y]) => {
        context.fillRect(x * width - handleSize / 2, y * height - handleSize / 2, handleSize, handleSize);
        context.strokeRect(x * width - handleSize / 2, y * height - handleSize / 2, handleSize, handleSize);
      });
      const corners = this.referenceForRoi(selectedIndex)?.corners || roi.manual_corners;
      if (Array.isArray(corners) && corners.length === 4) {
        context.fillStyle = "#f59e0b";
        corners.forEach(([x, y]) => {
          context.beginPath();
          context.arc(Number(x) * width, Number(y) * height, handleSize * .6, 0, Math.PI * 2);
          context.fill();
        });
      }
      context.restore();
    }
    const draftCorners = this.previewPoint
      ? [...this.cornerPoints, this.previewPoint]
      : this.cornerPoints;
    if (draftCorners.length) {
      context.save();
      context.beginPath();
      draftCorners.forEach((point, index) => {
        const x = point.x * width;
        const y = point.y * height;
        if (index === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
      });
      context.setLineDash([Math.max(6, width / 150), Math.max(4, width / 220)]);
      context.lineWidth = Math.max(3, width / 500);
      context.strokeStyle = "#f59e0b";
      context.stroke();
      this.cornerPoints.forEach((point, index) => {
        const x = point.x * width;
        const y = point.y * height;
        const radius = Math.max(7, width / 220);
        context.beginPath();
        context.arc(x, y, radius, 0, Math.PI * 2);
        context.fillStyle = "#f59e0b";
        context.fill();
        context.fillStyle = "#111827";
        context.font = `800 ${Math.max(11, radius)}px system-ui, sans-serif`;
        context.textAlign = "center";
        context.textBaseline = "middle";
        context.fillText(String(index + 1), x, y);
      });
      context.restore();
    }
  }

  referenceRescanLabel(rescan) {
    if (!rescan?.enabled) return null;
    const minutes = Math.max(1, Math.round(Number(rescan.interval_s || 300) / 60));
    if (!rescan.last_completed_at) {
      return this.text("referenceRescanWaiting", {minutes});
    }
    const resultKey = {
      updated: "referenceRescanUpdated",
      unchanged: "referenceRescanUnchanged",
      ambiguous: "referenceRescanAmbiguous",
      error: "referenceRescanError",
      not_applicable: "referenceRescanNotApplicable",
    }[rescan.last_result] || "referenceRescanUnchanged";
    const completed = new Date(Number(rescan.last_completed_at) * 1000).toLocaleTimeString(
      this.text("locale"),
      {hour: "2-digit", minute: "2-digit", second: "2-digit"},
    );
    return this.text(resultKey, {
      minutes,
      count: Number(rescan.last_update_count || 0),
      time: completed,
    });
  }

  roiReviewState(index) {
    if (!this.draftRoiAssignments[index]) return "unassigned";
    const status = this.commissioningStatusForRoi(index);
    return status === "ACTIVE" || status === "RUNTIME_VERIFIED" ? "ready" : "pending";
  }

  renderRoiReview() {
    const visible = this.mode === "selecting" && this.draftRois.length > 0;
    this.roiReview.hidden = !visible;
    if (!visible) return;
    const states = this.draftRois.map((_roi, index) => this.roiReviewState(index));
    const counts = states.reduce((total, state) => ({
      ...total,
      [state]: total[state] + 1,
    }), {ready: 0, pending: 0, unassigned: 0});
    const reviewSummary = this.text("roiReviewSummary", {
      total: this.draftRois.length,
      ...counts,
    });
    this.roiReviewSummary.textContent = this.lastScanSummary
      ? `${reviewSummary} · ${this.text("roiScanReviewSummary", this.lastScanSummary)}`
      : reviewSummary;
    const items = this.draftRois.map((_roi, index) => {
      const slot = this.slotById(this.draftRoiAssignments[index]);
      const state = states[index];
      const item = document.createElement("button");
      item.type = "button";
      item.className = `roi-review-item ${index === this.selectedRoiIndex ? "is-selected" : ""}`;
      item.dataset.roiIndex = String(index);
      const ordinal = document.createElement("span");
      ordinal.className = "roi-review-index";
      ordinal.textContent = String(index + 1).padStart(2, "0");
      const main = document.createElement("span");
      main.className = "roi-review-main";
      const title = document.createElement("strong");
      title.textContent = slot
        ? this.text("roiWarehouseCanvasLabel", {position: this.slotPosition(slot)})
        : `ROI ${index + 1}`;
      const detail = document.createElement("span");
      detail.textContent = slot
        ? `Tag ID ${slot.tag_id}`
        : this.text("roiWarehouseUnassigned");
      main.append(title, detail);
      const status = document.createElement("span");
      status.className = `roi-review-status ${state}`;
      status.textContent = this.text({
        ready: "roiReviewReady",
        pending: "roiReviewPending",
        unassigned: "roiReviewUnassigned",
      }[state]);
      item.append(ordinal, main, status);
      item.addEventListener("click", () => this.selectRoiForReview(index));
      return item;
    });
    this.roiReviewList.replaceChildren(...items);
  }

  selectRoiForReview(index) {
    if (this.mode !== "selecting" || index < 0 || index >= this.draftRois.length) return;
    this.selectedRoiIndex = index;
    this.cornerPoints = [];
    this.previewPoint = null;
    const label = this.preview.querySelector(".selection-label");
    if (label) label.textContent = this.text("roiAdjustHint");
    this.paintCanvas();
    this.updateControls();
  }

  selectNextRoiIssue() {
    const start = this.selectedRoiIndex ?? -1;
    const count = this.draftRois.length;
    const next = Array.from({length: count}, (_value, offset) => (start + offset + 1) % count)
      .find(index => this.roiReviewState(index) !== "ready");
    if (next !== undefined) this.selectRoiForReview(next);
  }

  focusFirstRoiIssue() {
    const next = this.draftRois.findIndex((_roi, index) => this.roiReviewState(index) !== "ready");
    if (next >= 0) this.selectedRoiIndex = next;
  }

  updateControls() {
    const selecting = this.mode === "selecting";
    const busy = this.mode === "loading" || this.mode === "saving";
    this.setupButton.hidden = selecting;
    this.finishButton.hidden = !selecting;
    this.resetButton.hidden = !selecting;
    this.refreshSnapshotButton.hidden = !selecting;
    // Automatic scanning is a first-class setup path, not a sub-action hidden
    // behind manual drawing mode.
    this.scanButton.hidden = false;
    this.scanButton.classList.toggle("primary", !selecting);
    this.scanButton.classList.toggle("secondary", selecting);
    this.deleteRoiButton.hidden = !selecting
      || this.draftRois.length <= 1
      || (this.selectedRoiIndex === null && this.draftRois.length === 1);
    this.dirtyChip.hidden = !this.isDirty();
    this.setupButton.disabled = busy;
    this.finishButton.disabled = busy;
    this.resetButton.disabled = busy;
    this.refreshSnapshotButton.disabled = busy || this.scanning;
    this.scanButton.disabled = busy || this.scanning;
    this.scanSelectedButton.disabled = busy || this.scanning;
    this.manualReferenceButton.disabled = busy || this.scanning;
    this.deleteRoiButton.disabled = busy;
    this.saveButton.disabled = busy || selecting;
    this.saveButton.textContent = this.mode === "saving"
      ? this.text("saving")
      : this.cameraId && this.isDirty()
        ? this.text("saveAndApplyRois")
        : this.cameraId ? this.text("saveConfiguration") : this.text("createAndConnect");
    this.updateAssignmentEditor();
    this.renderRoiReview();
    this.toggleCameraRoleSettings();
  }

  isDirty() {
    return this.roiSignature(this.savedRois) !== this.roiSignature(this.draftRois)
      || JSON.stringify(this.savedRoiAssignments) !== JSON.stringify(this.draftRoiAssignments)
      || this.draftScanDetections.some(reference => reference !== null);
  }

  cloneRoi(roi = FULL_FRAME) {
    const numeric = value => {
      const n = Number(value);
      return Number.isFinite(n) ? n : 0;
    };
    const clone = {
      x: numeric(roi?.x ?? 0),
      y: numeric(roi?.y ?? 0),
      width: numeric(roi?.width ?? 1) || 1,
      height: numeric(roi?.height ?? 1) || 1,
    };
    if (Array.isArray(roi?.manual_corners) && roi.manual_corners.length === 4) {
      clone.manual_corners = roi.manual_corners.map(point => [numeric(point[0]), numeric(point[1])]);
    }
    return clone;
  }

  roiSignature(rois) {
    // Sort giúp so sánh tập ROI không phụ thuộc thứ tự người dùng tạo các vùng.
    return rois
      .map(roi => this.roiSignatureOne(roi))
      .sort()
      .join(";");
  }

  roiSignatureOne(roi) {
    const bounds = [roi.x, roi.y, roi.width, roi.height]
      .map(value => Number(value).toFixed(5))
      .join("|");
    const corners = Array.isArray(roi.manual_corners)
      ? roi.manual_corners.flat().map(value => Number(value).toFixed(5)).join("|")
      : "";
    return `${bounds}|${corners}`;
  }

  async scanForTags() {
    if (!this.cameraId || this.scanning) return;
    const context = this.requestContext();
    if (this.mode === "idle") await this.beginSelection();
    if (!this.isRequestCurrent(context) || this.mode !== "selecting") return;
    this.scanning = true;
    this.notice.textContent = this.text("scanning");
    this.updateControls();
    try {
      const result = await this.request(
        `/api/cameras/${encodeURIComponent(context.cameraId)}/scan`,
        {method: "POST"},
        CAMERA_SCAN_TIMEOUT_MS,
      );
      if (!this.isRequestCurrent(context)) return;
      const detections = result?.detections || [];
      if (!detections.length) {
        this.lastScanSummary = {found: 0};
        this.notice.textContent = this.text("scanNoTags");
        return;
      }
      const validDetections = detections.filter(detection => {
          const [cx, cy] = detection.center || [];
          return Number.isFinite(cx) && Number.isFinite(cy);
      });
      this.pendingScanDetections = validDetections;
      this.draftRois = validDetections.map(detection => this.roiForScanDetection(detection));
      this.draftScanDetections = [...validDetections];
      const slots = this.getConfig().slots || [];
      this.draftRoiAssignments = validDetections.map(detection => (
        slots.find(slot => slot.tag_id === detection.tag_id)?.id || ""
      ));
      this.lastScanSummary = {found: validDetections.length};
      this.selectedRoiIndex = this.draftRois.length ? 0 : null;
      this.notice.textContent = this.text("scanFound").replace("{n}", detections.length);
      // Paint immediately even if the user is not inside beginSelection (the
      // scan button may be clicked from a freshly loaded snapshot).
      if (this.canvas) {
        this.paintCanvas();
      } else if (this.mode === "selecting") {
        // Canvas exists while selecting; guard anyway.
        this.paintCanvas();
      }
      this.updateAssignmentEditor();
      this.focusFirstRoiIssue();
      this.updateControls();
    } catch (_error) {
      if (this.isRequestCurrent(context)) {
        this.notice.textContent = this.text("scanFailed");
      }
    } finally {
      if (this.isRequestCurrent(context)) {
        this.scanning = false;
        this.updateControls();
      }
    }
  }

  async scanSelectedRoi() {
    const index = this.selectedRoiIndex;
    if (!this.cameraId || this.scanning || index === null || index >= this.draftRois.length) {
      return;
    }
    const slot = this.slotById(this.draftRoiAssignments[index]);
    if (!slot) {
      this.notice.textContent = this.text("roiScanAssignFirst");
      return;
    }
    const context = this.requestContext();
    const roi = this.cloneRoi(this.draftRois[index]);
    const roiSignature = this.roiSignatureOne(roi);
    const selectionIsCurrent = () => (
      this.isRequestCurrent(context)
      && this.draftRoiAssignments[index] === slot.id
      && this.roiSignatureOne(this.draftRois[index]) === roiSignature
    );
    this.scanning = true;
    this.notice.textContent = this.text("roiScanningSelected", {
      position: this.slotPosition(slot),
    });
    this.updateControls();
    try {
      const result = await this.request(
        `/api/cameras/${encodeURIComponent(context.cameraId)}/scan`,
        {
          method: "POST",
          body: JSON.stringify({roi}),
        },
        CAMERA_SCAN_TIMEOUT_MS,
      );
      if (!selectionIsCurrent()) return;
      const detections = Array.isArray(result?.detections) ? result.detections : [];
      const matching = detections
        .filter(detection => detection.tag_id === slot.tag_id)
        .sort((left, right) => Number(right.margin || 0) - Number(left.margin || 0));
      if (!matching.length) {
        if (detections.length) {
          this.notice.textContent = this.text("roiWarehouseTagMismatch", {
            detected: detections.map(item => item.tag_id).join(", "),
            expected: slot.tag_id,
          });
        } else {
          this.notice.textContent = this.text("roiScanSelectedNotFound", {id: slot.tag_id});
        }
        return;
      }
      this.draftScanDetections[index] = matching[0];
      this.pendingScanDetections = [...this.pendingScanDetections, matching[0]];
      this.notice.textContent = this.text("roiScanSelectedFound", {
        id: slot.tag_id,
        position: this.slotPosition(slot),
      });
      this.paintCanvas();
      this.updateAssignmentEditor();
    } catch (_error) {
      if (this.isRequestCurrent(context)) {
        this.notice.textContent = this.text("scanFailed");
      }
    } finally {
      if (this.isRequestCurrent(context)) {
        this.scanning = false;
        this.updateControls();
      }
    }
  }

  async createManualReference() {
    const index = this.selectedRoiIndex;
    if (!this.cameraId || this.scanning || index === null || index >= this.draftRois.length) {
      return;
    }
    const slot = this.slotById(this.draftRoiAssignments[index]);
    if (!slot) {
      this.notice.textContent = this.text("roiScanAssignFirst");
      return;
    }
    const context = this.requestContext();
    const roi = this.cloneRoi(this.draftRois[index]);
    const roiSignature = this.roiSignatureOne(roi);
    const selectionIsCurrent = () => (
      this.isRequestCurrent(context)
      && this.draftRoiAssignments[index] === slot.id
      && this.roiSignatureOne(this.draftRois[index]) === roiSignature
    );
    const confirmed = await this.confirmAction({
      title: this.text("roiManualReferenceTitle"),
      message: this.text("roiManualReferenceConfirm", {position: this.slotPosition(slot)}),
      confirmLabel: this.text("roiManualReferenceAction"),
      tone: "primary",
    });
    if (!confirmed || !selectionIsCurrent()) return;
    this.scanning = true;
    this.notice.textContent = this.text("roiManualReferenceCreating");
    this.updateControls();
    try {
      const reference = await this.request(
        `/api/cameras/${encodeURIComponent(context.cameraId)}/manual-reference`,
        {
          method: "POST",
          body: JSON.stringify({
            slot_id: slot.id,
            tag_bounds: {
              ...roi,
              corners: roi.manual_corners,
            },
          }),
        },
      );
      if (!selectionIsCurrent()) return;
      this.draftRois[index] = this.cloneRoi(reference.roi);
      this.draftScanDetections[index] = {
        family: reference.reference_family,
        tag_id: reference.reference_tag_id,
        expected_bits: reference.reference_expected_bits,
        corners: reference.reference_corners,
        reference_source: reference.reference_source,
        reference_status: reference.reference_status,
      };
      this.notice.textContent = this.text("roiManualReferencePending", {
        position: this.slotPosition(slot),
        id: slot.tag_id,
      });
      this.paintCanvas();
      this.updateAssignmentEditor();
    } catch (error) {
      if (this.isRequestCurrent(context)) this.notice.textContent = error.message;
    } finally {
      if (this.isRequestCurrent(context)) {
        this.scanning = false;
        this.updateControls();
      }
    }
  }

  roiForScanDetection(detection) {
    const corners = Array.isArray(detection.corners) ? detection.corners : [];
    if (corners.length === 4) {
      const xs = corners.map(point => Number(point[0]));
      const ys = corners.map(point => Number(point[1]));
      const left = Math.min(...xs);
      const right = Math.max(...xs);
      const top = Math.min(...ys);
      const bottom = Math.max(...ys);
      // Detector corners bound width_at_border. Flexible layouts may extend
      // outside it, so derive the exact family expansion and add 15% room for
      // small camera vibration instead of using one oversized fixed ROI.
      const widthAtBorder = Math.max(1, Number(detection.width_at_border || 1));
      const totalWidth = Math.max(widthAtBorder, Number(detection.total_width || widthAtBorder));
      const padFactor = (totalWidth / widthAtBorder - 1) / 2 + 0.15;
      const padX = Math.max(0.01, (right - left) * padFactor);
      const padY = Math.max(0.01, (bottom - top) * padFactor);
      const x = Math.max(0, left - padX);
      const y = Math.max(0, top - padY);
      return this.cloneRoi({
        x,
        y,
        width: Math.min(1 - x, right - left + 2 * padX),
        height: Math.min(1 - y, bottom - top + 2 * padY),
      });
    }
    const [cx, cy] = detection.center;
    const size = 0.08;
    return this.cloneRoi({
      x: Math.max(0, Math.min(1 - size, cx - size / 2)),
      y: Math.max(0, Math.min(1 - size, cy - size / 2)),
      width: size,
      height: size,
    });
  }

  applyRoiAssignments(slots, cameraId) {
    return mergeRoiAssignments({
      slots,
      cameraId,
      draftRois: this.draftRois,
      draftRoiAssignments: this.draftRoiAssignments,
      draftScanDetections: this.draftScanDetections,
      removedSlotIds: this.removedRoiSlotIds,
    });
  }

  assignmentsForRois(rois, cameraId, config = this.getConfig()) {
    const candidates = (config.slots || []).flatMap(slot => (
      (slot.views || [])
        .filter(view => view.camera_id === cameraId)
        .map(view => ({slot, view}))
    ));
    // Prefer commissioned views when legacy data contains several ambiguous
    // full-frame assignments for the same camera.
    candidates.sort((left, right) => (
      Number(Boolean(right.view.reference_version)) - Number(Boolean(left.view.reference_version))
    ));
    const usedSlots = new Set();
    return rois.map(roi => {
      const signature = this.roiSignatureOne(roi);
      const match = candidates.find(item => (
        !usedSlots.has(item.slot.id)
        && this.roiSignatureOne(this.roiFromView(item.view)) === signature
      ));
      if (!match) return "";
      usedSlots.add(match.slot.id);
      return match.slot.id;
    });
  }

  roiFromView(view) {
    return this.cloneRoi({
      x: view.roi_x,
      y: view.roi_y,
      width: view.roi_width,
      height: view.roi_height,
    });
  }

  slotById(slotId) {
    if (!slotId) return null;
    return (this.getConfig().slots || []).find(slot => slot.id === slotId) || null;
  }

  slotPosition(slot) {
    const columns = Number(this.getConfig().warehouse?.columns || 0);
    return columns > 0 ? (slot.row - 1) * columns + slot.column : slot.id;
  }

  slotOptionLabel(slot) {
    return this.text("roiWarehouseOption", {
      position: this.slotPosition(slot),
      row: slot.row,
      column: slot.column,
      id: slot.tag_id,
    });
  }

  updateAssignmentEditor() {
    const index = this.selectedRoiIndex;
    const visible = this.mode === "selecting" && index !== null && index < this.draftRois.length;
    this.assignmentEditor.hidden = !visible;
    if (!visible) return;
    const selectedSlotId = this.draftRoiAssignments[index] || "";
    const usedByOtherRois = new Set(
      this.draftRoiAssignments.filter((slotId, roiIndex) => roiIndex !== index && slotId),
    );
    const detection = this.draftScanDetections[index];
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = this.text("roiWarehouseUnassigned");
    const options = (this.getConfig().slots || []).map(slot => {
      const option = document.createElement("option");
      option.value = slot.id;
      option.textContent = this.slotOptionLabel(slot);
      option.disabled = usedByOtherRois.has(slot.id)
        || Boolean(detection && detection.tag_id !== slot.tag_id);
      return option;
    });
    this.assignmentSelect.replaceChildren(empty, ...options);
    this.assignmentSelect.value = selectedSlotId;
    const commissioningStatus = this.commissioningStatusForRoi(index);
    this.assignmentHint.textContent = commissioningStatus === "PENDING_VERIFICATION"
      ? this.text("roiPendingVerificationHint")
      : commissioningStatus === "RUNTIME_VERIFIED"
        ? this.text("roiRuntimeVerifiedHint")
        : this.text("roiWarehousePositionHint");
  }

  commissioningStatusForRoi(index) {
    const slotId = this.draftRoiAssignments[index];
    if (!slotId) return "UNCOMMISSIONED";
    const runtimeCamera = (this.getStatus().cameras || []).find(
      camera => camera.id === this.cameraId,
    );
    const runtimeDetection = (runtimeCamera?.detections || []).find(
      detection => detection.slot_id === slotId,
    );
    if (runtimeDetection?.commissioning_status) return runtimeDetection.commissioning_status;
    const reference = this.referenceForRoi(index);
    if (reference?.reference_status) return reference.reference_status;
    if (
      reference?.reference_version
      || (reference?.tag_id !== undefined && Array.isArray(reference?.corners))
    ) return "ACTIVE";
    return "UNCOMMISSIONED";
  }

  referenceForRoi(index) {
    const draft = this.draftScanDetections[index];
    if (draft) return draft;
    const slotId = this.draftRoiAssignments[index];
    if (!slotId) return null;
    const slot = this.slotById(slotId);
    const view = (slot?.views || []).find(view => view.camera_id === this.cameraId);
    if (!view?.reference_version) return null;
    return {
      reference_version: view.reference_version,
      reference_status: view.reference_status,
      corners: view.reference_corners,
    };
  }

  assignSelectedRoi() {
    const index = this.selectedRoiIndex;
    if (index === null || index >= this.draftRois.length) return;
    const previousSlotId = this.draftRoiAssignments[index];
    const slotId = this.assignmentSelect.value;
    const duplicate = this.draftRoiAssignments.some(
      (assigned, roiIndex) => roiIndex !== index && assigned === slotId && slotId,
    );
    if (duplicate) {
      this.notice.textContent = this.text("roiWarehouseDuplicate");
      this.updateAssignmentEditor();
      return;
    }
    const slot = this.slotById(slotId);
    const detection = this.draftScanDetections[index];
    if (slot && detection && slot.tag_id !== detection.tag_id) {
      this.notice.textContent = this.text("roiWarehouseTagMismatch", {
        detected: detection.tag_id,
        expected: slot.tag_id,
      });
      this.updateAssignmentEditor();
      return;
    }
    this.draftRoiAssignments[index] = slotId;
    if (previousSlotId && previousSlotId !== slotId) {
      this.removedRoiSlotIds.add(previousSlotId);
    }
    if (slotId) this.removedRoiSlotIds.delete(slotId);
    this.notice.textContent = "";
    this.paintCanvas();
    this.updateAssignmentEditor();
    this.updateControls();
  }

  legacySlots(config, cameras) {
    const warehouse = config.warehouse || {};
    const rows = Number(warehouse.rows || 0);
    const columns = Number(warehouse.columns || 0);
    if (!rows || !columns) return [];
    const overrides = new Map(
      (warehouse.cells || []).map(cell => [`${cell.row}:${cell.column}`, cell.tag_id]),
    );
    const start = Number(warehouse.start_tag_id || 0);
    const slots = [];
    for (let row = 1; row <= rows; row += 1) {
      for (let column = 1; column <= columns; column += 1) {
        const index = (row - 1) * columns + column - 1;
        slots.push({
          id: `R${String(row).padStart(2, "0")}C${String(column).padStart(2, "0")}`,
          row,
          column,
          tag_id: overrides.get(`${row}:${column}`) ?? start + index,
          enabled: true,
          // Legacy warehouse layouts contain no truthful camera assignment.
          // Start unassigned; each camera scan adds only the slots it sees.
          views: [],
        });
      }
    }
    return slots;
  }

  deleteSelectedRoi() {
    if (this.mode !== "selecting" || this.draftRois.length <= 1) return;
    const target = this.selectedRoiIndex ?? this.draftRois.length - 1;
    const removedSlotId = this.draftRoiAssignments[target];
    if (removedSlotId) this.removedRoiSlotIds.add(removedSlotId);
    this.draftRois = this.draftRois.filter((_, index) => index !== target);
    this.draftRoiAssignments = this.draftRoiAssignments.filter((_, index) => index !== target);
    this.draftScanDetections = this.draftScanDetections.filter((_, index) => index !== target);
    this.selectedRoiIndex = null;
    this.updateAssignmentEditor();
    if (this.canvas) this.paintCanvas();
    this.updateControls();
  }

  clampedRoi(roi) {
    return clampRoi(roi);
  }

  canvasPoint(event) {
    // Chuyển tọa độ CSS của pointer về hệ chuẩn hóa mà backend sử dụng.
    return normalizedCanvasPoint(this.canvas, event);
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
    this.cornerPoints = [];
    this.previewPoint = null;
    this.hoverRoiIndex = null;
    this.selectedRoiIndex = null;
    this.assignmentEditor.hidden = true;
    this.releaseSnapshot();
  }

  roiFromCorners(corners) {
    return roiFromCorners(corners);
  }

  orderQuadCorners(points) {
    return orderQuadCorners(points);
  }

  polygonArea(corners) {
    return polygonArea(corners);
  }

  isConvexQuad(corners) {
    return isConvexQuad(corners);
  }

  releaseSnapshot() {
    if (this.snapshotUrl) URL.revokeObjectURL(this.snapshotUrl);
    this.snapshotUrl = null;
  }
}

