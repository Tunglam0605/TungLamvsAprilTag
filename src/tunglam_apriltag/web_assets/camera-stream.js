import {PtzControls} from "./ptz-controls.js";
import {renderDetectionOverlay} from "./detection-overlay.js";

/**
 * Quản lý các thẻ xem trực tiếp MJPEG dùng chung giữa Tổng quan và Chi tiết.
 *
 * Mỗi camera chỉ có một `host` sở hữu kết nối đang phát. Khi người dùng mở
 * cùng camera ở nơi khác, kết nối cũ được đóng trước để không nhân đôi tải
 * giải mã phía server và băng thông mạng.
 */
const PLAY_ICON = `
  <svg viewBox="0 0 24 24" aria-hidden="true">
    <circle cx="12" cy="12" r="9"></circle>
    <path d="m10 8 6 4-6 4Z"></path>
  </svg>`;
const FULLSCREEN_CONTROLS_IDLE_MS = 3000;
const PREVIEW_QUALITY_STORAGE_KEY = "apriltag_preview_quality";
const PREVIEW_QUALITY_OPTIONS = new Set(["auto", "smooth", "high", "original"]);

export class CameraStreams {
  constructor({
    getConfig,
    text,
    onOpenCamera,
    canConfigure = () => false,
    previewQualityControls = [],
    ptzRequest = undefined,
  }) {
    this.getConfig = getConfig;
    this.text = text;
    this.onOpenCamera = onOpenCamera;
    this.canConfigure = canConfigure;
    this.ptzRequest = ptzRequest;
    this.ptzByCard = new WeakMap();
    this.ptzControls = new Set();
    const stopPtz = () => this.ptzControls.forEach(control => control.close());
    window.addEventListener("blur", stopPtz);
    window.addEventListener("pagehide", stopPtz);
    document.addEventListener("visibilitychange", () => { if (document.hidden) stopPtz(); });
    this.activeByHost = new WeakMap();
    this.activeOwnerByCameraId = new Map();
    this.revisions = new Map();
    this.runtimeById = new Map();
    this.fullscreenIdleTimers = new WeakMap();
    this.previewQualityControls = [...previewQualityControls];
    const savedQuality = localStorage.getItem(PREVIEW_QUALITY_STORAGE_KEY);
    this.previewQuality = PREVIEW_QUALITY_OPTIONS.has(savedQuality) ? savedQuality : "auto";
    this.resolvedPreviewQuality = this.resolvePreviewQuality();
    this.previewQualityControls.forEach(control => {
      control.value = this.previewQuality;
      control.addEventListener("change", () => this.setPreviewQuality(control.value));
    });
    window.addEventListener("resize", () => this.handleViewportQualityChange(), {passive: true});

    document.addEventListener("fullscreenchange", () => {
      document.querySelectorAll(".camera-card").forEach(c => {
        const isFs = document.fullscreenElement === c;
        c.classList.toggle("is-fullscreen", isFs);
        this.setFullscreenControls(c, isFs);
        const btn = c.querySelector('[data-stream-action="fullscreen"]');
        if (btn) {
          btn.textContent = this.text(isFs ? "exitFullscreenCamera" : "fullscreenCamera");
        }
      });
    });
  }

  streamUrl(cameraId) {
    // Revision chỉ thay đổi khi reload thủ công để trình duyệt bỏ kết nối cache cũ.
    const revision = this.revisions.get(cameraId);
    const configured = (this.getConfig()?.cameras || []).find(item => item.id === cameraId);
    const quality = (
      this.previewQuality === "auto" && configured?.role === "live_monitor"
    ) ? "live" : this.resolvedPreviewQuality;
    const query = new URLSearchParams({quality});
    if (revision) query.set("revision", revision);
    return `/api/cameras/${encodeURIComponent(cameraId)}/stream.mjpg?${query}`;
  }

  resolvePreviewQuality() {
    if (this.previewQuality !== "auto") return this.previewQuality;
    return window.matchMedia("(max-width: 900px)").matches ? "smooth" : "high";
  }

