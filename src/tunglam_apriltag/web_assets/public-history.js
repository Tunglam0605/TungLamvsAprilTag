const PAGE_SIZE = 20;

const messages = {
  vi: {
    documentTitle: "Lịch sử ô kho · AUBOT Vision",
    skipToContent: "Chuyển đến nội dung",
    brandSubtitle: "Lịch sử vận hành công khai",
    pageTools: "Tiện ích trang",
    managementLogin: "Đăng nhập",
    openControlCenter: "Mở trung tâm giám sát",
    publicAccess: "CHẾ ĐỘ XEM CÔNG KHAI",
    loadingWarehouse: "Đang tải thông tin kho…",
    warehouseFallback: "Kho chưa đặt tên",
    pageDescription: "Tra cứu các lần thay đổi Trống/Có hàng đã được xác nhận theo từng vị trí kho.",
    privacyNote: "Trang này chỉ hiển thị lịch sử trạng thái đã xác nhận. Dữ liệu trực tiếp, thông số kỹ thuật và cấu hình được bảo vệ bằng đăng nhập.",
    selectSlot: "Chọn vị trí kho",
    selectSlotHint: "Chọn một ô để xem lịch sử riêng của vị trí đó.",
    slotCount: "{count} vị trí",
    slotCoordinates: "Hàng {row} · Cột {column}",
    historyTitle: "Lịch sử từng ô kho",
    chooseSlotPrompt: "Hãy chọn một vị trí kho ở phía trên.",
    refresh: "Làm mới",
    historyPagination: "Phân trang lịch sử",
    previousPage: "Trang trước",
    nextPage: "Trang sau",
    pageIndicator: "Trang {page}/{pages}",
    retentionNotice: "Lịch sử được lưu tối đa 7 ngày và có thể được dọn sớm hơn khi đạt giới hạn lưu trữ.",
    historySummary: "{count} bản ghi được lưu trong tối đa {days} ngày.",
    historySummaryNoRetention: "{count} bản ghi đã xác nhận.",
    noSlots: "Kho hiện chưa có vị trí nào để tra cứu.",
    noHistory: "Vị trí này chưa có lần thay đổi trạng thái nào trong thời gian lưu trữ.",
    loadingHistory: "Đang tải lịch sử…",
    loadIndexFailed: "Không thể tải danh sách vị trí kho. Vui lòng thử lại sau.",
    loadHistoryFailed: "Không thể tải lịch sử của vị trí này. Vui lòng thử lại.",
    stateEmpty: "Trống",
    stateOccupied: "Có hàng",
    stateUnknown: "Chưa xác định",
    confirmedState: "Đã xác nhận trạng thái {state}",
    stateTransition: "Chuyển từ {previous} sang {state}",
    confirmationBasis: "Cơ sở xác nhận",
    reasonVisible: "Dấu mốc vị trí được quan sát ổn định và trạng thái Trống đã được xác nhận.",
    reasonRecovered: "Dấu mốc vị trí xuất hiện ổn định trở lại sau trạng thái Có hàng.",
    reasonMissing: "Dấu mốc vị trí không xuất hiện liên tục trong thời gian xác nhận Có hàng.",
    reasonGeneric: "Trạng thái đã đáp ứng chính sách xác nhận của hệ thống.",
    protectedEvidence: "Ảnh bằng chứng đã được lưu",
    protectedEvidenceHint: "Đăng nhập để xem ảnh và thông số kỹ thuật",
    protectedEvidenceHintAuthenticated: "Mở trung tâm giám sát để xem ảnh và thông số kỹ thuật",
    openProtectedEvidence: "Đăng nhập để xem bằng chứng của bản ghi này",
    openProtectedEvidenceAuthenticated: "Mở bằng chứng của bản ghi này trong trung tâm giám sát",
    noEvidence: "Không có ảnh bằng chứng",
    switchLanguage: "Switch to English",
    enableLightTheme: "Bật giao diện sáng",
    enableDarkTheme: "Bật giao diện tối",
  },
  en: {
    documentTitle: "Slot history · AUBOT Vision",
    skipToContent: "Skip to content",
    brandSubtitle: "Public operations history",
    pageTools: "Page tools",
    managementLogin: "Sign in",
    openControlCenter: "Open monitoring center",
    publicAccess: "PUBLIC VIEW",
    loadingWarehouse: "Loading warehouse…",
    warehouseFallback: "Unnamed warehouse",
    pageDescription: "Review confirmed Empty/Occupied state transitions for each warehouse slot.",
    privacyNote: "This page only shows confirmed state history. Live data, technical diagnostics and configuration are protected by sign-in.",
    selectSlot: "Select a warehouse slot",
    selectSlotHint: "Choose a slot to review its individual history.",
    slotCount: "{count} slots",
    slotCoordinates: "Row {row} · Column {column}",
    historyTitle: "Slot history",
    chooseSlotPrompt: "Choose a warehouse slot above.",
    refresh: "Refresh",
    historyPagination: "History pagination",
    previousPage: "Previous",
    nextPage: "Next",
    pageIndicator: "Page {page}/{pages}",
    retentionNotice: "History is retained for up to 7 days and may be cleaned earlier when the storage limit is reached.",
    historySummary: "{count} records retained for up to {days} days.",
    historySummaryNoRetention: "{count} confirmed records.",
    noSlots: "No warehouse slots are currently available for review.",
    noHistory: "This slot has no state transitions within the retention period.",
    loadingHistory: "Loading history…",
    loadIndexFailed: "The warehouse slot list could not be loaded. Please try again later.",
    loadHistoryFailed: "This slot's history could not be loaded. Please try again.",
    stateEmpty: "Empty",
    stateOccupied: "Occupied",
    stateUnknown: "Unknown",
    confirmedState: "Confirmed as {state}",
    stateTransition: "Changed from {previous} to {state}",
    confirmationBasis: "Confirmation basis",
    reasonVisible: "The location marker was observed consistently and the Empty state was confirmed.",
    reasonRecovered: "The location marker became consistently visible again after the Occupied state.",
    reasonMissing: "The location marker remained absent for the Occupied confirmation period.",
    reasonGeneric: "The state met the system confirmation policy.",
    protectedEvidence: "Evidence image retained",
    protectedEvidenceHint: "Sign in to view the image and technical details",
    protectedEvidenceHintAuthenticated: "Open the monitoring center to view the image and technical details",
    openProtectedEvidence: "Sign in to view evidence for this record",
    openProtectedEvidenceAuthenticated: "Open evidence for this record in the monitoring center",
    noEvidence: "No evidence image",
    switchLanguage: "Chuyển sang tiếng Việt",
    enableLightTheme: "Use light theme",
    enableDarkTheme: "Use dark theme",
  },
};

