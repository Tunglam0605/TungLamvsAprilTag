import {api, fetchImage} from "./api.js";
import {CameraAccess} from "./camera-access.js";
import {CameraDetail} from "./camera-detail.js";
import {CameraDirectory} from "./camera-directory.js";
import {CameraStreams} from "./camera-stream.js";
import {I18n} from "./i18n.js";
import {OutputIntegration} from "./integration.js";
import {OverviewCameraView} from "./overview-camera-view.js";
import {WarehouseView} from "./warehouse.js";

/**
 * Điểm khởi động của WebUI dạng single-page application.
 *
 * Module giữ snapshot cấu hình/trạng thái mới nhất, điều hướng bằng hash và
 * phối hợp các view chuyên trách. `/api/status` được polling tuần tự để không
 * tạo nhiều request chồng nhau khi server hoặc mạng phản hồi chậm.
 */
const state = {
  config: {cameras: [], warehouse: {}},
  status: {cameras: [], warehouse: {}},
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
const confirmationDialog = document.getElementById("confirmationDialog");
const confirmationTitle = document.getElementById("confirmationDialogTitle");
const confirmationMessage = document.getElementById("confirmationDialogMessage");
const confirmationCancel = document.getElementById("confirmationDialogCancel");
const confirmationAccept = document.getElementById("confirmationDialogAccept");
let pendingConfirmation = null;
let confirmationReturnFocus = null;

function settleConfirmation(accepted) {
  if (!pendingConfirmation) return;
  const resolve = pendingConfirmation;
  const returnFocus = confirmationReturnFocus;
  pendingConfirmation = null;
  confirmationReturnFocus = null;
  if (confirmationDialog.open) confirmationDialog.close();
  resolve(accepted);
  if (returnFocus instanceof HTMLElement && returnFocus.isConnected) {
    returnFocus.focus({preventScroll: true});
  }
}

/** Show a branded, keyboard-accessible replacement for the browser confirm box. */
function confirmAction({title, message, confirmLabel, tone = "danger"}) {
  if (pendingConfirmation) settleConfirmation(false);
  confirmationTitle.textContent = title;
  confirmationMessage.textContent = message;
  confirmationCancel.textContent = text("cancelAction");
  confirmationAccept.textContent = confirmLabel;
  confirmationDialog.dataset.tone = tone;
  confirmationAccept.className = `button confirmation-dialog-accept ${tone}`;
  confirmationReturnFocus = document.activeElement;
  const result = new Promise(resolve => {
    pendingConfirmation = resolve;
  });
  confirmationDialog.showModal();
  requestAnimationFrame(() => confirmationCancel.focus({preventScroll: true}));
  return result;
}

confirmationCancel.addEventListener("click", () => settleConfirmation(false));
confirmationAccept.addEventListener("click", () => settleConfirmation(true));
confirmationDialog.addEventListener("cancel", event => {
  event.preventDefault();
  settleConfirmation(false);
});
confirmationDialog.addEventListener("click", event => {
  if (event.target === confirmationDialog) settleConfirmation(false);
});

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
  // Route không hợp lệ luôn quay về Tổng quan thay vì dựng selector tùy ý từ hash.
  const route = decodeURIComponent(location.hash.replace(/^#\/?/, ""));
  if (!route) return "overview";
  if (["overview", "cameras", "warehouse", "integration", "camera/new"].includes(route)) {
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

const integration = new OutputIntegration({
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
  confirmAction,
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
  // Các trang có URL/credential camera và MQTT cần lớp quyền quản trị thứ hai.
  const requiresCameraAccess = requestedView === "cameras"
    || requestedView === "camera"
    || requestedView === "integration";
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
  if (viewName === "integration") integration.open();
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
  // Mỗi view tự tối ưu render; hàm này chỉ phân phối snapshot state hiện tại.
  renderMetrics();
  renderOverview();
  directory.render(state.config.cameras, state.status.cameras || []);
  warehouse.updateStates(state.status.warehouse);
  if (state.route.startsWith("camera/")) {
    if (document.hidden) detail.pausePreview();
    else detail.updateRuntime();
  }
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
  } else if (document.hidden) {
    overviewCameras.pause();
  } else {
    overviewCameras.render(state.status.cameras || []);
  }
  if (!showCameras) {
    warehouse.renderOverview(state.status.warehouse);
  }
}

function updateConnectionUi() {
  const indicator = document.getElementById("connectionState");
  if (!indicator) return;
  if (!state.connection.attempted) {
    indicator.className = "connection-pill connecting";
    indicator.textContent = text("connecting");
    return;
  }
  indicator.className = `connection-pill ${state.connection.online ? "online" : "offline"}`;
  indicator.textContent = text(state.connection.online ? "serverOnline" : "serverOffline");
}

async function refreshStatus() {
  // Cờ `refreshing` đảm bảo setInterval không tạo request chồng khi mạng chậm.
  if (refreshing) return;
  refreshing = true;
  try {
    if (!state.config?.cameras?.length) {
      try {
        const config = await api("/api/config");
        setConfig(config);
      } catch (err) {
        console.debug("Config load retry:", err);
      }
    }
    const status = await api("/api/status");
    state.status = status;
    state.connection.online = true;
    state.connection.lastUpdatedAt = Date.now();
    lastStatusPollTime = Date.now();
  } catch (error) {
    state.connection.online = false;
    if (!state.connection.lastUpdatedAt) state.connection.lastUpdatedAt = Date.now();
    console.error(error);
    return;
  } finally {
    state.connection.attempted = true;
    refreshing = false;
    updateConnectionUi();
  }
  // Rendering errors must not be reported as a network/server failure.
  renderCurrentView();
}

function applyLanguage() {
  i18n.apply();
  document.getElementById("mainNavigation").setAttribute(
    "aria-label",
    text("mainNavigation"),
  );
  const refreshBtn = document.getElementById("refreshButton");
  if (refreshBtn) refreshBtn.setAttribute("aria-label", text("refresh"));
  directory.invalidate();
  overviewCameras.applyLanguage();
  if (state.route === "warehouse") warehouse.renderEditor();
  if (state.route === "integration") integration.applyLanguage();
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
const refreshButtonElement = document.getElementById("refreshButton");
if (refreshButtonElement) refreshButtonElement.addEventListener("click", refreshStatus);
let sseSource = null;
let lastSseMessageTime = 0;
let lastStatusPollTime = 0;

/** Keep engineering views responsive without polling at 1 Hz everywhere. */
function activeStatusPollIntervalMs() {
  if (state.route.startsWith("camera/") || state.route === "cameras") return 1000;
  if (state.route === "overview" && state.overviewMode === "cameras") return 2000;
  return 10000;
}

function setupEventSource() {
  if (typeof window.EventSource === "undefined") {
    return;
  }
  if (sseSource) {
    try {
      sseSource.close();
    } catch {
      // Ignore close error
    }
    sseSource = null;
  }
  try {
    const source = new EventSource("/api/v1/events/status");
    source.addEventListener("status", event => {
      try {
        const status = JSON.parse(event.data);
        state.status = status;
        state.connection.online = true;
        state.connection.attempted = true;
        state.connection.lastUpdatedAt = Date.now();
        lastSseMessageTime = Date.now();
        updateConnectionUi();
        renderCurrentView();
      } catch (err) {
        console.error("SSE JSON parse error:", err);
      }
    });
    source.addEventListener("heartbeat", () => {
      lastSseMessageTime = Date.now();
    });
    source.onopen = () => {
      lastSseMessageTime = Date.now();
    };
    source.onerror = () => {
      // EventSource tự động reconnect. Khi mất kết nối SSE, polling fallback sẽ duy trì cập nhật.
      lastSseMessageTime = 0;
    };
    sseSource = source;
  } catch (err) {
    console.debug("SSE initialization failed:", err);
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    overviewCameras.pause();
    detail.pausePreview();
    return;
  }
  if (!sseSource || sseSource.readyState === EventSource.CLOSED) {
    setupEventSource();
  }
  refreshStatus();
  renderCurrentView();
});
window.addEventListener("pagehide", () => {
  if (sseSource) {
    try {
      sseSource.close();
    } catch {
      // Ignore close error
    }
    sseSource = null;
  }
  overviewCameras.pause();
  detail.pausePreview();
});
document.querySelectorAll("[data-logout-button]").forEach(button => {
  button.addEventListener("click", async () => {
    if (sseSource) {
      try {
        sseSource.close();
      } catch {
        // Ignore close error
      }
      sseSource = null;
    }
    try {
      await api("/api/auth/logout", {method: "POST", body: "{}"});
    } finally {
      location.replace("/login");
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
  // Xác định quyền camera trước khi tải config để server tự redaction đúng phạm vi.
  applyLanguage();
  updateConnectionUi();
  try {
    await cameraAccess.check();
  } catch (err) {
    console.debug("Camera access check:", err);
  }
  try {
    const config = await api("/api/config");
    setConfig(config);
  } catch (err) {
    console.warn("Initial config fetch:", err);
  }
  try {
    await refreshStatus();
  } catch (err) {
    console.warn("Initial status fetch:", err);
  }
  try {
    navigate(routeFromHash(), {replace: true});
  } catch (err) {
    console.warn("Initial navigation:", err);
  }
  setupEventSource();
  setInterval(() => {
    updateConnectionUi();
    if (document.hidden) return;
    // Advance the authoritative backend age locally; this creates no HTTP load.
    warehouse.tickDurations();
    // Nếu SSE đang kết nối ổn định (nhận tin trong 20s qua), bỏ qua polling HTTP
    const sseHealthy =
      sseSource &&
      sseSource.readyState === EventSource.OPEN &&
      Date.now() - lastSseMessageTime < 20000;
    // Camera/debug views need fresh FPS and diagnostic values. Warehouse state
    // changes still arrive immediately by SSE and its timer advances locally.
    const reconciliationDue =
      Date.now() - lastStatusPollTime >= activeStatusPollIntervalMs();
    if (!sseHealthy || reconciliationDue) {
      refreshStatus();
    }
  }, 1000);
}

boot();
