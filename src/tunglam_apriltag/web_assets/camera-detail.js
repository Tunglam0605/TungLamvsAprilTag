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

    this.form.addEventListener("submit", event => this.save(event));
    this.deleteButton.addEventListener("click", () => this.delete());
    this.setupButton.addEventListener("click", () => this.beginSelection());
    this.finishButton.addEventListener("click", () => this.finishSelection());
    this.resetButton.addEventListener("click", () => this.resetFullFrame());
  }

  open(cameraId) {
    this.cleanupSelection();
    this.cameraId = cameraId;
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
    this.deleteButton.hidden = isCreating;
    this.notice.textContent = "";
    if (!isCreating) this.renderPreview();
    else {
      this.previewPanel.classList.remove("is-online");
      this.preview.replaceChildren();
    }
    this.updateControls();
  }

  updateRuntime() {
    if (!this.cameraId || this.mode === "selecting" || this.mode === "loading") return;
    if (!this.showingDraft) this.renderPreview();
  }

  applyLanguage() {
    this.updateControls();
    if (this.cameraId && !this.showingDraft && this.mode === "idle") this.renderPreview();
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
  }

  fillForm(camera) {
    document.getElementById("cameraId").value = camera.id;
    document.getElementById("cameraLabel").value = camera.label;
    document.getElementById("cameraZone").value = camera.zone;
    document.getElementById("cameraSource").value = camera.source;
    document.getElementById("cameraProfile").value = `${camera.width}x${camera.height}`;
    document.getElementById("cameraFps").value = String(camera.fps);
    document.getElementById("cameraTags").value = (camera.tag_ids || []).join(", ");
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
      const resumeStream = this.wasStreamActive
        || this.streams.activeCameraIds.has(item.id);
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
      this.streams.reload(item.id);
      if (resumeStream) this.streams.activeCameraIds.add(item.id);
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
      this.streams.setActive(this.cameraId, false);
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
    const tagText = document.getElementById("cameraTags").value.trim();
    const tagIds = tagText
      ? tagText.split(",").map(value => Number(value.trim()))
      : [];
    if (
      tagIds.some(value => !Number.isInteger(value) || value < 0)
      || new Set(tagIds).size !== tagIds.length
    ) {
      throw new Error(this.text("invalidTagIds"));
    }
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
      tag_ids: tagIds,
      discovery_mode: previous?.discovery_mode || false,
      family: previous?.family || "tag36h11",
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
        || this.streams.activeCameraIds.has(this.cameraId);
      this.streams.setActive(this.cameraId, false);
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
      if (this.wasStreamActive) this.streams.setActive(this.cameraId, true);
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
