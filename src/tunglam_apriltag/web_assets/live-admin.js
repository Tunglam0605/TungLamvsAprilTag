/** Isolated Live camera commissioning. Imported only by the Live Monitor UI. */

export function cameraFormToPayload(fields) {
  const camera = {
    id: String(fields.id ?? "").trim(),
    label: String(fields.label ?? "").trim(),
    zone: String(fields.zone ?? "").trim(),
    resolution_mode: fields.resolution_mode,
    width: Number(fields.width),
    height: Number(fields.height),
    fps: Number(fields.fps),
    onvif_port: Number(fields.onvif_port),
    enabled: fields.enabled === true,
    ptz_enabled: fields.ptz_enabled === true,
  };
  const source = String(fields.source ?? "").trim();
  if (source) camera.source = source;
  return camera;
}

export function cameraSummary(camera) {
  const name = String(camera.label || camera.id || "");
  const status = camera.enabled ? "Đang bật" : "Đã tắt";
  const fps = Number(camera.fps) || 0;
  const ptz = camera.ptz_enabled ? " · PTZ" : "";
  return `${name} · ${status} · ${fps} FPS${ptz}`;
}

export class LiveAdminPanel {
  constructor({api, onSaved, onError}) {
    this.api = api;
    this.onSaved = onSaved;
    this.onError = onError;
    this.admin = false;
    this.revision = null;
    this.cameras = [];
    this.selectedId = null;
    this.root = document.getElementById("admin-panel");
    this.list = document.getElementById("admin-camera-list");
    this.form = document.getElementById("admin-camera-form");
    this.status = document.getElementById("admin-settings-status");
    this.form.addEventListener("submit", event => {
      event.preventDefault();
      this.save();
    });
    document.getElementById("admin-camera-add").addEventListener("click", () => this.edit(null));
    document.getElementById("admin-camera-refresh").addEventListener("click", () => this.refresh());
    document.getElementById("admin-camera-cancel").addEventListener("click", () => this.closeForm());
    document.getElementById("admin-camera-delete").addEventListener("click", () => this.remove());
    document.getElementById("admin-camera-resolution").addEventListener("change", event => {
      const [width, height] = event.target.value.split("x").map(Number);
      this.field("width").value = width;
      this.field("height").value = height;
    });
  }

  field(name) {
    return this.form.elements.namedItem(name);
  }

  setAdmin(admin) {
    if (this.admin === admin) return;
    this.admin = admin;
    if (!admin) {
      this.root.hidden = true;
      this.closeForm();
      this.list.replaceChildren();
      this.cameras = [];
      this.revision = null;
      this.status.textContent = "";
    }
  }

  async toggle() {
    if (!this.admin) return;
    this.root.hidden = !this.root.hidden;
    if (!this.root.hidden) await this.refresh();
  }

  async refresh() {
    if (!this.admin) return;
    try {
      const response = await this.api("/api/admin/cameras");
      if (!this.admin) return;
      this.revision = response.revision;
      this.cameras = Array.isArray(response.cameras) ? response.cameras : [];
      this.render();
      this.status.textContent = `${this.cameras.length} camera · Bản cấu hình ${this.revision}`;
    } catch (error) {
      if (error.status === 401 || error.status === 403) this.setAdmin(false);
      this.onError("Không tải được cấu hình camera. Vui lòng đăng nhập lại quyền quản trị.");
    }
  }

  render() {
    const rows = this.cameras.map(camera => {
      const row = document.createElement("div");
      row.className = "live-admin-row";
      const heading = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = camera.label || camera.id;
      const detail = document.createElement("span");
      detail.textContent = `${camera.id} · ${camera.zone || "Live"} · ${camera.enabled ? "Đang bật" : "Đã tắt"} · ${camera.fps} FPS${camera.ptz_enabled ? " · PTZ" : ""}`;
      heading.append(title, detail);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button secondary";
      button.textContent = "Cấu hình";
      button.addEventListener("click", () => this.edit(camera.id));
      row.append(heading, button);
      return row;
    });
    this.list.replaceChildren(...rows);
  }