  setPreviewQuality(value) {
    const quality = PREVIEW_QUALITY_OPTIONS.has(value) ? value : "auto";
    this.previewQuality = quality;
    localStorage.setItem(PREVIEW_QUALITY_STORAGE_KEY, quality);
    this.previewQualityControls.forEach(control => {
      control.value = quality;
    });
    this.resolvedPreviewQuality = this.resolvePreviewQuality();
    this.reconnectActivePreviews();
  }

  handleViewportQualityChange() {
    if (this.previewQuality !== "auto") return;
    const resolved = this.resolvePreviewQuality();
    if (resolved === this.resolvedPreviewQuality) return;
    this.resolvedPreviewQuality = resolved;
    this.reconnectActivePreviews();
  }

  reconnectActivePreviews() {
    document.querySelectorAll("[data-camera-id] img.preview[src]").forEach(image => {
      const cameraId = image.closest("[data-camera-id]")?.dataset.cameraId;
      if (!cameraId) return;
      this.revisions.set(cameraId, Date.now());
      image.src = this.streamUrl(cameraId);
    });
  }

  renderGrid(host, cameras, {detail = false} = {}) {
    // Dựng lại DOM khi danh sách camera/bối cảnh thay đổi; còn runtime cập nhật tại chỗ.
    const signature = `${detail}|${cameras.map(camera => camera.id).join("|")}`;
    if (host.dataset.cameraSignature !== signature) {
      host.dataset.cameraSignature = signature;
      this.disposePtz(host);
      host.replaceChildren(...cameras.map(camera => this.createCard(camera, detail, host)));
    }
    cameras.forEach(camera => {
      this.runtimeById.set(camera.id, camera);
      const card = [...host.querySelectorAll("[data-camera-id]")]
        .find(element => element.dataset.cameraId === camera.id);
      if (card) this.updateCard(host, card, camera);
    });
  }

  suspend(host) {
    // A hidden route must not keep either its MJPEG connection or play state.
    const activeCameraIds = this.activeFor(host);
    activeCameraIds.forEach(cameraId => {
      if (this.activeOwnerByCameraId.get(cameraId) === host) {
        this.activeOwnerByCameraId.delete(cameraId);
      }
    });
    activeCameraIds.clear();
    this.disconnect(host);
  }

  pause(host) {
    // Releasing the <img> closes MJPEG while preserving the user's play state.
    this.disconnect(host);
  }

  disposePtz(host) {
    host.querySelectorAll(".camera-card").forEach(card => this.removePtz(card));
  }

  removePtz(card) {
    const control = this.ptzByCard.get(card);
    if (!control) return;
    control.dispose();
    this.ptzControls.delete(control);
    this.ptzByCard.delete(card);
  }

  updatePtz(card, configured, active, camera) {
    const eligible = active && configured.role === "live_monitor"
      && configured.ptz_enabled && camera.state === "online";
    if (!eligible) { this.removePtz(card); return; }
    let control = this.ptzByCard.get(card);
    if (!control) {
      control = new PtzControls(card.querySelector(".camera-frame"), camera.id, this.text, this.ptzRequest);
      this.ptzByCard.set(card, control);
      this.ptzControls.add(control);
    }
    control.applyLanguage();
  }

  disconnect(host) {
    this.disposePtz(host);
    host.querySelectorAll("img.preview").forEach(image => image.removeAttribute("src"));
    host.replaceChildren();
    delete host.dataset.cameraSignature;
  }

  activeFor(host) {
    // WeakMap cho phép trạng thái tự được thu hồi khi phần tử host không còn tồn tại.
    let activeCameraIds = this.activeByHost.get(host);
    if (!activeCameraIds) {
      activeCameraIds = new Set();
      this.activeByHost.set(host, activeCameraIds);
    }
    return activeCameraIds;
  }

  isActive(host, cameraId) {
    return this.activeFor(host).has(cameraId);
  }

