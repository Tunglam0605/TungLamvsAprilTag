import {api, fetchImage} from "./api.js";
import {CameraAccess} from "./camera-access.js";
import {CameraDetail} from "./camera-detail.js";
import {CameraDirectory} from "./camera-directory.js";
import {CameraStreams} from "./camera-stream.js";
import {I18n} from "./i18n.js";
import {OutputIntegration} from "./integration.js";
import {OverviewCameraView} from "./overview-camera-view.js";
import {WarehouseView} from "./warehouse.js";

const state = {
  config: {cameras: [], warehouse: {}},
  status: {cameras: [], warehouse: {}, recent_events: []},
  route: "overview",
  overviewMode: "cameras",
  eventFilter: "all",
  eventTargetsOpen: new Set(),
  connection: {
    attempted: false,
    online: false,
    lastUpdatedAt: null,
  },
  notifications: {
    initialized: false,
    lastReadEventId: null,
    unreadCount: 0,
  },
};

const EVENT_READ_STORAGE_KEY = "apriltag_last_read_operation_event_at";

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
  if (["overview", "cameras", "warehouse", "integration", "events", "camera/new"].includes(route)) {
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
  if (route === "events") markEventsRead();
  const requestedView = route.startsWith("camera/") ? "camera" : route;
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
  renderMetrics();
  renderOverview();
  directory.render(state.config.cameras, state.status.cameras || []);
  warehouse.updateStates(state.status.warehouse);
  if (state.route === "events") renderEvents();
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

function renderEvents() {
  const host = document.getElementById("eventList");
  const events = state.status.recent_events || [];
  const groups = groupEvents(events);
  const currentGroupKeys = new Set(groups.map(eventGroupKey));
  state.eventTargetsOpen.forEach(key => {
    if (!currentGroupKeys.has(key)) state.eventTargetsOpen.delete(key);
  });
  renderEventFilters(groups);
  const visibleGroups = groups.filter(group => eventGroupMatchesFilter(group, state.eventFilter));
  if (!groups.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = text("noEvents");
    host.replaceChildren(empty);
    return;
  }
  if (!visibleGroups.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = text("noFilteredEvents");
    host.replaceChildren(empty);
    return;
  }
  host.replaceChildren(...visibleGroups.map(renderEventGroup));
  host.setAttribute("role", "list");
}

function groupEvents(events) {
  const groups = [];
  [...events]
    .sort((left, right) => Number(right.occurred_at) - Number(left.occurred_at))
    .forEach(event => {
      const occurredAt = Number(event.occurred_at);
      const signature = [event.type, event.old_state, event.new_state, event.reason].join("|");
      const existing = groups.find(group => (
        group.signature === signature && Math.abs(group.occurredAt - occurredAt) <= 1
      ));
      if (existing) {
        existing.events.push(event);
        existing.occurredAt = Math.max(existing.occurredAt, occurredAt);
      } else {
        groups.push({signature, occurredAt, events: [event]});
      }
    });
  return groups.sort((left, right) => right.occurredAt - left.occurredAt);
}

function eventGroupSeverity(group) {
  const event = group.events[0];
  const attentionStates = new Set([
    "OCCUPIED", "FAULT", "error", "stale", "frozen", "processing_stale", "offline",
  ]);
  if (attentionStates.has(event.new_state)) return "attention";
  if (event.new_state === "EMPTY" || event.new_state === "online") return "recovery";
  return "info";
}

function eventGroupMatchesFilter(group, filter) {
  if (filter === "all") return true;
  if (filter === "camera") return group.events[0].type === "camera";
  if (filter === "recovery") {
    return group.events.some(event => event.type === "slot" && event.new_state === "EMPTY");
  }
  if (filter === "occupied") {
    return group.events.some(event => event.type === "slot" && event.new_state === "OCCUPIED");
  }
  if (filter === "attention") {
    return group.events.some(event => (
      event.type === "slot" && !["EMPTY", "OCCUPIED"].includes(event.new_state)
    ));
  }
  return eventGroupSeverity(group) === filter;
}

function renderEventFilters(groups) {
  document.querySelectorAll("[data-event-filter]").forEach(button => {
    const filter = button.dataset.eventFilter;
    const count = groups.filter(group => eventGroupMatchesFilter(group, filter)).length;
    button.querySelector("[data-event-filter-count]").textContent = String(count);
    button.setAttribute("aria-pressed", String(filter === state.eventFilter));
  });
}

function renderEventGroup(group) {
  const event = group.events[0];
  const severity = eventGroupSeverity(group);
  const item = document.createElement("article");
  item.className = `event-group is-${severity}`;
  item.setAttribute("role", "listitem");

  const header = document.createElement("header");
  header.className = "event-group-header";
  const heading = document.createElement("div");
  heading.className = "event-group-heading";
  const severityLabel = document.createElement("span");
  severityLabel.className = "event-severity";
  severityLabel.textContent = text(eventCategoryLabel(event, severity));
  const title = document.createElement("h3");
  title.textContent = eventGroupTitle(group);
  heading.append(severityLabel, title);
  header.append(heading, eventGroupTime(group.occurredAt));

  const body = document.createElement("div");
  body.className = "event-group-body";
  body.append(eventTransition(event));
  const evidence = document.createElement("p");
  evidence.className = "event-evidence";
  evidence.textContent = eventReason(event.reason);
  body.append(evidence);
  if (event.type === "slot") {
    const confidences = group.events
      .map(itemEvent => Number(itemEvent.confidence))
      .filter(Number.isFinite);
    if (confidences.length) {
      const confidence = document.createElement("span");
      confidence.className = "event-confidence";
      const average = confidences.reduce((total, value) => total + value, 0) / confidences.length;
      confidence.textContent = text("eventAverageConfidence", {value: Math.round(average * 100)});
      body.append(confidence);
    }
  }
  item.append(header, body, eventTargets(group));
  return item;
}

function eventGroupTitle(group) {
  const event = group.events[0];
  const stateLabel = eventStateLabel(event.new_state);
  if (event.type === "slot") {
    return text("eventSlotGroupTitle", {count: group.events.length, state: stateLabel});
  }
  if (group.events.length === 1) {
    return text("eventCameraSingleTitle", {
      camera: event.camera_label || event.camera_id || text("eventUnknownCamera"),
      state: stateLabel,
    });
  }
  return text("eventCameraGroupTitle", {count: group.events.length, state: stateLabel});
}

function eventCategoryLabel(event, severity) {
  if (event.type === "slot") {
    if (event.new_state === "EMPTY") return "eventSeverityEmpty";
    if (event.new_state === "OCCUPIED") return "eventSeverityOccupied";
  }
  return {
    attention: "eventSeverityAttention",
    recovery: "eventSeverityRecovery",
    info: "eventSeverityInfo",
  }[severity];
}

function eventGroupKey(group) {
  return `${group.signature}|${Math.floor(group.occurredAt)}`;
}

function eventGroupTime(timestamp) {
  const occurredAt = new Date(timestamp * 1000);
  const time = document.createElement("time");
  time.className = "event-time";
  time.dateTime = occurredAt.toISOString();
  const clock = document.createElement("span");
  clock.className = "event-clock";
  clock.textContent = occurredAt.toLocaleTimeString(i18n.language === "vi" ? "vi-VN" : "en-US");
  const date = document.createElement("span");
  date.className = "event-date";
  date.textContent = occurredAt.toLocaleDateString(i18n.language === "vi" ? "vi-VN" : "en-US");
  time.append(clock, date);
  return time;
}

function eventTransition(event) {
  const change = document.createElement("div");
  change.className = "event-change";
  const previous = document.createElement("span");
  previous.className = "event-state previous";
  previous.textContent = eventStateLabel(event.old_state);
  const arrow = document.createElement("span");
  arrow.className = "event-arrow";
  arrow.textContent = "->";
  const next = document.createElement("span");
  next.className = `event-state ${eventStateClass(event.new_state)}`;
  next.textContent = eventStateLabel(event.new_state);
  change.append(previous, arrow, next);
  return change;
}

function eventTargets(group) {
  const labels = group.events.map(event => event.type === "slot"
    ? event.slot_id
    : (event.camera_label || event.camera_id || text("eventUnknownCamera")));
  const targetList = document.createElement("div");
  targetList.className = "event-target-list";
  labels.forEach(label => {
    const target = document.createElement("span");
    target.textContent = label;
    targetList.append(target);
  });
  if (labels.length === 1) return targetList;
  const details = document.createElement("details");
  details.className = "event-target-details";
  const key = eventGroupKey(group);
  details.dataset.eventKey = key;
  details.open = state.eventTargetsOpen.has(key);
  details.addEventListener("toggle", () => {
    if (details.open) state.eventTargetsOpen.add(key);
    else state.eventTargetsOpen.delete(key);
  });
  const summary = document.createElement("summary");
  summary.textContent = text(
    group.events[0].type === "slot" ? "eventAffectedSlots" : "eventAffectedCameras",
    {count: labels.length},
  );
  details.append(summary, targetList);
  return details;
}

function eventTimestamp(event) {
  const value = Number(event?.occurred_at);
  return Number.isFinite(value) && value > 0 ? Math.floor(value * 1000) : null;
}

function newestEventId(events = state.status.recent_events || []) {
  return events.reduce((newest, event) => Math.max(newest, eventTimestamp(event) || 0), 0);
}

function storedLastReadEventId() {
  try {
    const value = Number(localStorage.getItem(EVENT_READ_STORAGE_KEY));
    return Number.isSafeInteger(value) && value > 0 ? value : null;
  } catch (_error) {
    return null;
  }
}

function persistLastReadEventId(eventIdValue) {
  try {
    if (eventIdValue > 0) {
      localStorage.setItem(EVENT_READ_STORAGE_KEY, String(eventIdValue));
    } else {
      localStorage.removeItem(EVENT_READ_STORAGE_KEY);
    }
  } catch (_error) {
    // Notification state remains usable for this browser session.
  }
}

function updateEventNotifications(events) {
  const newest = newestEventId(events);
  if (!state.notifications.initialized) {
    const stored = storedLastReadEventId();
    state.notifications.lastReadEventId = stored && stored <= newest ? stored : newest;
    state.notifications.initialized = true;
    if (state.notifications.lastReadEventId !== stored) {
      persistLastReadEventId(state.notifications.lastReadEventId);
    }
  }
  if (state.route === "events") {
    state.notifications.lastReadEventId = newest;
    state.notifications.unreadCount = 0;
    persistLastReadEventId(newest);
  } else {
    const lastRead = state.notifications.lastReadEventId || 0;
    state.notifications.unreadCount = groupEvents(events.filter(
      event => (eventTimestamp(event) || 0) > lastRead,
    )).length;
  }
  renderEventNotificationBadge();
}

function eventStateLabel(stateValue) {
  const labels = {
    UNKNOWN: "unknown",
    EMPTY: "empty",
    OCCUPIED: "occupied",
    FAULT: "fault",
    online: "eventCameraOnline",
    starting: "eventCameraStarting",
    reconnecting: "eventCameraReconnecting",
    error: "eventCameraError",
    disabled: "eventCameraDisabled",
    stale: "eventCameraStale",
    frozen: "eventCameraFrozen",
    processing_stale: "eventCameraProcessingStale",
    stopped: "eventCameraStopped",
    offline: "eventCameraOffline",
  };
  return stateValue ? text(labels[stateValue] || "eventNoPreviousState") : text("eventNoPreviousState");
}

function eventStateClass(stateValue) {
  return ({EMPTY: "is-empty", OCCUPIED: "is-occupied", FAULT: "is-fault"})[stateValue] || "is-neutral";
}

function eventReason(reason) {
  const labels = {
    tag_visible_confirmed: "eventReasonTagVisible",
    tag_visible_recovery: "eventReasonTagRecovered",
    tag_missing_confirmed: "eventReasonTagMissing",
    all_cameras_unhealthy: "eventReasonAllCamerasUnhealthy",
    camera_unassigned: "eventReasonCameraUnassigned",
  };
  return text(labels[reason] || "eventReasonSystemUpdate");
}

function markEventsRead() {
  if (!state.notifications.initialized) return;
  const newest = newestEventId();
  state.notifications.lastReadEventId = newest;
  state.notifications.unreadCount = 0;
  persistLastReadEventId(newest);
  renderEventNotificationBadge();
}

function renderEventNotificationBadge() {
  const button = document.getElementById("eventsNavigationButton");
  const badge = document.getElementById("eventNotificationBadge");
  const announcement = document.getElementById("eventNotificationAnnouncement");
  const count = state.notifications.unreadCount;
  const message = count > 0 ? text("eventNotifications", {count}) : text("events");
  badge.hidden = count === 0;
  badge.textContent = count > 99 ? "99+" : String(count);
  button.setAttribute("aria-label", message);
  announcement.textContent = count > 0 ? message : "";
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
    const status = await api("/api/status");
    updateEventNotifications(status.recent_events || []);
    state.status = status;
    state.connection.online = true;
    state.connection.lastUpdatedAt = Date.now();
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
  document.getElementById("eventFilters").setAttribute("aria-label", text("eventFilterLabel"));
  document.getElementById("mainNavigation").setAttribute(
    "aria-label",
    text("mainNavigation"),
  );
  document.getElementById("refreshButton").setAttribute("aria-label", text("refresh"));
  directory.invalidate();
  overviewCameras.applyLanguage();
  if (state.route === "warehouse") warehouse.renderEditor();
  if (state.route === "integration") integration.applyLanguage();
  detail.applyLanguage();
  cameraAccess.applyLanguage();
  renderEventNotificationBadge();
  renderCurrentView();
  updateConnectionUi();
}

document.getElementById("mainNavigation").addEventListener("click", event => {
  const button = event.target.closest("[data-route]");
  if (button) navigate(button.dataset.route);
});
document.getElementById("eventFilters").addEventListener("click", event => {
  const button = event.target.closest("[data-event-filter]");
  if (!button || button.dataset.eventFilter === state.eventFilter) return;
  state.eventFilter = button.dataset.eventFilter;
  renderEvents();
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
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    overviewCameras.pause();
    detail.pausePreview();
    return;
  }
  renderCurrentView();
});
window.addEventListener("pagehide", () => {
  overviewCameras.pause();
  detail.pausePreview();
});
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