const elements = {
  warehouseTitle: document.getElementById("warehouseTitle"),
  slotCount: document.getElementById("slotCount"),
  slotGrid: document.getElementById("slotGrid"),
  indexNotice: document.getElementById("indexNotice"),
  historySummary: document.getElementById("historySummary"),
  historyList: document.getElementById("historyList"),
  currentSlotBadge: document.getElementById("currentSlotBadge"),
  refreshButton: document.getElementById("refreshButton"),
  pagination: document.getElementById("pagination"),
  previousButton: document.getElementById("previousButton"),
  nextButton: document.getElementById("nextButton"),
  pageIndicator: document.getElementById("pageIndicator"),
  languageButton: document.getElementById("languageButton"),
  themeButton: document.getElementById("themeButton"),
  publicAccountLink: document.getElementById("publicAccountLink"),
};

const viewState = {
  language: localStorage.getItem("apriltag_lang") === "en" ? "en" : "vi",
  warehouseName: "",
  slots: [],
  indexLoaded: false,
  selectedSlotId: "",
  offset: 0,
  totalCount: 0,
  limit: PAGE_SIZE,
  hasMore: false,
  historyController: null,
  authenticated: false,
};

function text(key, replacements = {}) {
  let value = messages[viewState.language][key] || messages.vi[key] || key;
  Object.entries(replacements).forEach(([name, replacement]) => {
    value = value.replaceAll(`{${name}}`, String(replacement));
  });
  return value;
}

function applyLanguage() {
  document.documentElement.lang = viewState.language;
  document.title = text("documentTitle");
  document.querySelectorAll("[data-i18n]").forEach(element => {
    element.textContent = text(element.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-aria-label]").forEach(element => {
    element.setAttribute("aria-label", text(element.dataset.i18nAriaLabel));
  });
  elements.languageButton.textContent = viewState.language === "vi" ? "EN" : "VI";
  elements.languageButton.setAttribute("aria-label", text("switchLanguage"));
  updatePublicAccountLink();
  updateThemeButton();
  renderIndex();
  if (viewState.selectedSlotId) loadHistory(viewState.offset);
}

function applyTheme(theme) {
  const normalizedTheme = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = normalizedTheme;
  localStorage.setItem("apriltag_theme", normalizedTheme);
  updateThemeButton();
}