  createCard(camera, detail, host) {
    const card = document.createElement("article");
    card.className = "camera-card";
    card.dataset.cameraId = camera.id;
    card.dataset.detail = String(detail);
    this.bindFullscreenActivity(card);

    const header = document.createElement("header");
    header.className = "camera-header";
    const identity = document.createElement("div");
    const title = document.createElement("h3");
    title.className = "camera-name";
    const zone = document.createElement("p");
    zone.className = "camera-zone";
    identity.append(title, zone);
    const status = document.createElement("span");
    status.className = "status-label";
    header.append(identity, status);

    const frame = document.createElement("div");
    frame.className = "camera-frame";
    frame.addEventListener("dblclick", () => {
      if (this.isActive(host, camera.id)) {
        this.toggleFullscreen(card);
      }
    });

    const geometryAlert = document.createElement("div");
    geometryAlert.className = "camera-geometry-alert";
    geometryAlert.hidden = true;
    const footer = document.createElement("footer");
    footer.className = "camera-footer";
    const metadata = document.createElement("div");
    metadata.className = "camera-meta";
    const rate = document.createElement("span");
    rate.className = "camera-rate";
    const ids = document.createElement("span");
    ids.className = "camera-ids";
    metadata.append(rate, ids);
    const actions = document.createElement("div");
    actions.className = "camera-actions";
    footer.append(metadata, actions);
    card.append(header, geometryAlert, frame, footer);
    return card;
  }

  bindFullscreenActivity(card) {
    const showControls = () => this.showFullscreenControls(card);
    ["pointermove", "pointerdown", "touchstart", "keydown", "focusin"].forEach(eventName => {
      card.addEventListener(eventName, showControls, {passive: eventName !== "keydown"});
    });
  }

  setFullscreenControls(card, fullscreen) {
    const timer = this.fullscreenIdleTimers.get(card);
    if (timer) window.clearTimeout(timer);
    this.fullscreenIdleTimers.delete(card);
    card.classList.remove("fullscreen-controls-hidden");
    if (fullscreen) this.showFullscreenControls(card);
  }

  showFullscreenControls(card) {
    const fullscreen = document.fullscreenElement === card || card.classList.contains("is-fullscreen");
    if (!fullscreen) return;
    card.classList.remove("fullscreen-controls-hidden");
    const previousTimer = this.fullscreenIdleTimers.get(card);
    if (previousTimer) window.clearTimeout(previousTimer);
    const timer = window.setTimeout(() => {
      if (document.fullscreenElement === card || card.classList.contains("is-fullscreen")) {
        card.classList.add("fullscreen-controls-hidden");
      }
      this.fullscreenIdleTimers.delete(card);
    }, FULLSCREEN_CONTROLS_IDLE_MS);
    this.fullscreenIdleTimers.set(card, timer);
  }

  updateCard(host, card, camera) {
    const configured = (this.getConfig()?.cameras || []).find(item => item.id === camera.id) || camera;
    card.querySelector(".camera-name").textContent = configured.label;
    card.querySelector(".camera-zone").textContent = configured.zone;
    const status = card.querySelector(".status-label");
    status.textContent = this.stateLabel(camera.state);
    status.className = `status-label ${this.stateClass(camera.state)}`;
    card.classList.toggle("is-online", camera.state === "online");
    const geometryAlert = card.querySelector(".camera-geometry-alert");
    const geometryStatus = String(camera.geometry_status || "NOT_APPLICABLE");
    const geometrySlots = Array.isArray(camera.geometry_alert_slots)
      ? camera.geometry_alert_slots.join(", ")
      : "";
    geometryAlert.hidden = !["SUSPECT", "CHANGED"].includes(geometryStatus);
    geometryAlert.className = `camera-geometry-alert geometry-${geometryStatus.toLowerCase()}`;
    geometryAlert.textContent = geometryStatus === "CHANGED"
      ? this.text("cameraGeometryChangedAlert", {slots: geometrySlots})
      : this.text("cameraGeometrySuspectAlert", {slots: geometrySlots});
    const fps = Number(camera.fps || configured.fps).toFixed(1);
    const automatic = configured.resolution_mode !== "manual";
    const actualWidth = Number(camera.source_width || 0);
    const actualHeight = Number(camera.source_height || 0);
    card.querySelector(".camera-rate").textContent = automatic
      ? this.text(
        actualWidth && actualHeight
          ? "automaticResolutionAndFps"
          : "automaticResolutionPending",
        {width: actualWidth, height: actualHeight, fps},
      )
      : this.text("resolutionAndFps", {
        width: configured.width,
        height: configured.height,
        fps,
      });
    const liveOnly = (configured.role || camera.role) === "live_monitor";
    card.dataset.cameraRole = liveOnly ? "live_monitor" : "warehouse_vision";
    card.querySelector(".camera-ids").textContent = liveOnly
      ? "Giám sát Live · không nhận diện kho"
      : this.text("allIds");

    const active = this.isActive(host, camera.id);
    card.classList.toggle("live-active", active);
    if (!active) this.removePtz(card);
    this.updateFrame(host, card, camera, active);
    this.updatePtz(card, configured, active, camera);
    this.updateActions(host, card, camera, active);
  }

