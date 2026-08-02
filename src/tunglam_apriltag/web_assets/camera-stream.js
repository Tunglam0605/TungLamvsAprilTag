const PLAY_ICON = `
  <svg viewBox="0 0 24 24" aria-hidden="true">
    <circle cx="12" cy="12" r="9"></circle>
    <path d="m10 8 6 4-6 4Z"></path>
  </svg>`;

export class CameraStreams {
  constructor({getConfig, text, onOpenCamera}) {
    this.getConfig = getConfig;
    this.text = text;
    this.onOpenCamera = onOpenCamera;
    this.activeCameraIds = new Set();
    this.revisions = new Map();
    this.runtimeById = new Map();
  }

  streamUrl(cameraId) {
    const revision = this.revisions.get(cameraId);
    return `/api/cameras/${encodeURIComponent(cameraId)}/stream.mjpg`
      + (revision ? `?revision=${revision}` : "");
  }

  renderGrid(host, cameras, {detail = false} = {}) {
    const signature = `${detail}|${cameras.map(camera => camera.id).join("|")}`;
    if (host.dataset.cameraSignature !== signature) {
      host.dataset.cameraSignature = signature;
      host.replaceChildren(...cameras.map(camera => this.createCard(camera, detail)));
    }
    cameras.forEach(camera => {
      this.runtimeById.set(camera.id, camera);
      const card = [...host.querySelectorAll("[data-camera-id]")]
        .find(element => element.dataset.cameraId === camera.id);
      if (card) this.updateCard(card, camera);
    });
  }

  suspend(host) {
    // Unmount preview cards from a hidden route without changing user intent.
    host.replaceChildren();
    delete host.dataset.cameraSignature;
  }

  createCard(camera, detail) {
    const card = document.createElement("article");
    card.className = "camera-card";
    card.dataset.cameraId = camera.id;
    card.dataset.detail = String(detail);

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
    card.append(header, frame, footer);
    return card;
  }

  updateCard(card, camera) {
    const configured = this.getConfig().cameras.find(item => item.id === camera.id) || camera;
    card.querySelector(".camera-name").textContent = configured.label;
    card.querySelector(".camera-zone").textContent = configured.zone;
    const status = card.querySelector(".status-label");
    status.textContent = this.stateLabel(camera.state);
    status.className = `status-label ${this.stateClass(camera.state)}`;
    card.classList.toggle("is-online", camera.state === "online");
    card.querySelector(".camera-rate").textContent = this.text("resolutionAndFps", {
      width: configured.width,
      height: configured.height,
      fps: Number(camera.fps || configured.fps).toFixed(1),
    });
    card.querySelector(".camera-ids").textContent = this.text("allIds");

    const active = this.activeCameraIds.has(camera.id);
    card.classList.toggle("live-active", active);
    this.updateFrame(card, camera, active);
    this.updateActions(card, camera, active);
  }

  updateFrame(card, camera, active) {
    const frame = card.querySelector(".camera-frame");
    if (!active) {
      if (frame.dataset.mode !== "idle") {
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
          () => this.setActive(camera.id, true),
        );
      }
      frame.querySelector("strong").textContent = this.text("idleTitle");
      frame.querySelector("small").textContent = this.text("idleHint");
      const start = frame.querySelector("button");
      start.textContent = this.text("startView");
      return;
    }
    if (frame.dataset.mode === "stream" && frame.querySelector("img.preview")) {
      frame.querySelector("img.preview").alt = `${camera.label} ${this.text("liveStream")}`;
      return;
    }
    frame.dataset.mode = "stream";
    frame.replaceChildren();
    const image = document.createElement("img");
    image.className = "preview";
    image.alt = `${camera.label} ${this.text("liveStream")}`;
    image.src = this.streamUrl(camera.id);
    frame.append(image);
  }

  updateActions(card, camera, active) {
    const actions = card.querySelector(".camera-actions");
    const mode = `${active}|${card.dataset.detail}`;
    if (actions.dataset.mode !== mode) {
      actions.dataset.mode = mode;
      actions.replaceChildren();
      if (active) {
        const stop = document.createElement("button");
        stop.type = "button";
        stop.className = "button secondary";
        stop.dataset.streamAction = "stop";
        stop.addEventListener("click", () => this.setActive(camera.id, false));
        actions.append(stop);
      }
      if (card.dataset.detail !== "true") {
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
    const settings = actions.querySelector('[data-stream-action="settings"]');
    if (settings) settings.textContent = this.text("edit");
  }

  setActive(cameraId, active) {
    if (active) this.activeCameraIds.add(cameraId);
    else this.activeCameraIds.delete(cameraId);
    document.querySelectorAll("[data-camera-id]").forEach(card => {
      if (card.dataset.cameraId !== cameraId) return;
      const runtime = this.runtimeById.get(cameraId);
      if (runtime) this.updateCard(card, runtime);
    });
  }

  reload(cameraId) {
    this.revisions.set(cameraId, Date.now());
    if (!this.activeCameraIds.has(cameraId)) return;
    document.querySelectorAll(`[data-camera-id="${CSS.escape(cameraId)}"] img.preview`)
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
