/**
 * Danh mục cấu hình camera.
 *
 * Cấu trúc thẻ chỉ được dựng lại khi dữ liệu cấu hình thay đổi; các chỉ số
 * runtime được cập nhật tại chỗ theo nhịp polling để hạn chế giật giao diện.
 */
export class CameraDirectory {
  constructor({host, text, onOpenCamera}) {
    this.host = host;
    this.text = text;
    this.onOpenCamera = onOpenCamera;
    this.signature = "";
  }

  render(cameras, runtimeCameras) {
    const runtimeById = new Map(runtimeCameras.map(camera => [camera.id, camera]));
    const signature = JSON.stringify(cameras.map(camera => [
      camera.id,
      camera.label,
      camera.zone,
      camera.resolution_mode,
      camera.width,
      camera.height,
      camera.fps,
    ]));
    // Signature loại bỏ các trường runtime, nhờ vậy FPS không khiến DOM bị dựng lại.
    if (signature !== this.signature) {
      this.signature = signature;
      this.host.replaceChildren(...cameras.map(camera => this.createCard(camera)));
    }
    if (!cameras.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = this.text("noCameras");
      this.host.replaceChildren(empty);
      return;
    }
    cameras.forEach(camera => {
      const card = [...this.host.querySelectorAll("[data-directory-id]")]
        .find(element => element.dataset.directoryId === camera.id);
      if (card) this.updateCard(card, camera, runtimeById.get(camera.id));
    });
  }

  invalidate() {
    // Ép render kế tiếp dựng lại thẻ sau khi lưu cấu hình hoặc đổi ngôn ngữ.
    this.signature = "";
  }

  createCard(camera) {
    const card = document.createElement("article");
    card.className = "directory-card";
    card.dataset.directoryId = camera.id;
    card.innerHTML = `
      <div class="directory-card-head">
        <div><h3></h3><p></p></div>
        <span class="status-label"></span>
      </div>
      <div class="directory-meta"><span data-directory-rate></span><span data-directory-ids></span></div>
      <button class="button secondary" type="button"></button>`;
    card.querySelector("button").addEventListener("click", () => this.onOpenCamera(camera.id));
    return card;
  }

  updateCard(card, camera, runtime) {
    card.querySelector("h3").textContent = camera.label;
    card.querySelector("p").textContent = camera.zone;
    const state = runtime?.state || (camera.enabled ? "starting" : "disabled");
    const stateElement = card.querySelector(".status-label");
    stateElement.className = `status-label ${state === "error" ? "error" : state}`;
    card.classList.toggle("is-online", state === "online");
    stateElement.textContent = this.text({
      online: "onlineState",
      starting: "startingState",
      reconnecting: "reconnectingState",
      disabled: "disabledState",
      error: "errorState",
      stale: "staleState",
      frozen: "frozenState",
      processing_stale: "processingStaleState",
      stopped: "stoppedState",
    }[state] || "offlineState");
    const fps = Number(runtime?.fps || camera.fps).toFixed(1);
    const automatic = camera.resolution_mode !== "manual";
    const actualWidth = Number(runtime?.source_width || 0);
    const actualHeight = Number(runtime?.source_height || 0);
    card.querySelector("[data-directory-rate]").textContent = automatic
      ? this.text(
        actualWidth && actualHeight
          ? "automaticResolutionAndFps"
          : "automaticResolutionPending",
        {width: actualWidth, height: actualHeight, fps},
      )
      : this.text("resolutionAndFps", {width: camera.width, height: camera.height, fps});
    card.querySelector("[data-directory-ids]").textContent = this.text("allIds");
    card.querySelector("button").textContent = this.text("edit");
  }
}