  updateFrame(host, card, camera, active) {
    const frame = card.querySelector(".camera-frame");
    if (!active) {
      if (frame.dataset.mode !== "idle") {
        frame.querySelectorAll("img.preview").forEach(image => image.removeAttribute("src"));
        frame.dataset.mode = "idle";
        frame.innerHTML = `
          <div class="idle-preview">
            ${PLAY_ICON}
            <strong></strong>
            <small></small>
            <button class="button secondary" type="button"></button>
          </div>`;
        frame.querySelector("button").addEventListener(
          "click",
          () => this.setActive(host, camera.id, true),
        );
      }
      frame.querySelector("strong").textContent = this.text("idleTitle");
      const configured = (this.getConfig()?.cameras || []).find(item => item.id === camera.id) || camera;
      frame.querySelector("small").textContent = configured.role === "live_monitor"
        ? "Chỉ mở luồng video trực tiếp; không chạy xử lý nhận diện."
        : this.text("idleHint");
      const start = frame.querySelector("button");
      start.textContent = this.text("startView");
      return;
    }
    if (frame.dataset.mode === "stream" && frame.querySelector("img.preview")) {
      frame.querySelector("img.preview").alt = `${camera.label} ${this.text("liveStream")}`;
      this.renderDetectionOverlay(frame, camera);
      this.ensureFullscreenButton(frame, card);
      return;
    }
    frame.dataset.mode = "stream";
    frame.replaceChildren();
    const image = document.createElement("img");
    image.className = "preview";
    image.draggable = false;
    image.alt = `${camera.label} ${this.text("liveStream")}`;
    image.src = this.streamUrl(camera.id);
    frame.append(image);
    this.renderDetectionOverlay(frame, camera);
    this.ensureFullscreenButton(frame, card);
  }

  ensureFullscreenButton(frame, card) {
    if (!frame.querySelector(".camera-frame-fullscreen-btn")) {
      const fsBtn = document.createElement("button");
      fsBtn.className = "camera-frame-fullscreen-btn";
      fsBtn.type = "button";
      fsBtn.title = this.text("fullscreenCamera");
      fsBtn.setAttribute("aria-label", this.text("fullscreenCamera"));
      fsBtn.innerHTML = `
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/>
        </svg>`;
      fsBtn.addEventListener("click", event => {
        event.stopPropagation();
        this.toggleFullscreen(card);
      });
      frame.append(fsBtn);
    }
  }

  renderDetectionOverlay(frame, camera) {
    renderDetectionOverlay(frame, camera.draw_detections ? camera.overlay : null);
  }

