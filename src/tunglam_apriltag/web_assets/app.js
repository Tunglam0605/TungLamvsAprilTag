import {api, fetchImage} from "./api.js";
import {CameraAccess} from "./camera-access.js";
import {CameraDetail} from "./camera-detail.js";
import {CameraDirectory} from "./camera-directory.js";
import {CameraStreams} from "./camera-stream.js";
import {I18n} from "./i18n.js";
import {OutputIntegration} from "./integration.js";
import {OverviewCameraView} from "./overview-camera-view.js";
import {shouldRefreshStatusOnRouteActivation} from "./route-status.js";
import {WarehouseEngineControl} from "./runtime-toggle.js";
import {WarehouseView, countMisalignedSlots} from "./warehouse.js";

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
  identity: {authenticated: true, role: "operator", capabilities: new Set()},
  route: "warehouse",
  adminReturnRoute: null,
  connection: {
    attempted: false,
    online: false,
    lastUpdatedAt: null,
  },
};

const ROUTE_CAPABILITIES = {
  "warehouse-settings": "warehouse.write",
  cameras: "camera.configure",
  camera: "camera.configure",
  integration: "integration.write",
};
const OPERATOR_CAPABILITIES = [
  "public_history.read",
  "monitor.read",
  "video.read",
  "camera.ptz",
  "history.full_read",
  "qualification.read",
  "qualification.write",
];
const OPERATOR_CAMERA_KEYS = [
  "id",
  "label",
  "zone",
  "resolution_mode",
  "width",
  "height",
  "fps",
  "enabled",
  "role",
  "ptz_enabled",
];
let lastIdentityRefreshAt = 0;
let identityRefreshInFlight = false;
let operatorDowngradePromise = null;
let privilegeGeneration = 0;
let statusGeneration = 0;

function hasCapability(capability) {
  return state.identity.capabilities.has(capability);
}

function requiredCapabilityForRoute(route) {
  const view = route.startsWith("camera/") ? "camera" : route;
  return ROUTE_CAPABILITIES[view] || null;
}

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

const engineControl = new WarehouseEngineControl({
  root: document.getElementById("warehouseEngineControl"),
  stateChip: document.getElementById("warehouseEngineState"),
  switchButton: document.getElementById("warehouseEngineToggle"),
  request: api,
  text,
  confirmAction,
});

function cloneJsonValue(value, fallback) {
  try {
    return JSON.parse(JSON.stringify(value ?? fallback));
  } catch {
    return fallback;
  }
}

/** Drop every administrator-only field if a stale privileged response arrives. */
function projectOperatorConfig(config) {
  const source = config && typeof config === "object" ? config : {};
  return {
    schema_version: source.schema_version,
    tag_families: cloneJsonValue(
      Array.isArray(source.tag_families) ? source.tag_families : [],
      [],
    ),
    warehouse: cloneJsonValue(
      source.warehouse && typeof source.warehouse === "object" ? source.warehouse : {},
      {},
    ),
    cameras: (Array.isArray(source.cameras) ? source.cameras : []).map(camera => (
      Object.fromEntries(
        OPERATOR_CAMERA_KEYS
          .filter(key => Object.hasOwn(camera || {}, key))
          .map(key => [key, cloneJsonValue(camera[key], null)]),
      )
    )),
    slots: (Array.isArray(source.slots) ? source.slots : []).map(slot => ({
      id: slot.id,
      row: slot.row,
      column: slot.column,
      tag_id: slot.tag_id,
      enabled: slot.enabled,
      views: (Array.isArray(slot.views) ? slot.views : []).map(view => ({
        camera_id: view.camera_id,
      })),
    })),
  };
}

function setConfig(config) {
  state.config = hasCapability("camera.configure")
    ? config
    : projectOperatorConfig(config);
  directory.invalidate();
}

