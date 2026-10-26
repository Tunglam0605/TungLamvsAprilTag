import {CameraStreams} from "./camera-stream.js";
import {I18n} from "./i18n.js";
import {LiveAdminPanel} from "./live-admin.js";
import {liveApi, mapLiveCameras, shouldAutoPlayLive, parseHiddenLiveCameras, visibleLiveCameras, releaseHiddenLiveStreams} from "./live-adapter.js";

const el = id => document.getElementById(id);
const i18n = new I18n();
const cameraHost = el("overviewGrid");
const CAMERA_VISIBILITY_KEY = "aubot_live_hidden_camera_ids";
function loadHiddenIds() {
  try { return parseHiddenLiveCameras(localStorage.getItem(CAMERA_VISIBILITY_KEY)); }
  catch (_) { return []; }
}
const state = {
  authenticated: false,
  admin: false,
  running: false,
  configured: [],
  cameras: [],
  visibleCameras: [],
  hiddenIds: new Set(loadHiddenIds()),
  pickerSignature: null,
  layout: "grid",
  selected: 0,
};
const text = (key, values) => i18n.text(key, values);
let refreshInFlight = false;
const streams = new CameraStreams({
  getConfig: () => ({cameras: state.configured}),
  text,
  onOpenCamera: () => {},
  canConfigure: () => false,
  ptzRequest: (path, options) => liveApi(path, options).catch(error => {
    if (error.status === 401) showAuth(true);
    throw error;
  }),
});

function notice(message = "", failure = false) {
  const target = el("notice");
  target.textContent = message;
  target.classList.toggle("is-error", failure);
}

const adminPanel = new LiveAdminPanel({
  api: liveApi,
  onSaved: refresh,
  onError: message => notice(message, true),
});

function setAdminRole(admin) {
  state.admin = Boolean(admin);
  adminPanel.setAdmin(state.admin);
  el("live-role-label").textContent = state.admin ? "Quản trị viên" : "Người xem";
  el("admin-unlock-toggle").hidden = state.admin;
  el("admin-settings-toggle").hidden = !state.admin;
  el("admin-lock").hidden = !state.admin;
  el("engine-toggle").hidden = !state.admin;
  if (state.admin) {
    el("admin-unlock-form").hidden = true;
    el("admin-code").value = "";
    el("admin-unlock-error").textContent = "";
  }
}

function showAuth(required) {
  el("signin").hidden = !required;
  el("dashboard").hidden = required;
  el("logout").hidden = required;
  el("logout-mobile").hidden = required;
  state.authenticated = !required;
  if (required) {
    setAdminRole(false);
    el("admin-unlock-form").hidden = true;
    el("admin-code").value = "";
    streams.suspend(cameraHost);
    state.configured = [];
    state.cameras = [];
    state.visibleCameras = [];
    state.pickerSignature = null;
    el("connection-pill").textContent = "Chưa đăng nhập";
    el("connection-pill").className = "connection-pill offline";
  }
}

function applyLayout(activateVisible = false) {
  const single = state.layout === "single";
  cameraHost.classList.toggle("camera-grid-single", single);
  el("single-nav").hidden = !single;
  const cards = [...cameraHost.querySelectorAll(".camera-card")];
  if (cards.length) state.selected = Math.max(0, Math.min(state.selected, cards.length - 1));
  cards.forEach((card, index) => {
    const visible = !single || index === state.selected;
    card.hidden = !visible;
    const cameraId = card.dataset.cameraId;
    if (!visible && streams.isActive(cameraHost, cameraId)) {
      streams.setActive(cameraHost, cameraId, false);
    } else if (visible && activateVisible && state.running
      && shouldAutoPlayLive(state.visibleCameras[index], state.layout, index, state.selected)
      && !streams.isActive(cameraHost, cameraId)) {
      streams.setActive(cameraHost, cameraId, true);
    }
  });
  el("single-position").textContent = cards.length ? `${state.selected + 1} / ${cards.length}` : "0 / 0";
  document.querySelectorAll("[data-live-layout]").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.liveLayout === state.layout));
  });
}

