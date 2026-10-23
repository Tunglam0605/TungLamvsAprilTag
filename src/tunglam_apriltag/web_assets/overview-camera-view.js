/**
 * Điều phối hai cách xem camera ở Tổng quan: lưới nhiều camera và carousel đơn.
 * Lựa chọn bố cục được giữ trong localStorage; trạng thái phát video do
 * CameraStreams quản lý để một camera không bị mở hai kết nối MJPEG đồng thời.
 */
export class OverviewCameraView {
  constructor({panel, grid, layoutControl, carouselNavigation, carouselPosition, fullscreenButton, streams, text}) {
    this.panel = panel;
    this.grid = grid;
    this.layoutControl = layoutControl;
    this.carouselNavigation = carouselNavigation;
    this.carouselPosition = carouselPosition;
    this.fullscreenButton = fullscreenButton;
    this.streams = streams;
    this.text = text;
    this.displayMode = localStorage.getItem("apriltag_camera_display") === "single"
      ? "single"
      : "grid";
    this.selectedCameraId = null;
    this.cameras = [];
    this.expanded = false;
    this.dragStart = null;

    this.layoutControl.addEventListener("click", event => {
      const button = event.target.closest("[data-camera-layout]");
      if (button) this.setDisplayMode(button.dataset.cameraLayout);
    });
    this.carouselNavigation.addEventListener("click", event => {
      const button = event.target.closest("[data-carousel-step]");
      if (button) this.move(Number(button.dataset.carouselStep));
    });
    this.fullscreenButton.addEventListener("click", () => this.toggleExpanded());
    this.grid.addEventListener("pointerdown", event => this.beginDrag(event));
    this.grid.addEventListener("pointerup", event => this.endDrag(event));
    this.grid.addEventListener("pointercancel", () => this.cancelDrag());
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && this.expanded) this.setExpanded(false);
    });
    document.addEventListener("fullscreenchange", () => {
      const isFs = Boolean(document.fullscreenElement);
      if (!isFs && this.expanded) {
        this.setExpanded(false);
      } else if (isFs && !this.expanded) {
        this.setExpanded(true);
      }
    });
  }

  render(cameras) {
    this.cameras = cameras;
    this.ensureSelectedCamera();
    this.grid.classList.toggle("camera-grid-single", this.displayMode === "single");
    const visibleCameras = this.displayMode === "single"
      ? this.selectedCamera() ? [this.selectedCamera()] : []
      : cameras;
    this.streams.renderGrid(this.grid, visibleCameras);
    this.updateControls();
  }

  suspend() {
    this.streams.suspend(this.grid);
    this.cancelDrag();
    this.setExpanded(false);
  }

  pause() {
    this.streams.pause(this.grid);
    this.cancelDrag();
    this.setExpanded(false);
  }

  applyLanguage() {
    this.updateControls();
  }

  setDisplayMode(mode) {
    if (!this.cameras.length || !["single", "grid"].includes(mode) || mode === this.displayMode) {
      return;
    }
    this.displayMode = mode;
    localStorage.setItem("apriltag_camera_display", mode);
    this.streams.suspend(this.grid);
    this.render(this.cameras);
  }

  move(direction) {
    if (this.displayMode !== "single" || this.cameras.length < 2 || !direction) return;
    const current = this.selectedCamera();
    const resumeViewing = Boolean(current && this.streams.isActive(this.grid, current.id));
    const index = this.cameras.findIndex(camera => camera.id === this.selectedCameraId);
    // Phép modulo tạo carousel vòng tròn ở cả hai đầu danh sách.
    const nextIndex = (index + Math.sign(direction) + this.cameras.length) % this.cameras.length;
    this.selectedCameraId = this.cameras[nextIndex].id;
    this.streams.suspend(this.grid);
    this.render(this.cameras);
    if (resumeViewing) this.streams.setActive(this.grid, this.selectedCameraId, true);
  }

  toggleExpanded() {
    const nextState = !this.expanded;
    if (nextState) {
      const target = this.displayMode === "single"
        ? (this.grid.querySelector(".camera-card") || this.panel)
        : this.panel;
      if (target && target.requestFullscreen) {
        target.requestFullscreen().catch(() => {});
      }
    } else {
      if (document.fullscreenElement && document.exitFullscreen) {
        document.exitFullscreen().catch(() => {});
      }
    }
    this.setExpanded(nextState);
  }

  setExpanded(expanded) {
    this.expanded = expanded;
    this.panel.classList.toggle("is-wide", expanded);
    document.body.classList.toggle("camera-wall-expanded", expanded);
    this.fullscreenButton.querySelector("[data-wide-expand]").hidden = expanded;
    this.fullscreenButton.querySelector("[data-wide-collapse]").hidden = !expanded;
    this.updateControls();
  }

  beginDrag(event) {
    if (
      this.displayMode !== "single"
      || event.button !== 0
      || event.target.closest("button, input, select, a")
    ) {
      return;
    }
    this.dragStart = {pointerId: event.pointerId, x: event.clientX, y: event.clientY};
    this.grid.setPointerCapture?.(event.pointerId);
  }

  endDrag(event) {
    if (!this.dragStart || this.dragStart.pointerId !== event.pointerId) return;
    const horizontalDistance = event.clientX - this.dragStart.x;
    const verticalDistance = event.clientY - this.dragStart.y;
    this.cancelDrag();
    // Chỉ nhận swipe ngang rõ ràng để cuộn trang dọc không vô tình đổi camera.
    if (Math.abs(horizontalDistance) < 48 || Math.abs(horizontalDistance) <= Math.abs(verticalDistance)) {
      return;
    }
    this.move(horizontalDistance < 0 ? 1 : -1);
  }

  cancelDrag() {
    this.dragStart = null;
  }

  ensureSelectedCamera() {
    if (!this.cameras.some(camera => camera.id === this.selectedCameraId)) {
      this.selectedCameraId = this.cameras[0]?.id || null;
    }
  }

  selectedCamera() {
    return this.cameras.find(camera => camera.id === this.selectedCameraId) || null;
  }

  updateControls() {
    this.layoutControl.querySelectorAll("[data-camera-layout]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.cameraLayout === this.displayMode));
    });
    const hasCarousel = this.displayMode === "single" && this.cameras.length > 1;
    this.carouselNavigation.hidden = !hasCarousel;
    const index = this.cameras.findIndex(camera => camera.id === this.selectedCameraId);
    this.carouselPosition.textContent = hasCarousel
      ? this.text("cameraPosition", {current: index + 1, total: this.cameras.length})
      : "";
    const label = this.text(this.expanded ? "exitWideCameraView" : "expandCameraView");
    this.fullscreenButton.setAttribute("aria-label", label);
    this.fullscreenButton.title = label;
    this.fullscreenButton.setAttribute("aria-pressed", String(this.expanded));
  }
}