function updateThemeButton() {
  const useLight = document.documentElement.dataset.theme !== "light";
  const label = text(useLight ? "enableLightTheme" : "enableDarkTheme");
  elements.themeButton.setAttribute("aria-label", label);
  elements.themeButton.title = label;
}

async function requestJson(url, {signal} = {}) {
  const response = await fetch(url, {
    method: "GET",
    headers: {Accept: "application/json"},
    cache: "no-store",
    credentials: "same-origin",
    signal,
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function loadIdentity() {
  try {
    const identity = await requestJson("/api/v1/me");
    viewState.authenticated = identity?.authenticated === true
      && ["operator", "admin"].includes(identity?.role);
  } catch (error) {
    console.debug("Public identity check unavailable", error);
    viewState.authenticated = false;
  }
  updatePublicAccountLink();
}

function updatePublicAccountLink() {
  elements.publicAccountLink.href = viewState.authenticated
    ? "/#/overview"
    : "/login?next=%23%2Foverview";
  elements.publicAccountLink.querySelector("span").textContent = text(
    viewState.authenticated ? "openControlCenter" : "managementLogin",
  );
  elements.publicAccountLink.querySelector("[data-guest-account-icon]").hidden =
    viewState.authenticated;
  elements.publicAccountLink.querySelector("[data-authenticated-account-icon]").hidden =
    !viewState.authenticated;
}

function normalizeSlot(slot) {
  const id = String(slot?.id ?? slot?.slot_id ?? "").trim();
  if (!id) return null;
  const row = Number(slot?.row);
  const column = Number(slot?.column ?? slot?.col);
  return {
    id,
    row: Number.isFinite(row) ? row : null,
    column: Number.isFinite(column) ? column : null,
  };
}

async function loadIndex() {
  elements.slotGrid.setAttribute("aria-busy", "true");
  elements.indexNotice.textContent = "";
  try {
    const body = await requestJson("/api/public/v1/history-index");
    const warehouse = body?.warehouse && typeof body.warehouse === "object" ? body.warehouse : {};
    viewState.warehouseName = String(warehouse.name || "").trim();
    viewState.slots = (Array.isArray(body?.slots) ? body.slots : [])
      .map(normalizeSlot)
      .filter(Boolean)
      .sort((left, right) => {
        if (left.row !== right.row && left.row != null && right.row != null) return left.row - right.row;
        if (left.column !== right.column && left.column != null && right.column != null) return left.column - right.column;
        return left.id.localeCompare(right.id, undefined, {numeric: true});
      });
    viewState.indexLoaded = true;
    const requestedSlot = new URLSearchParams(location.search).get("slot");
    viewState.selectedSlotId = viewState.slots.some(slot => slot.id === requestedSlot)
      ? requestedSlot
      : (viewState.slots[0]?.id || "");
    renderIndex();
    if (viewState.selectedSlotId) await loadHistory(0);
    else renderEmpty(text("noSlots"));
  } catch (error) {
    console.error("Could not load public history index", error);
    viewState.indexLoaded = true;
    viewState.slots = [];
    renderIndex();
    elements.indexNotice.textContent = text("loadIndexFailed");
    renderEmpty(text("loadIndexFailed"), {error: true});
  } finally {
    elements.slotGrid.setAttribute("aria-busy", "false");
  }
}

function renderIndex() {
  if (!viewState.indexLoaded) {
    elements.warehouseTitle.textContent = text("loadingWarehouse");
    elements.slotCount.textContent = "";
    return;
  }
  elements.warehouseTitle.textContent = viewState.warehouseName || text("warehouseFallback");
  elements.slotCount.textContent = text("slotCount", {count: viewState.slots.length});
  const buttons = viewState.slots.map(slot => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "slot-button";
    button.dataset.slotId = slot.id;
    button.setAttribute("aria-pressed", String(slot.id === viewState.selectedSlotId));
    const name = document.createElement("strong");
    name.textContent = slot.id;
    const coordinates = document.createElement("span");
    coordinates.textContent = slot.row != null && slot.column != null
      ? text("slotCoordinates", {row: slot.row, column: slot.column})
      : "";
    button.append(name, coordinates);
    button.addEventListener("click", () => selectSlot(slot.id));
    return button;
  });
  elements.slotGrid.replaceChildren(...buttons);
  updateSelectedSlotUi();
}

function selectSlot(slotId) {
  if (!viewState.slots.some(slot => slot.id === slotId)) return;
  viewState.selectedSlotId = slotId;
  viewState.offset = 0;
  const url = new URL(location.href);
  url.searchParams.set("slot", slotId);
  history.replaceState(null, "", `${url.pathname}${url.search}`);
  updateSelectedSlotUi();
  loadHistory(0, {focusHeading: true});
}

function updateSelectedSlotUi() {
  elements.slotGrid.querySelectorAll(".slot-button").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.slotId === viewState.selectedSlotId));
  });
  elements.currentSlotBadge.textContent = viewState.selectedSlotId;
  elements.currentSlotBadge.hidden = !viewState.selectedSlotId;
  elements.refreshButton.disabled = !viewState.selectedSlotId;
}