function updateSummary() {
  const online = state.cameras.filter(camera => camera.state === "online").length;
  el("metric-cameras").textContent = String(state.configured.length);
  el("metric-online").textContent = String(online);
  el("metric-ptz").textContent = String(state.configured.filter(camera => camera.ptz_enabled).length);
  el("engine-label").textContent = `Engine: ${state.running ? "Đang chạy" : "Đã dừng"} · ${online}/${state.configured.length} camera trực tuyến · ${state.visibleCameras.length} đang hiển thị`;
  el("live-empty").hidden = state.visibleCameras.length !== 0;
  el("camera-picker-toggle").textContent = `Chọn camera (${state.visibleCameras.length}/${state.configured.length})`;
  el("connection-pill").textContent = state.running ? "Live đang chạy" : "Engine đã dừng";
  el("connection-pill").className = "connection-pill " + (state.running ? "online" : "offline");
  el("engine-toggle").hidden = !state.admin;
  el("engine-toggle").textContent = state.running ? "Dừng engine" : "Bật engine";
}

function renderCameraPicker() {
  const signature = state.configured.map(camera => `${camera.id}:${camera.label}`).join("|");
  if (signature !== state.pickerSignature) {
    const items = state.configured.map(camera => {
      const item = document.createElement("label");
      item.className = "live-picker-item";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.dataset.liveCameraId = camera.id;
      const title = document.createElement("span");
      title.textContent = camera.label || camera.id;
      item.append(checkbox, title);
      return item;
    });
    el("camera-picker-list").replaceChildren(...items);
    state.pickerSignature = signature;
  }
  el("camera-picker-list").querySelectorAll("[data-live-camera-id]").forEach(checkbox => {
    checkbox.checked = !state.hiddenIds.has(checkbox.dataset.liveCameraId);
  });
}

function syncVisibleCards(autoplayNew = false) {
  const previous = state.visibleCameras;
  const selectedId = previous[state.selected]?.id;
  const visible = visibleLiveCameras(state.cameras, state.hiddenIds);
  releaseHiddenLiveStreams(streams, cameraHost, previous, visible);
  state.visibleCameras = visible;
  const matched = visible.findIndex(camera => camera.id === selectedId);
  state.selected = matched >= 0 ? matched : Math.min(state.selected, Math.max(visible.length - 1, 0));
  streams.renderGrid(cameraHost, visible);
  if (autoplayNew && state.running) {
    const existing = new Set(previous.map(camera => camera.id));
    visible.forEach((camera, index) => {
      if (!existing.has(camera.id) && shouldAutoPlayLive(camera, state.layout, index, state.selected)) {
        streams.setActive(cameraHost, camera.id, true);
      }
    });
  }
  applyLayout();
}

function selectCameras(hiddenIds) {
  state.hiddenIds = new Set(hiddenIds);
  try { localStorage.setItem(CAMERA_VISIBILITY_KEY, JSON.stringify([...state.hiddenIds])); }
  catch (_) { /* Browser storage can be restricted; keep current selection in memory. */ }
  syncVisibleCards(true);
  renderCameraPicker();
  updateSummary();
}

async function refresh() {
  if (!state.authenticated || refreshInFlight) return;
  refreshInFlight = true;
  try {
    const [status, result] = await Promise.all([liveApi("/api/status"), liveApi("/api/cameras")]);
    const wasRunning = state.running;
    const previousStateById = new Map(state.cameras.map(camera => [camera.id, camera.state]));
    state.running = status.engine?.state === "RUNNING";
    setAdminRole(Boolean(status.admin));
    const {config, cameras} = mapLiveCameras(
      result.cameras || [], status.cameras || [], state.running,
    );
    state.configured = config;
    state.cameras = cameras;
    if (wasRunning && !state.running) streams.suspend(cameraHost);
    syncVisibleCards(true);
    if (state.running && !wasRunning) {
      state.visibleCameras.forEach((camera, index) => {
        if (shouldAutoPlayLive(camera, state.layout, index, state.selected)
            && !streams.isActive(cameraHost, camera.id)) {
          streams.setActive(cameraHost, camera.id, true);
        }
      });
    } else if (state.running) {
      state.visibleCameras.forEach((camera, index) => {
        if (previousStateById.get(camera.id) !== "online" && camera.state === "online") {
          if (streams.isActive(cameraHost, camera.id)) {
            streams.reload(cameraHost, camera.id);
          } else if (shouldAutoPlayLive(camera, state.layout, index, state.selected)) {
            streams.setActive(cameraHost, camera.id, true);
          }
        }
      });
    }
    renderCameraPicker();
    updateSummary();
    if (status.engine?.error_code) notice(`Lỗi engine: ${status.engine.error_code}`, true);
    else if (cameras.some(camera => camera.state !== "online") && state.running) {
      notice("Một số camera đang mất kết nối hoặc chờ kết nối. Các luồng còn lại vẫn hoạt động.");
    } else notice("");
  } catch (error) {
    if (error.status === 401) {
      showAuth(true);
      return;
    }
    el("connection-pill").textContent = "Không kết nối";
    el("connection-pill").className = "connection-pill offline";
    notice(`Không cập nhật được dữ liệu: ${error.message}`, true);
  } finally {
    refreshInFlight = false;
  }
}