function routeFromHash() {
  // Route không hợp lệ luôn quay về Tổng quan thay vì dựng selector tùy ý từ hash.
  const route = decodeURIComponent(location.hash.replace(/^#\/?/, ""));
  if (!route) return "warehouse";
  if (["overview", "cameras", "warehouse", "warehouse-settings", "integration", "camera/new", "admin-access"].includes(route)) {
    return route;
  }
  if (route.startsWith("camera/")) return route;
  return "warehouse";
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
  canConfigure: () => hasCapability("camera.configure"),
  previewQualityControls: document.querySelectorAll("[data-preview-quality-select]"),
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
  getStatus: () => state.status,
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
  onUnlocked: async config => {
    await refreshIdentity();
    // Invalidate any operator request/event already in flight before accepting
    // the newly privileged config snapshot.
    privilegeGeneration += 1;
    statusGeneration += 1;
    closeEventSource();
    setConfig(config);
    // EventSource captures the Cookie header when it opens. Reconnect after
    // elevation so the status stream immediately receives the admin view
    // instead of alternating with the operator projection.
    setupEventSource();
    const destination = state.adminReturnRoute
      || (state.route === "admin-access" ? "warehouse" : state.route);
    state.adminReturnRoute = null;
    navigate(destination, {replace: true});
  },
});
function setIdentity(payload) {
  const capabilities = Array.isArray(payload?.capabilities) ? payload.capabilities : [];
  state.identity = {
    authenticated: payload?.authenticated !== false,
    role: payload?.role === "admin" ? "admin" : "operator",
    capabilities: new Set(capabilities.map(String)),
  };
  cameraAccess.authorized = hasCapability("camera.configure");
  engineControl.setCanControl(hasCapability("camera.configure"));
  updateRoleUi();
}

async function refreshIdentity() {
  lastIdentityRefreshAt = Date.now();
  const identity = await api("/api/v1/me");
  if (identity?.authenticated === false || identity?.role === "guest") {
    location.replace("/login");
    throw new Error("Authentication required");
  }
  setIdentity(identity);
  return identity;
}

function scrubAdminData() {
  privilegeGeneration += 1;
  statusGeneration += 1;
  closeEventSource();
  if (pendingConfirmation) settleConfirmation(false);
  // Remove capabilities synchronously. A response that was authorized before
  // the server-side lock must already be treated as untrusted on arrival.
  setIdentity({
    authenticated: true,
    role: "operator",
    capabilities: OPERATOR_CAPABILITIES,
  });
  cameraAccess.lock();
  overviewCameras.suspend();
  detail.clearPrivateState();
  integration.clearPrivateState();
  state.config = {cameras: [], warehouse: {}, slots: []};
  state.status = {cameras: [], warehouse: {}};
  directory.invalidate();
  document.getElementById("cameraDirectory").replaceChildren();
  warehouse.setMode("monitoring", false);
  renderCurrentView();
}

async function applyOperatorDowngrade(messageKey, {refreshRole = true} = {}) {
  if (operatorDowngradePromise) return operatorDowngradePromise;
  // Scrub synchronously before any network request so secrets/debug data do
  // not remain in memory or hidden DOM while the safe projection reloads.
  scrubAdminData();
  const requestPrivilegeGeneration = privilegeGeneration;
  const requestStatusGeneration = statusGeneration;
  operatorDowngradePromise = (async () => {
    try {
      if (refreshRole) await refreshIdentity();
      const [config, status] = await Promise.all([
        api("/api/config"),
        api("/api/status"),
      ]);
      if (
        requestPrivilegeGeneration !== privilegeGeneration
        || requestStatusGeneration !== statusGeneration
      ) return;
      setConfig(config);
      state.status = status;
      if (requiredCapabilityForRoute(state.route)) {
        navigate("warehouse", {replace: true});
      } else {
        showRoute(state.route);
      }
      renderCurrentView();
      if (messageKey) toast(text(messageKey));
    } catch (error) {
      if (requestPrivilegeGeneration === privilegeGeneration) {
        console.error("Operator downgrade reload:", error);
      }
    } finally {
      if (
        requestPrivilegeGeneration === privilegeGeneration
        && requestStatusGeneration === statusGeneration
      ) setupEventSource();
    }
  })();
  try {
    await operatorDowngradePromise;
  } finally {
    operatorDowngradePromise = null;
  }
}

async function reconcileAdminIdentity() {
  if (identityRefreshInFlight || state.identity.role !== "admin") return;
  identityRefreshInFlight = true;
  const wasAdmin = state.identity.role === "admin";
  try {
    await refreshIdentity();
    if (wasAdmin && state.identity.role !== "admin") {
      await applyOperatorDowngrade("adminAccessExpired", {refreshRole: false});
    }
  } catch (error) {
    console.debug("Identity reconciliation:", error);
    if (wasAdmin && state.identity.role === "admin") {
      // Elevated data expires fail-closed even when the identity endpoint is
      // temporarily unreachable; the operator can explicitly elevate again.
      await applyOperatorDowngrade("adminAccessExpired", {refreshRole: false});
    }
  } finally {
    identityRefreshInFlight = false;
  }
}

function updateRoleUi() {
  const isAdmin = state.identity.role === "admin";
  document.body.dataset.role = isAdmin ? "admin" : "operator";
  document.querySelectorAll("[data-required-capability]").forEach(element => {
    element.hidden = !hasCapability(element.dataset.requiredCapability);
  });
  const systemGroup = document.querySelector('[data-nav-group="system"]');
  if (systemGroup) {
    systemGroup.hidden = ![...document.querySelectorAll("[data-route][data-required-capability]")]
      .some(button => !button.hidden);
  }
  const roleShortKey = isAdmin ? "roleAdmin" : "roleOperator";
  const roleLongKey = isAdmin ? "roleAdminLong" : "roleOperatorLong";
  document.getElementById("accountRoleLabel").textContent = text(roleShortKey);
  document.getElementById("accountMenuRole").textContent = text(roleLongKey);
  document.getElementById("accountMenuButton").classList.toggle("is-admin", isAdmin);
  document.getElementById("accountElevateButton").hidden = isAdmin;
  document.getElementById("accountLockButton").hidden = !hasCapability("admin.lock");
  warehouse.setMode(
    state.route === "warehouse-settings" ? "settings" : "monitoring",
    hasCapability("warehouse.write"),
  );
}

function showRoute(route) {
  state.route = route;
  const requestedRoute = route.startsWith("camera/") ? "camera" : route;
  const requestedView = requestedRoute === "warehouse-settings" ? "warehouse" : requestedRoute;
  const requiredCapability = requiredCapabilityForRoute(route);
  const viewName = requestedView === "admin-access"
    || (requiredCapability && !hasCapability(requiredCapability))
    ? "camera-access"
    : requestedView;
  document.querySelectorAll("[data-view]").forEach(view => {
    view.hidden = view.dataset.view !== viewName;
  });
  document.querySelectorAll("[data-route]").forEach(button => {
    const selected = button.dataset.route === requestedRoute
      || (requestedView === "camera" && button.dataset.route === "cameras");
    button.classList.toggle("active", selected);
    if (selected) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  if (viewName === "camera-access") cameraAccess.show();
  if (viewName !== "camera") detail.deactivate();
  if (requestedView === "warehouse") {
    warehouse.setMode(
      route === "warehouse-settings" ? "settings" : "monitoring",
      hasCapability("warehouse.write"),
    );
    warehouse.renderEditor();
  }
  if (viewName === "integration") integration.open();
  if (viewName === "camera") {
    const cameraId = route === "camera/new"
      ? null
      : decodeURIComponent(route.slice("camera/".length));
    detail.open(cameraId);
  }
  renderCurrentView();
  // A route can be opened after the initial snapshot was captured while the
  // cameras were warming up. Fetch once now so an operator never has to F5
  // merely to replace the transient UNKNOWN grid with the current verdict.
  if (shouldRefreshStatusOnRouteActivation(viewName)) void refreshStatus();
  document.getElementById("main").focus({preventScroll: true});
}

function renderCurrentView() {
  // Mỗi view tự tối ưu render; hàm này chỉ phân phối snapshot state hiện tại.
  renderMetrics();
  renderOverview();
  if (hasCapability("camera.configure")) {
    directory.render(state.config.cameras, state.status.cameras || []);
  } else {
    document.getElementById("cameraDirectory").replaceChildren();
  }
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
  const misaligned = countMisalignedSlots(state.status.warehouse);
  document.getElementById("metricMisalignedSlots").textContent = String(misaligned);
  const alert = document.getElementById("warehouseAlerts");
  alert.hidden = misaligned === 0;
  document.getElementById("warehouseAlertsText").textContent = text(
    "warehouseAlignmentWarning",
    {count: misaligned},
  );
}

function renderOverview() {
  if (state.route !== "overview") {
    overviewCameras.suspend();
  } else if (document.hidden) {
    overviewCameras.pause();
  } else {
    overviewCameras.render(state.status.cameras || []);
  }
}

function updateConnectionUi() {
  const indicator = document.getElementById("connectionState");
  if (!indicator) return;
  if (!state.connection.attempted) {
    indicator.className = "connection-pill connecting";
    indicator.textContent = text("connecting");
    indicator.setAttribute("aria-label", indicator.textContent);
    return;
  }
  indicator.className = `connection-pill ${state.connection.online ? "online" : "offline"}`;
  indicator.textContent = text(state.connection.online ? "serverOnline" : "serverOffline");
  indicator.setAttribute("aria-label", indicator.textContent);
}

async function refreshStatus() {
  // Cờ `refreshing` đảm bảo setInterval không tạo request chồng khi mạng chậm.
  if (refreshing) return;
  refreshing = true;
  const requestGeneration = statusGeneration;
  try {
    if (!state.config?.cameras?.length) {
      try {
        const config = await api("/api/config");
        if (requestGeneration !== statusGeneration) return;
        setConfig(config);
      } catch (err) {
        if (requestGeneration === statusGeneration) {
          console.debug("Config load retry:", err);
        }
      }
    }
    const status = await api("/api/status");
    if (requestGeneration !== statusGeneration) return;
    state.status = status;
    state.connection.online = true;
    state.connection.lastUpdatedAt = Date.now();
    lastStatusPollTime = Date.now();
  } catch (error) {
    if (requestGeneration !== statusGeneration) return;
    state.connection.online = false;
    if (!state.connection.lastUpdatedAt) state.connection.lastUpdatedAt = Date.now();
    console.error(error);
    return;
  } finally {
    refreshing = false;
    if (requestGeneration === statusGeneration) {
      state.connection.attempted = true;
      updateConnectionUi();
    }
  }
  if (requestGeneration !== statusGeneration) return;
  // Rendering errors must not be reported as a network/server failure.
  renderCurrentView();
}

function applyLanguage() {
  i18n.apply();
  updateRoleUi();
  engineControl.applyLanguage();
  document.getElementById("mainNavigation").setAttribute(
    "aria-label",
    text("mainNavigation"),
  );
  const refreshBtn = document.getElementById("refreshButton");
  if (refreshBtn) refreshBtn.setAttribute("aria-label", text("refresh"));
  directory.invalidate();
  overviewCameras.applyLanguage();
  if (["warehouse", "warehouse-settings"].includes(state.route)) {
    warehouse.setMode(
      state.route === "warehouse-settings" ? "settings" : "monitoring",
      hasCapability("warehouse.write"),
    );
    warehouse.renderEditor();
  }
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
    updateRoleUi();
  });
});
const refreshButtonElement = document.getElementById("refreshButton");
if (refreshButtonElement) refreshButtonElement.addEventListener("click", refreshStatus);

