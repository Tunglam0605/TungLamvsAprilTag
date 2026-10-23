import {CameraStreams} from "./camera-stream.js";
import {I18n} from "./i18n.js";
import {liveApi, mapLiveCameras, shouldAutoPlayLive} from "./live-adapter.js";

const el = id => document.getElementById(id);
const i18n = new I18n();
const cameraHost = el("overviewGrid");
const state = {
  authenticated: false,
  admin: false,
  running: false,
  configured: [],
  cameras: [],
  signature: "",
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

function showAuth(required) {
  el("signin").hidden = !required;
  el("dashboard").hidden = required;
  el("logout").hidden = required;
  el("logout-mobile").hidden = required;
  state.authenticated = !required;
  if (required) {
    streams.suspend(cameraHost);
    state.signature = "";
    state.configured = [];
    state.cameras = [];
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
      && shouldAutoPlayLive(state.cameras[index], state.layout, index, state.selected)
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
  el("engine-label").textContent = `Engine: ${state.running ? "Đang chạy" : "Đã dừng"} · ${online}/${state.configured.length} camera trực tuyến`;
  el("connection-pill").textContent = state.running ? "Live đang chạy" : "Engine đã dừng";
  el("connection-pill").className = "connection-pill " + (state.running ? "online" : "offline");
  el("engine-toggle").hidden = !state.admin;
  el("engine-toggle").textContent = state.running ? "Dừng engine" : "Bật engine";
}

async function refresh() {
  if (!state.authenticated || refreshInFlight) return;
  refreshInFlight = true;
  try {
    const [status, result] = await Promise.all([liveApi("/api/status"), liveApi("/api/cameras")]);
    const wasRunning = state.running;
    const previousStateById = new Map(state.cameras.map(camera => [camera.id, camera.state]));
    state.running = status.engine?.state === "RUNNING";
    state.admin = Boolean(status.admin);
    const {config, cameras} = mapLiveCameras(
      result.cameras || [], status.cameras || [], state.running,
    );
    state.configured = config;
    state.cameras = cameras;
    const signature = config.map(camera =>
      [camera.id, camera.label, camera.ptz_enabled, camera.zone].join(":")
    ).join("|");
    const changed = state.signature !== signature;
    state.signature = signature;
    streams.renderGrid(cameraHost, cameras);
    if (wasRunning && !state.running) streams.suspend(cameraHost);
    if (state.running && (changed || !wasRunning)) {
      cameras.filter(camera => camera.state === "online").forEach(camera => {
        if (!streams.isActive(cameraHost, camera.id)) streams.setActive(cameraHost, camera.id, true);
      });
    }
    if (state.running) {
      cameras.forEach((camera, index) => {
        if (previousStateById.get(camera.id) !== "online" && camera.state === "online") {
          if (streams.isActive(cameraHost, camera.id)) {
            if (wasRunning && !changed) streams.reload(cameraHost, camera.id);
          }
          else if (shouldAutoPlayLive(camera, state.layout, index, state.selected)) {
            streams.setActive(cameraHost, camera.id, true);
          }
        }
      });
    }
    updateSummary();
    applyLayout();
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
    state.admin = Boolean(response.admin);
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
  state.selected = (state.selected - 1 + state.cameras.length) % (state.cameras.length || 1);
  applyLayout(true);
});
el("next-camera").addEventListener("click", () => {
  state.selected = (state.selected + 1) % (state.cameras.length || 1);
  applyLayout(true);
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