async function loadHistory(offset = 0, {focusHeading = false} = {}) {
  if (!viewState.selectedSlotId) return;
  viewState.historyController?.abort();
  const controller = new AbortController();
  viewState.historyController = controller;
  const selectedSlotId = viewState.selectedSlotId;
  const safeOffset = Math.max(0, Number(offset) || 0);
  renderHistoryLoading();
  elements.refreshButton.disabled = true;
  try {
    const query = new URLSearchParams({limit: String(PAGE_SIZE), offset: String(safeOffset)});
    const body = await requestJson(
      `/api/public/v1/slots/${encodeURIComponent(selectedSlotId)}/history?${query}`,
      {signal: controller.signal},
    );
    if (selectedSlotId !== viewState.selectedSlotId || controller.signal.aborted) return;
    const events = Array.isArray(body?.events) ? body.events : [];
    viewState.offset = Math.max(0, Number(body?.offset) || safeOffset);
    viewState.limit = Math.max(1, Number(body?.limit) || PAGE_SIZE);
    viewState.totalCount = Math.max(0, Number(body?.total_count) || 0);
    viewState.hasMore = Boolean(body?.has_more);
    if (events.length) renderEvents(events);
    else renderEmpty(text("noHistory"));
    const retentionDays = Number(body?.retention_days);
    elements.historySummary.textContent = Number.isFinite(retentionDays)
      ? text("historySummary", {count: viewState.totalCount, days: retentionDays})
      : text("historySummaryNoRetention", {count: viewState.totalCount});
    renderPagination();
    if (focusHeading) {
      document.getElementById("historyTitle").focus({preventScroll: true});
      const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      document.querySelector(".history-panel")?.scrollIntoView({
        behavior: reducedMotion ? "auto" : "smooth",
        block: "start",
      });
    }
  } catch (error) {
    if (error.name === "AbortError") return;
    console.error("Could not load public slot history", error);
    renderEmpty(text("loadHistoryFailed"), {error: true});
    elements.historySummary.textContent = text("loadHistoryFailed");
    elements.pagination.hidden = true;
  } finally {
    if (viewState.historyController === controller) {
      viewState.historyController = null;
      elements.historyList.setAttribute("aria-busy", "false");
      elements.refreshButton.disabled = false;
    }
  }
}

function renderHistoryLoading() {
  elements.historyList.setAttribute("aria-busy", "true");
  elements.historySummary.textContent = text("loadingHistory");
  elements.pagination.hidden = true;
  const skeletons = Array.from({length: 3}, () => {
    const skeleton = document.createElement("span");
    skeleton.className = "history-skeleton";
    skeleton.setAttribute("aria-hidden", "true");
    return skeleton;
  });
  elements.historyList.replaceChildren(...skeletons);
}

function renderEvents(events) {
  elements.historyList.replaceChildren(...events.map(renderEvent));
}

function renderEvent(event) {
  const state = String(event?.state || "").toUpperCase();
  const card = document.createElement("article");
  card.className = `history-event ${state === "EMPTY" ? "empty" : "occupied"}`;

  const body = document.createElement("div");
  body.className = "event-body";
  const heading = document.createElement("div");
  heading.className = "event-heading";
  const badge = document.createElement("strong");
  badge.className = "state-badge";
  badge.textContent = stateLabel(state);
  const time = document.createElement("time");
  const occurredAt = parseTimestamp(event?.occurred_at);
  const formattedTime = formatTimestamp(occurredAt);
  if (occurredAt) time.dateTime = occurredAt.toISOString();
  time.textContent = formattedTime;
  heading.append(badge, time);

  const transition = document.createElement("p");
  transition.className = "transition-label";
  const previousState = String(event?.previous_state || "").toUpperCase();
  transition.textContent = previousState
    ? text("stateTransition", {previous: stateLabel(previousState), state: stateLabel(state)})
    : text("confirmedState", {state: stateLabel(state)});

  const reason = document.createElement("dl");
  reason.className = "reason-block";
  const reasonTerm = document.createElement("dt");
  reasonTerm.textContent = text("confirmationBasis");
  const reasonValue = document.createElement("dd");
  reasonValue.textContent = reasonLabel(event?.reason);
  reason.append(reasonTerm, reasonValue);
  body.append(heading, transition, reason);
  card.append(body);

  if (event?.has_image) {
    card.append(createProtectedEvidence());
  } else {
    card.append(createMissingEvidence());
  }
  return card;
}