const accountMenuButton = document.getElementById("accountMenuButton");
const accountMenu = document.getElementById("accountMenu");

function setAccountMenuOpen(open) {
  accountMenu.hidden = !open;
  accountMenuButton.setAttribute("aria-expanded", String(open));
}

accountMenuButton.addEventListener("click", event => {
  event.stopPropagation();
  setAccountMenuOpen(accountMenu.hidden);
});
accountMenu.addEventListener("click", event => event.stopPropagation());
document.addEventListener("click", () => setAccountMenuOpen(false));
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !accountMenu.hidden) {
    setAccountMenuOpen(false);
    accountMenuButton.focus({preventScroll: true});
  }
});
document.getElementById("accountElevateButton").addEventListener("click", () => {
  const returnRoute = state.route === "admin-access" ? "overview" : state.route;
  state.adminReturnRoute = returnRoute;
  setAccountMenuOpen(false);
  navigate("admin-access");
});
document.getElementById("adminAccessCancel").addEventListener("click", () => {
  const destination = state.adminReturnRoute || "overview";
  state.adminReturnRoute = null;
  navigate(destination, {replace: true});
});
document.getElementById("accountLockButton").addEventListener("click", async () => {
  const button = document.getElementById("accountLockButton");
  button.disabled = true;
  setAccountMenuOpen(false);
  try {
    await api("/api/auth/admin/lock", {method: "POST", body: "{}"});
    await applyOperatorDowngrade("adminAccessLocked");
  } catch (error) {
    toast(error.message || text("adminAccessLockFailed"));
  } finally {
    button.disabled = false;
  }
});
let sseSource = null;
let lastSseMessageTime = 0;
let lastStatusPollTime = 0;

