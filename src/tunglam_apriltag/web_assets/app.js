import {api, fetchImage} from "./api.js";
import {CameraAccess} from "./camera-access.js";
import {CameraDetail} from "./camera-detail.js";
import {CameraDirectory} from "./camera-directory.js";
import {CameraStreams} from "./camera-stream.js";
import {I18n} from "./i18n.js";
import {OverviewCameraView} from "./overview-camera-view.js";
import {WarehouseView} from "./warehouse.js";

const state = {
  config: {cameras: [], warehouse: {}},
  status: {cameras: [], warehouse: {}, recent_events: []},
  route: "overview",
  overviewMode: "cameras",
  connection: {
    attempted: false,
    online: false,
    lastUpdatedAt: null,
  },
};

const i18n = new I18n();
const text = (key, values) => i18n.text(key, values);
let toastTimer = null;
let refreshing = false;

function toast(message) {
  const element = document.getElementById("toast");
  clearTimeout(toastTimer);
  element.textContent = message;
  element.hidden = false;
  toastTimer = setTimeout(() => {
    element.hidden = true;
  }, 3200);
}

function setConfig(config) {
  state.config = config;
  directory.invalidate();
}

function routeFromHash() {
  const route = decodeURIComponent(location.hash.replace(/^#\/?/, ""));
  if (!route) return "overview";
  if (["overview", "cameras", "warehouse", "events", "camera/new"].includes(route)) {
    return route;
  }
  if (route.startsWith("camera/")) return route;
  return "overview";
}

function navigate(route, {replace = false} = {}) {
  const hash = `#/${route}`;
  if (replace) history.replaceState(null, "", hash);
  else if (location.hash !== hash) history.pushState(null, "", hash);
  showRoute(route);
}

const streams = new CameraStreams({
  getConfig: () => state.config,
  text,
  onOpenCamera: cameraId => navigate(`camera/${encodeURIComponent(cameraId)}`),
});

const overviewCameras = new OverviewCameraView({
  panel: document.getElementById("overviewCameraPanel"),
  grid: document.getElementById("overviewGrid"),
  layoutControl: document.getElementById("cameraLayoutControl"),
  carouselNavigation: document.getElementById("overviewCarouselNav"),
  carouselPosition: document.getElementById("overviewCarouselPosition"),
  fullscreenButton: document.getElementById("overviewFullscreen"),
  streams,
  text,
});

const directory = new CameraDirectory({
  host: document.getElementById("cameraDirectory"),
  text,
  onOpenCamera: cameraId => navigate(`camera/${encodeURIComponent(cameraId)}`),
});

const warehouse = new WarehouseView({
  getConfig: () => state.config,
  setConfig,
  request: api,
  text,
  toast,
});

const detail = new CameraDetail({
  getConfig: () => state.config,
  setConfig,
  getStatus: () => state.status,
  request: api,
  fetchImage,
  text,
  toast,
  streams,
  refreshStatus,
  navigate,
});

const cameraAccess = new CameraAccess({
  request: api,
  text,
  onUnlocked: config => {
    setConfig(config);
    showRoute(state.route);
  },
});

function showRoute(route) {
  state.route = route;
  const requestedView = route.startsWith("camera/") ? "camera" : route;
  const requiresCameraAccess = requestedView === "cameras" || requestedView === "camera";
  const viewName = requiresCameraAccess && !cameraAccess.authorized
    ? "camera-access"
    : requestedView;
  document.querySelectorAll("[data-view]").forEach(view => {
    view.hidden = view.dataset.view !== viewName;
  });
  document.querySelectorAll("[data-route]").forEach(button => {
    const selected = button.dataset.route === requestedView
      || (requestedView === "camera" && button.dataset.route === "cameras");
    button.classList.toggle("active", selected);
    if (selected) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  if (viewName === "camera-access") cameraAccess.show();
  if (viewName !== "camera") detail.suspendPreview();
  if (route === "warehouse") warehouse.renderEditor();
  if (viewName === "camera") {
    const cameraId = route === "camera/new"
      ? null
      : decodeURIComponent(route.slice("camera/".length));
    detail.open(cameraId);
  }
  renderCurrentView();
  document.getElementById("main").focus({preventScroll: true});
}

function renderCurrentView() {
  renderMetrics();
  renderOverview();
  directory.render(state.config.cameras, state.status.cameras || []);
  warehouse.updateStates(state.status.warehouse);
  if (state.route === "events") renderEvents();
  if (state.route.startsWith("camera/")) detail.updateRuntime();
}

function renderMetrics() {
  const cameras = state.status.cameras || [];
  const warehouseMatrix = state.status.warehouse?.matrix || [];
  document.getElementById("metricCameras").textContent = String(cameras.length);
  document.getElementById("metricOnline").textContent = String(
    cameras.filter(camera => camera.state === "online").length,
  );
  document.getElementById("metricEmptySlots").textContent = String(
    warehouseMatrix.reduce(
      (total, row) => total + row.filter(slotState => slotState === "EMPTY").length,
      0,
    ),
  );
}

function renderOverview() {
  const cameraPanel = document.getElementById("overviewCameraPanel");
  const warehousePanel = document.getElementById("overviewWarehousePanel");
  const showCameras = state.overviewMode === "cameras";
  cameraPanel.hidden = !showCameras;
  warehousePanel.hidden = showCameras;
  document.querySelectorAll("[data-overview-mode]").forEach(button => {
    const selected = button.dataset.overviewMode === state.overviewMode;
    button.setAttribute("aria-pressed", String(selected));
  });
  if (!showCameras || state.route !== "overview") {
    overviewCameras.suspend();
  } else {
    overviewCameras.render(state.status.cameras || []);
  }
  if (!showCameras) {
    warehouse.renderOverview(state.status.warehouse);
  }
}

function renderEvents() {
  const host = document.getElementById("eventList");
  const events = state.status.recent_events || [];
  if (!events.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = text("noEvents");
    host.replaceChildren(empty);
    return;
  }
  host.replaceChildren(...events.map(event => {
    const row = document.createElement("div");
    row.className = "event-row";
    const time = document.createElement("time");
    time.dateTime = new Date(event.observed_at * 1000).toISOString();
    time.textContent = new Date(event.observed_at * 1000).toLocaleString(
      i18n.language === "vi" ? "vi-VN" : "en-US",
    );
    const source = document.createElement("span");
    source.textContent = `${event.zone} · ${event.camera_label}`;
    const tag = document.createElement("strong");
    tag.textContent = `ID ${event.tag_id}`;
    row.append(time, source, tag);
    return row;
  }));
}

function updateConnectionUi() {
  const indicator = document.getElementById("connectionState");
  const updated = document.getElementById("lastUpdated");
  if (!state.connection.attempted) {
    indicator.className = "connection-pill connecting";
    indicator.textContent = text("connecting");
    updated.textContent = "";
    return;
  }
  indicator.className = `connection-pill ${state.connection.online ? "online" : "offline"}`;
  indicator.textContent = text(state.connection.online ? "serverOnline" : "serverOffline");
  if (!state.connection.lastUpdatedAt) {
    updated.textContent = "";
    return;
  }
  const seconds = Math.max(
    0,
    Math.floor((Date.now() - state.connection.lastUpdatedAt) / 1000),
  );
  updated.textContent = seconds < 2
    ? text("updatedNow")
    : text("updatedSeconds", {seconds});
}

async function refreshStatus() {
  if (refreshing) return;
  refreshing = true;
  try {
    state.status = await api("/api/status");
    state.connection.online = true;
    state.connection.lastUpdatedAt = Date.now();
    renderCurrentView();
  } catch (error) {
    state.connection.online = false;
    if (!state.connection.lastUpdatedAt) state.connection.lastUpdatedAt = Date.now();
    console.error(error);
  } finally {
    state.connection.attempted = true;
    refreshing = false;
    updateConnectionUi();
  }
}

function applyLanguage() {
  i18n.apply();
  document.getElementById("mainNavigation").setAttribute(
    "aria-label",
    text("mainNavigation"),
  );
  document.getElementById("refreshButton").setAttribute("aria-label", text("refresh"));
  directory.invalidate();
  overviewCameras.applyLanguage();
  if (state.route === "warehouse") warehouse.renderEditor();
  detail.applyLanguage();
  cameraAccess.applyLanguage();
  renderCurrentView();
  updateConnectionUi();
}

document.getElementById("mainNavigation").addEventListener("click", event => {
  const button = event.target.closest("[data-route]");
  if (button) navigate(button.dataset.route);
});
document.getElementById("overviewMode").addEventListener("click", event => {
  const button = event.target.closest("[data-overview-mode]");
  if (!button) return;
  state.overviewMode = button.dataset.overviewMode;
  renderOverview();
});
document.getElementById("addCameraButton").addEventListener(
  "click",
  () => navigate("camera/new"),
);
document.querySelectorAll("[data-language-button]").forEach(button => {
  button.addEventListener("click", () => {
    i18n.toggleLanguage();
    applyLanguage();
  });
});
document.querySelectorAll("[data-theme-button]").forEach(button => {
  button.addEventListener("click", () => {
    i18n.toggleTheme();
    i18n.apply();
  });
});
document.getElementById("refreshButton").addEventListener("click", refreshStatus);
document.querySelectorAll("[data-logout-button]").forEach(button => {
  button.addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", {method: "POST", body: "{}"});
    } finally {
      location.replace("/");
    }
  });
});
window.addEventListener("hashchange", () => showRoute(routeFromHash()));
window.addEventListener("camera-admin-required", async () => {
  cameraAccess.lock();
  try {
    setConfig(await api("/api/config"));
  } catch (error) {
    console.error(error);
  }
  if (state.route === "cameras" || state.route.startsWith("camera/")) {
    showRoute(state.route);
  }
});

async function boot() {
  applyLanguage();
  updateConnectionUi();
  try {
    await cameraAccess.check();
    setConfig(await api("/api/config"));
    await refreshStatus();
    navigate(routeFromHash(), {replace: true});
  } catch (error) {
    console.error(error);
  }
  setInterval(() => {
    updateConnectionUi();
    if (!document.hidden) refreshStatus();
  }, 1000);
}

boot();