  edit(cameraId) {
    if (!this.admin) return;
    const camera = this.cameras.find(item => item.id === cameraId);
    this.selectedId = camera?.id || null;
    this.form.reset();
    const defaults = {
      id: "", label: "", zone: "Live", resolution_mode: "auto",
      width: 3840, height: 2160, fps: 15, onvif_port: 80,
      enabled: true, ptz_enabled: false,
    };
    const data = {...defaults, ...(camera || {})};
    for (const key of ["id", "label", "zone", "resolution_mode", "width", "height", "fps", "onvif_port"]) {
      this.field(key).value = String(data[key]);
    }
    this.field("enabled").checked = Boolean(data.enabled);
    this.field("ptz_enabled").checked = Boolean(data.ptz_enabled);
    this.field("id").readOnly = Boolean(camera);
    this.field("source").value = "";
    this.field("source").required = !camera;
    this.field("source").placeholder = camera
      ? "Để trống nếu giữ nguyên URL/mật khẩu hiện có"
      : "rtsp://camera/... (bắt buộc cho camera mới)";
    const resolution = document.getElementById("admin-camera-resolution");
    resolution.value = `${data.width}x${data.height}`;
    document.getElementById("admin-camera-form-title").textContent =
      camera ? `Cấu hình · ${camera.label || camera.id}` : "Thêm camera Live";
    document.getElementById("admin-camera-delete").hidden = !camera;
    this.form.hidden = false;
    this.field("label").focus();
  }

  closeForm() {
    this.form.hidden = true;
    this.form.reset();
    this.selectedId = null;
    this.field("source").value = "";
  }

  formValues() {
    return cameraFormToPayload({
      id: this.field("id").value,
      label: this.field("label").value,
      zone: this.field("zone").value,
      resolution_mode: this.field("resolution_mode").value,
      width: this.field("width").value,
      height: this.field("height").value,
      fps: this.field("fps").value,
      onvif_port: this.field("onvif_port").value,
      enabled: this.field("enabled").checked,
      ptz_enabled: this.field("ptz_enabled").checked,
      source: this.field("source").value,
    });
  }

  async persist(cameras) {
    if (!this.admin || !Number.isInteger(this.revision)) return;
    const button = this.form.querySelector("[type=submit]");
    button.disabled = true;
    try {
      await this.api("/api/admin/cameras", {
        method: "POST",
        body: JSON.stringify({revision: this.revision, cameras}),
      });
      this.closeForm();
      await this.refresh();
      await this.onSaved();
    } catch (error) {
      if (error.status === 403 || error.status === 401) this.setAdmin(false);
      if (error.status === 409) {
        this.closeForm();
        await this.refresh();
      }
      this.onError(error.status === 409
        ? "Cấu hình đã thay đổi. Em đã tải bản mới; vui lòng sửa lại."
        : `Lưu cấu hình thất bại: ${error.message}`);
    } finally {
      button.disabled = false;
    }
  }

  save() {
    if (!this.admin) return;
    const edited = this.formValues();
    const records = this.cameras.map(camera => cameraFormToPayload(camera));
    const index = records.findIndex(camera => camera.id === this.selectedId);
    if (index < 0) records.push(edited);
    else records[index] = edited;
    this.persist(records);
  }

  remove() {
    if (!this.admin || !this.selectedId) return;
    const camera = this.cameras.find(item => item.id === this.selectedId);
    if (!camera || !window.confirm(`Xóa camera "${camera.label || camera.id}" khỏi hệ thống Live? Camera sẽ ngừng hoạt động.`)) {
      return;
    }
    this.persist(this.cameras
      .filter(item => item.id !== this.selectedId)
      .map(cameraFormToPayload));
  }
}