function createProtectedEvidence() {
  const link = document.createElement("a");
  link.className = "protected-evidence";
  link.href = viewState.authenticated
    ? "/#/warehouse"
    : "/login?next=%23%2Fwarehouse";
  link.setAttribute("aria-label", text(
    viewState.authenticated
      ? "openProtectedEvidenceAuthenticated"
      : "openProtectedEvidence",
  ));
  link.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="10" rx="2"></rect><path d="M8 10V7a4 4 0 0 1 8 0v3"></path></svg>';
  const title = document.createElement("strong");
  title.textContent = text("protectedEvidence");
  const hint = document.createElement("span");
  hint.textContent = text(
    viewState.authenticated
      ? "protectedEvidenceHintAuthenticated"
      : "protectedEvidenceHint",
  );
  link.append(title, hint);
  return link;
}

function createMissingEvidence() {
  const unavailable = document.createElement("div");
  unavailable.className = "evidence-unavailable";
  unavailable.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v14H4z"></path><path d="m4 15 4-4 4 4 2-2 6 6M15 9h.01"></path><path d="m3 3 18 18"></path></svg>';
  const label = document.createElement("span");
  label.textContent = text("noEvidence");
  unavailable.append(label);
  return unavailable;
}

function renderEmpty(message, {error = false} = {}) {
  const empty = document.createElement("div");
  empty.className = `empty-state${error ? " error" : ""}`;
  empty.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h14v16H5z"></path><path d="M8 8h8M8 12h8M8 16h5"></path></svg>';
  const copy = document.createElement("p");
  copy.textContent = message;
  empty.append(copy);
  elements.historyList.replaceChildren(empty);
  elements.historyList.setAttribute("aria-busy", "false");
}

function renderPagination() {
  if (viewState.totalCount <= viewState.limit) {
    elements.pagination.hidden = true;
    return;
  }
  const page = Math.floor(viewState.offset / viewState.limit) + 1;
  const pages = Math.max(1, Math.ceil(viewState.totalCount / viewState.limit));
  elements.pageIndicator.textContent = text("pageIndicator", {page, pages});
  elements.previousButton.disabled = viewState.offset <= 0;
  elements.nextButton.disabled = !viewState.hasMore;
  elements.pagination.hidden = false;
}

function stateLabel(state) {
  return {
    EMPTY: text("stateEmpty"),
    OCCUPIED: text("stateOccupied"),
  }[state] || text("stateUnknown");
}

function reasonLabel(reason) {
  return {
    tag_visible_confirmed: text("reasonVisible"),
    tag_visible_recovery: text("reasonRecovered"),
    tag_missing_confirmed: text("reasonMissing"),
  }[String(reason || "")] || text("reasonGeneric");
}

function parseTimestamp(value) {
  if (typeof value === "number" && Number.isFinite(value)) {
    const milliseconds = value > 10_000_000_000 ? value : value * 1000;
    const date = new Date(milliseconds);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatTimestamp(date) {
  if (!date) return "—";
  const locale = viewState.language === "vi" ? "vi-VN" : "en-GB";
  return new Intl.DateTimeFormat(locale, {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

elements.languageButton.addEventListener("click", () => {
  viewState.language = viewState.language === "vi" ? "en" : "vi";
  localStorage.setItem("apriltag_lang", viewState.language);
  applyLanguage();
});
elements.themeButton.addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
});
elements.refreshButton.addEventListener("click", () => loadHistory(viewState.offset));
elements.previousButton.addEventListener("click", () => loadHistory(Math.max(0, viewState.offset - viewState.limit), {focusHeading: true}));
elements.nextButton.addEventListener("click", () => loadHistory(viewState.offset + viewState.limit, {focusHeading: true}));
applyTheme(localStorage.getItem("apriltag_theme"));
applyLanguage();

async function boot() {
  await loadIdentity();
  await loadIndex();
}

boot();