  updateActions(host, card, camera, active) {
    const actions = card.querySelector(".camera-actions");
    const configurable = this.canConfigure();
    const mode = `${active}|${card.dataset.detail}|${configurable}`;
    if (actions.dataset.mode !== mode) {
      actions.dataset.mode = mode;
      actions.replaceChildren();
      if (active) {
        const stop = document.createElement("button");
        stop.type = "button";
        stop.className = "button secondary";
        stop.dataset.streamAction = "stop";
        stop.addEventListener("click", () => this.setActive(host, camera.id, false));
        const fullscreen = document.createElement("button");
        fullscreen.type = "button";
        fullscreen.className = "button secondary";
        fullscreen.dataset.streamAction = "fullscreen";
        fullscreen.addEventListener("click", () => this.toggleFullscreen(card));
        actions.append(stop, fullscreen);
      }
      if (card.dataset.detail !== "true" && configurable) {
        const settings = document.createElement("button");
        settings.type = "button";
        settings.className = "button secondary";
        settings.dataset.streamAction = "settings";
        settings.addEventListener("click", () => this.onOpenCamera(camera.id));
        actions.append(settings);
      }
    }
    const stop = actions.querySelector('[data-stream-action="stop"]');
    if (stop) stop.textContent = this.text("stopView");
    const fullscreen = actions.querySelector('[data-stream-action="fullscreen"]');
    if (fullscreen) {
      const isFs = document.fullscreenElement === card || card.classList.contains("is-fullscreen");
      fullscreen.textContent = this.text(isFs ? "exitFullscreenCamera" : "fullscreenCamera");
    }
    const settings = actions.querySelector('[data-stream-action="settings"]');
    if (settings) settings.textContent = this.text("edit");
  }

  toggleFullscreen(card) {
    const isFs = document.fullscreenElement === card || card.classList.contains("is-fullscreen");
    if (!isFs) {
      if (card.requestFullscreen) {
        card.requestFullscreen().catch(() => {
          card.classList.toggle("is-fullscreen");
          this.setFullscreenControls(card, card.classList.contains("is-fullscreen"));
        });
      } else if (card.webkitRequestFullscreen) {
        card.webkitRequestFullscreen();
      } else {
        card.classList.toggle("is-fullscreen");
        this.setFullscreenControls(card, card.classList.contains("is-fullscreen"));
      }
    } else {
      if (document.exitFullscreen && document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      }
      card.classList.remove("is-fullscreen");
      this.setFullscreenControls(card, false);
    }
  }

  setActive(host, cameraId, active) {
    const activeCameraIds = this.activeFor(host);
    if (active) {
      // Chuyển quyền sở hữu stream thay vì mở hai endpoint MJPEG cho cùng camera.
      const previousHost = this.activeOwnerByCameraId.get(cameraId);
      if (previousHost && previousHost !== host) {
        this.activeFor(previousHost).delete(cameraId);
        this.updateCamera(previousHost, cameraId);
      }
      this.activeOwnerByCameraId.set(cameraId, host);
      activeCameraIds.add(cameraId);
    } else {
      activeCameraIds.delete(cameraId);
      if (this.activeOwnerByCameraId.get(cameraId) === host) {
        this.activeOwnerByCameraId.delete(cameraId);
      }
    }
    this.updateCamera(host, cameraId);
  }

  updateCamera(host, cameraId) {
    host.querySelectorAll("[data-camera-id]").forEach(card => {
      if (card.dataset.cameraId !== cameraId) return;
      const runtime = this.runtimeById.get(cameraId);
      if (runtime) this.updateCard(host, card, runtime);
    });
  }

  reload(host, cameraId) {
    this.revisions.set(cameraId, Date.now());
    if (!this.isActive(host, cameraId)) return;
    host.querySelectorAll(`[data-camera-id="${CSS.escape(cameraId)}"] img.preview`)
      .forEach(image => {
        image.src = this.streamUrl(cameraId);
      });
  }

  stateLabel(state) {
    const key = {
      online: "onlineState",
      starting: "startingState",
      reconnecting: "reconnectingState",
      disabled: "disabledState",
      error: "errorState",
      stale: "staleState",
      frozen: "frozenState",
      processing_stale: "processingStaleState",
      stopped: "stoppedState",
      offline: "offlineState",
    }[state] || "offlineState";
    return this.text(key);
  }

  stateClass(state) {
    return state === "error" ? "error" : state || "offline";
  }
}