el("login-form").addEventListener("submit", async event => {
  event.preventDefault();
  el("login-error").textContent = "";
  try {
    const response = await liveApi("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({token: el("token").value}),
    });
    setAdminRole(Boolean(response.admin));
    el("token").value = "";
    showAuth(false);
    await refresh();
  } catch (error) {
    el("login-error").textContent = `Đăng nhập thất bại: ${error.message}`;
  }
});

async function logout() {
  await liveApi("/api/auth/logout", {method: "POST", body: "{}"}).catch(() => {});
  streams.suspend(cameraHost);
  showAuth(true);
}

el("admin-unlock-toggle").addEventListener("click", () => {
  el("admin-unlock-form").hidden = !el("admin-unlock-form").hidden;
  el("admin-unlock-error").textContent = "";
  if (!el("admin-unlock-form").hidden) el("admin-code").focus();
});
el("admin-unlock-cancel").addEventListener("click", () => {
  el("admin-unlock-form").hidden = true;
  el("admin-code").value = "";
  el("admin-unlock-error").textContent = "";
});
el("admin-unlock-form").addEventListener("submit", async event => {
  event.preventDefault();
  const code = el("admin-code").value;
  el("admin-code").value = "";
  try {
    await liveApi("/api/auth/admin/unlock", {
      method: "POST",
      body: JSON.stringify({token: code}),
    });
    setAdminRole(true);
    await adminPanel.toggle();
  } catch (error) {
    if (error.status === 401 && !state.authenticated) showAuth(true);
    else el("admin-unlock-error").textContent = "Mã quản trị không đúng hoặc đang bị giới hạn thử lại.";
  }
});
el("admin-lock").addEventListener("click", async () => {
  try {
    await liveApi("/api/auth/admin/lock", {method: "POST", body: "{}"});
    setAdminRole(false);
    notice("Đã khóa quyền quản trị. Bạn vẫn có thể xem và điều khiển PTZ.");
  } catch (error) {
    notice(`Không khóa được quyền quản trị: ${error.message}`, true);
  }
});
el("admin-settings-toggle").addEventListener("click", () => adminPanel.toggle());

el("logout").addEventListener("click", logout);
el("logout-mobile").addEventListener("click", logout);

el("engine-toggle").addEventListener("click", async () => {
  const button = el("engine-toggle");
  button.disabled = true;
  try {
    await liveApi("/api/engine", {
      method: "POST",
      body: JSON.stringify({enabled: !state.running}),
    });
    await refresh();
  } catch (error) {
    notice(`Không thay đổi được engine: ${error.message}`, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelectorAll("[data-live-layout]").forEach(button => {
  button.addEventListener("click", () => {
    state.layout = button.dataset.liveLayout;
    applyLayout(true);
  });
});
el("previous-camera").addEventListener("click", () => {
  state.selected = (state.selected - 1 + state.visibleCameras.length) % (state.visibleCameras.length || 1);
  applyLayout(true);
});
el("next-camera").addEventListener("click", () => {
  state.selected = (state.selected + 1) % (state.visibleCameras.length || 1);
  applyLayout(true);
});

el("camera-picker-toggle").addEventListener("click", () => {
  const panel = el("camera-picker-panel");
  panel.hidden = !panel.hidden;
  el("camera-picker-toggle").setAttribute("aria-expanded", String(!panel.hidden));
});
el("camera-picker-list").addEventListener("change", event => {
  const control = event.target;
  if (!control.matches("[data-live-camera-id]")) return;
  const hidden = new Set(state.hiddenIds);
  if (control.checked) hidden.delete(control.dataset.liveCameraId);
  else hidden.add(control.dataset.liveCameraId);
  selectCameras(hidden);
});
el("camera-show-all").addEventListener("click", () => selectCameras([]));
el("camera-hide-all").addEventListener("click", () => {
  selectCameras(state.configured.map(camera => camera.id));
});
el("live-quality").value = streams.previewQuality;
el("live-quality").addEventListener("change", event => {
  streams.setPreviewQuality(event.target.value);
});

el("theme-button").addEventListener("click", () => i18n.toggleTheme());
i18n.apply();
setInterval(refresh, 2000);
showAuth(true);
(async () => {
  // A valid Live session survives page reload independently of Warehouse cookies.
  try {
    await liveApi("/api/status");
    showAuth(false);
    await refresh();
  } catch (_) {
    showAuth(true);
  }
})();