function closeEventSource() {
  const source = sseSource;
  sseSource = null;
  if (!source) return;
  try {
    source.close();
  } catch {
    // Closing is best-effort; generation checks still reject queued events.
  }
}

/** Keep engineering views responsive without polling at 1 Hz everywhere. */
function activeStatusPollIntervalMs() {
  if (state.route.startsWith("camera/") || state.route === "cameras") return 1000;
  if (state.route === "overview") return 2000;
  return 10000;
}

function setupEventSource() {
  if (typeof window.EventSource === "undefined") {
    return;
  }
  closeEventSource();
  const eventGeneration = statusGeneration;
  try {
    const source = new EventSource("/api/v1/events/status");
    sseSource = source;
    source.addEventListener("status", event => {
      if (eventGeneration !== statusGeneration || sseSource !== source) return;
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
      if (eventGeneration !== statusGeneration || sseSource !== source) return;
      lastSseMessageTime = Date.now();
    });
    source.onopen = () => {
      if (eventGeneration !== statusGeneration || sseSource !== source) return;
      lastSseMessageTime = Date.now();
    };
    source.onerror = () => {
      if (eventGeneration !== statusGeneration || sseSource !== source) return;
      // EventSource tự động reconnect. Khi mất kết nối SSE, polling fallback sẽ duy trì cập nhật.
      lastSseMessageTime = 0;
    };
  } catch (err) {
    sseSource = null;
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
  void engineControl.refresh();
  renderCurrentView();
});
window.addEventListener("pagehide", () => {
  closeEventSource();
  overviewCameras.pause();
  detail.pausePreview();
});
document.querySelectorAll("[data-logout-button]").forEach(button => {
  button.addEventListener("click", async () => {
    closeEventSource();
    try {
      await api("/api/auth/logout", {method: "POST", body: "{}"});
    } finally {
      location.replace("/login");
    }
  });
});
window.addEventListener("hashchange", () => showRoute(routeFromHash()));
window.addEventListener("camera-admin-required", async () => {
  await applyOperatorDowngrade("adminAccessExpired");
});

async function boot() {
  // Identity/capabilities là nguồn duy nhất cho visibility; backend vẫn cưỡng chế mọi quyền.
  applyLanguage();
  updateConnectionUi();
  try {
    await refreshIdentity();
  } catch (err) {
    console.debug("Identity check:", err);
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
  await engineControl.refresh();
  setInterval(() => {
    updateConnectionUi();
    if (document.hidden) return;
    void engineControl.pollIfDue(Date.now(), true);
    if (
      state.identity.role === "admin"
      && Date.now() - lastIdentityRefreshAt >= 30000
    ) {
      reconcileAdminIdentity();
    }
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

