"""Architecture guardrails for the modular WebUI boundary."""

from __future__ import annotations

import re
from pathlib import Path

from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "tunglam_apriltag"
ASSET_ROOT = PACKAGE_ROOT / "web_assets"


def test_webui_entrypoint_only_composes_cli_dependencies() -> None:
    source = (PACKAGE_ROOT / "webui.py").read_text(encoding="utf-8")

    assert "from tunglam_apriltag.web.application import WebUiApplication" in source
    assert (
        "from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler"
        in source
    )
    assert "from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE" in source
    assert "class WebUiApplication:" not in source
    assert "class Handler" not in source
    assert "<html" not in source
    assert "PAGE.replace" not in source
    assert len(source.splitlines()) < 150


def test_web_application_is_independent_of_http_and_html() -> None:
    source = (PACKAGE_ROOT / "web" / "application.py").read_text(encoding="utf-8")

    assert "BaseHTTPRequestHandler" not in source
    assert "<html" not in source
    assert "CameraMonitorManager" in source


def test_production_boundaries_exclude_diagnostics_and_web_dependencies() -> None:
    application = (PACKAGE_ROOT / "web" / "application.py").read_text(encoding="utf-8")
    camera_manager = (PACKAGE_ROOT / "camera" / "manager.py").read_text(encoding="utf-8")
    slot_observer = (PACKAGE_ROOT / "warehouse" / "slot_observer.py").read_text(
        encoding="utf-8"
    )

    assert "tunglam_apriltag.diagnostics" not in application + camera_manager + slot_observer
    assert "tunglam_apriltag.web" not in slot_observer
    assert not (PACKAGE_ROOT / "web" / "monitoring.py").exists()
    assert not (PACKAGE_ROOT / "web" / "presence.py").exists()


def test_desktop_rendering_has_one_diagnostic_implementation() -> None:
    app = (PACKAGE_ROOT / "app.py").read_text(encoding="utf-8")
    debug_view = (PACKAGE_ROOT / "diagnostics" / "debug_view.py").read_text(
        encoding="utf-8"
    )

    assert "def render_frame" not in app
    assert debug_view.count("def render_frame") == 1


def test_http_adapter_does_not_own_page_markup() -> None:
    source = (PACKAGE_ROOT / "web" / "http.py").read_text(encoding="utf-8")

    assert "class Handler" in source
    assert "from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE" in source
    assert "<html" not in source
    assert "<script" not in source
    assert "<style" not in source


def test_pages_use_only_external_assets_and_event_listeners() -> None:
    for page in (PAGE, LOGIN_PAGE):
        assert "<style" not in page
        assert "onclick=" not in page
        assert "onsubmit=" not in page
        scripts = re.findall(r"<script\b[^>]*>", page)
        assert scripts
        assert all("src=" in script for script in scripts)

    assert '<script type="module" src="/assets/app.js"></script>' in PAGE
    assert '<script type="module" src="/assets/login.js"></script>' in LOGIN_PAGE
    assert 'id="cameraAccessForm"' in PAGE
    assert 'id="cameraAccessToken" type="password"' in PAGE
    assert 'class="mobile-brand-logo" data-brand-logo' in PAGE
    assert "cameraBackButton" not in PAGE
    assert "autofocus" not in LOGIN_PAGE


def test_destructive_confirmations_use_the_centered_branded_dialog() -> None:
    app = (ASSET_ROOT / "app.js").read_text(encoding="utf-8")
    camera_detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")

    assert 'id="confirmationDialog" class="confirmation-dialog"' in PAGE
    assert 'aria-labelledby="confirmationDialogTitle"' in PAGE
    assert 'data-brand-logo src="/assets/company-logo.png"' in PAGE
    assert "function confirmAction(" in app
    assert 'confirmationDialog.addEventListener("cancel"' in app
    assert "confirmationCancel.focus({preventScroll: true})" in app
    assert "await this.confirmAction({" in camera_detail
    assert "confirm(" not in camera_detail
    assert "const remainingSlots = (config.slots || []).map(" in camera_detail
    assert "view.camera_id !== this.cameraId" in camera_detail
    assert "slots: remainingSlots" in camera_detail
    assert ".confirmation-dialog::backdrop" in styles
    assert '.confirmation-dialog[data-tone="primary"]' in styles


def test_login_focus_does_not_scroll_the_centered_card() -> None:
    login_script = (ASSET_ROOT / "login.js").read_text(encoding="utf-8")

    assert 'matchMedia("(pointer: fine)")' in login_script
    assert "focus({preventScroll: true})" in login_script


def test_login_canonicalizes_and_restores_only_safe_internal_routes() -> None:
    login_script = (ASSET_ROOT / "login.js").read_text(encoding="utf-8")

    for route in (
        "#/overview",
        "#/cameras",
        "#/warehouse",
        "#/integration",
        "#/camera/new",
    ):
        assert f'"{route}"' in login_script
    assert "const CAMERA_RETURN_HASH =" in login_script
    assert "export function safeReturnHash(value)" in login_script
    assert 'new URLSearchParams(location.search)' in login_script
    assert 'safeReturnHash(parameters.get("next"))' in login_script
    assert 'safeReturnHash(location.hash)' in login_script
    assert 'history.replaceState(null, "", canonicalUrl)' in login_script
    assert 'location.replace(returnHash ? `/${returnHash}` : "/#/overview")' in login_script
    assert 'location.replace(parameters.get("next"))' not in login_script


def test_expired_session_and_logout_use_the_dedicated_login_route() -> None:
    api = (ASSET_ROOT / "api.js").read_text(encoding="utf-8")
    app = (ASSET_ROOT / "app.js").read_text(encoding="utf-8")

    assert (
        "const SAFE_APP_HASH = "
        "/^#\\/(?:overview|cameras|warehouse|integration|camera\\/new|"
        "camera\\/[A-Za-z0-9][A-Za-z0-9_-]{0,39})$/;"
    ) in api
    assert "SAFE_APP_HASH.test(location.hash)" in api
    assert (
        'const returnHash = SAFE_APP_HASH.test(location.hash) ? location.hash : "#/overview";'
        in api
    )
    assert "return `/login?next=${encodeURIComponent(returnHash)}`;" in api
    assert api.count("location.replace(loginUrlForCurrentRoute());") == 2
    assert 'location.replace("/");' not in api

    assert 'location.replace("/login");' in app
    assert 'location.replace("/");' not in app


def test_mobile_header_keeps_the_company_logo_visible() -> None:
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    i18n = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")
    mobile = styles.split("@media (max-width: 620px) {", 1)[1].split(
        "@media (prefers-reduced-motion: reduce)", 1
    )[0]

    assert ".mobile-brand-logo {" in mobile
    assert "display: block;" in mobile
    assert "grid-template-columns: minmax(0, 1fr) auto;" in mobile
    assert ".topbar-heading { grid-column: 1 / -1; grid-row: 2; }" in mobile
    assert 'querySelectorAll("[data-brand-logo]")' in i18n


def test_camera_access_translations_stay_bilingual() -> None:
    source = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")
    vietnamese, english = source.split("  en: {", 1)
    key_pattern = re.compile(r"^    ([A-Za-z][A-Za-z0-9]*):", re.MULTILINE)

    vietnamese_keys = set(key_pattern.findall(vietnamese.split("  vi: {", 1)[1]))
    english_keys = set(key_pattern.findall(english.split("\n  },\n};", 1)[0]))
    assert vietnamese_keys == english_keys
    assert "cameraAccessTitle" in vietnamese_keys
    assert "cameraAccessInvalid" in vietnamese_keys


def test_frontend_modules_have_single_feature_owners() -> None:
    app = (ASSET_ROOT / "app.js").read_text(encoding="utf-8")
    camera_access = (ASSET_ROOT / "camera-access.js").read_text(encoding="utf-8")
    camera_detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    detection_overlay = (ASSET_ROOT / "detection-overlay.js").read_text(encoding="utf-8")
    camera_directory = (ASSET_ROOT / "camera-directory.js").read_text(encoding="utf-8")
    overview_cameras = (ASSET_ROOT / "overview-camera-view.js").read_text(encoding="utf-8")
    warehouse = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")

    assert 'from "./camera-access.js"' in app
    assert 'from "./camera-detail.js"' in app
    assert 'from "./camera-directory.js"' in app
    assert 'from "./overview-camera-view.js"' in app
    assert 'from "./warehouse.js"' in app
    assert "export class CameraAccess" in camera_access
    assert "export class CameraDetail" in camera_detail
    assert 'from "./detection-overlay.js"' in camera_detail
    assert "export function renderDetectionOverlay" in detection_overlay
    assert "export class CameraDirectory" in camera_directory
    assert "export class OverviewCameraView" in overview_cameras
    assert warehouse.count('const table = document.createElement("table")') == 2
    assert 'image.role = "button"' in warehouse
    assert 'image.tabIndex = 0' in warehouse
    assert 'event.key === "Enter" || event.key === " "' in warehouse
    assert "dialog.showModal()" in warehouse
    assert ".image-lightbox-dialog::backdrop" in styles
    assert "export class WarehouseView" in warehouse
    assert "prototype." not in (
        app + camera_access + camera_detail + camera_directory + overview_cameras + warehouse
    )
    assert "window.openCamera" not in app + camera_detail
    assert "PAGE.replace" not in "".join(
        path.read_text(encoding="utf-8")
        for path in ASSET_ROOT.glob("*.js")
    )


def test_camera_debug_preferences_are_server_owned() -> None:
    detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    streams = (ASSET_ROOT / "camera-stream.js").read_text(encoding="utf-8")

    assert "persistDisplayPreferences()" in detail
    assert "draw_detections: drawDetections" in detail
    assert "debug_enabled: debugEnabled" in detail
    assert "apriltag_draw_detections" not in detail + streams
    assert "apriltag_debug_enabled" not in detail + streams
    assert "camera.draw_detections ? camera.overlay : null" in streams


def test_slot_camera_assignments_are_many_to_many_and_visible_on_overview() -> None:
    camera_detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    warehouse = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")

    # Migrating a legacy grid must not invent an all-camera assignment.
    assert "views: []" in camera_detail
    # Recommissioning one camera replaces only that camera's views and leaves
    # views from every other camera untouched.
    assert ".filter(view => view.camera_id !== cameraId)" in camera_detail
    assert "views: [...slot.views, view]" in camera_detail
    assert "applyRoiAssignments" in camera_detail
    assert "draftRoiAssignments" in camera_detail
    assert "roiWarehouseDuplicate" in camera_detail
    assert "slot-camera-assignments" in warehouse
    assert ".slot-camera-badge" in styles
    assert 'slotNoCamera: "Chưa có camera"' in translations
    assert 'slotNoCamera: "No camera assigned"' in translations
    assert "const usedTagIds = new Set(" in warehouse
    assert "generatedTagId(rowNumber, column)" in warehouse


def test_manual_roi_can_be_commissioned_without_replacing_the_drawn_region() -> None:
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    camera_detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")

    assert 'id="roiScanSelected"' in page
    assert "async scanSelectedRoi()" in camera_detail
    assert "JSON.stringify({roi: this.draftRois[index]})" in camera_detail
    assert "this.draftScanDetections[index] = matching[0]" in camera_detail
    assert "detection.tag_id === slot.tag_id" in camera_detail
    assert "roiScanAssignFirst" in translations
    assert "roiScanSelectedFound" in translations
    assert 'id="roiManualReference"' in page
    assert "async createManualReference()" in camera_detail
    assert 'reference_status: reference.reference_status' in camera_detail
    assert "PENDING_VERIFICATION" in camera_detail
    assert "roiManualReferencePending" in translations
    assert 'canvas.addEventListener("pointerdown", event =>' in camera_detail
    assert "this.cornerPoints.length < 4" in camera_detail
    assert "this.orderQuadCorners(this.cornerPoints)" in camera_detail
    assert "manual_corners: corners" in camera_detail
    assert "corners: this.draftRois[index].manual_corners" in camera_detail
    assert "this.selectedRoiIndex = this.draftRois.length - 1" in camera_detail
    assert "this.draftScanDetections.some(reference => reference !== null)" in camera_detail


def test_overview_warns_about_confirmed_geometry_changes() -> None:
    streams = (ASSET_ROOT / "camera-stream.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")

    assert "camera.geometry_status" in streams
    assert "camera.geometry_alert_slots" in streams
    assert 'geometryStatus === "CHANGED"' in streams
    assert ".camera-geometry-alert.geometry-changed" in styles
    assert "cameraGeometryChangedAlert" in translations


def test_navigation_starts_with_overview_and_output_is_mqtt_only() -> None:
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    integration = (ASSET_ROOT / "integration.js").read_text(encoding="utf-8")

    navigation = page.split('<nav id="mainNavigation"', 1)[1].split("</nav>", 1)[0]
    assert navigation.index('data-route="overview"') < navigation.index(
        'data-route="integration"'
    )
    assert 'id="integrationMode"' not in page
    assert 'id="integrationApiPanel"' not in page
    assert 'id="integrationProjectId"' not in page
    assert 'id="integrationCompanyId"' in page
    assert 'id="integrationSiteId"' in page
    assert 'id="integrationWarehouseId"' in page
    assert 'id="integrationFormat"' not in page
    assert 'id="integrationMqttJsonTopic"' in page
    assert 'id="integrationMqttBitsTopic"' in page
    assert 'id="integrationMqttAlertsTopic"' in page
    assert "integrationApi" not in integration
    assert "payload_format" not in integration
    assert "warehouse/vision/${company}/${site}/${warehouse}" in integration
    assert "`${base}/alerts/json`" in integration


def test_detection_overlay_uses_three_hamming_quality_levels() -> None:
    overlay = (ASSET_ROOT / "detection-overlay.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")

    assert "export function detectionQuality" in overlay
    assert 'hamming === 0) return {className: "quality-clean"' in overlay
    assert 'hamming === 1) return {className: "quality-corrected"' in overlay
    assert 'return {className: "quality-warning"' in overlay
    assert 'text.classList.add("detection-label", quality.className)' in overlay
    assert 'polygon.setAttribute("aria-label"' in overlay
    assert ".detection-overlay .quality-clean" in styles
    assert ".detection-overlay .quality-corrected" in styles
    assert ".detection-overlay .quality-warning" in styles
    assert "stroke-dasharray: 8 4;" in styles
    assert "stroke-dasharray: 3 2;" in styles


def test_bit_match_debug_prioritizes_decision_and_avoids_wide_table() -> None:
    camera_detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    overlay = (ASSET_ROOT / "detection-overlay.js").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")

    assert "matcherQualityScore" in camera_detail
    assert "matcherReadablePercent" in camera_detail
    assert "confidence_percent ?? detection.tag_visibility_percent" in camera_detail
    assert "matcher-primary-metrics" in camera_detail
    assert "matcher-technical-details" in camera_detail
    assert "this.openMatcherDetails = new Set()" in camera_detail
    assert "details.open = this.openMatcherDetails.has(detailsKey)" in camera_detail
    assert 'details.addEventListener("toggle"' in camera_detail
    assert 'list.className = "matcher-debug-list"' in camera_detail
    assert "điểm chất lượng mẫu" in overlay
    assert 'matcherQualityScore: "Điểm chất lượng mẫu"' in translations
    assert 'matcherRequiredBits: "Điều kiện nhìn thấy: ít nhất {count} bit khớp"' in translations
    assert 'matcherReadablePercent: "Phần mã đọc được"' in translations
    assert "referenceRescanLabel(runtime.reference_rescan)" in camera_detail
    assert 'runtimeReferenceRescan: "Tái định vị toàn khung"' in translations
    assert "referenceRescanAmbiguous" in translations
    assert "this.relocationHistoryDetails(detection)" in camera_detail
    assert "/reference-history?${query}" in camera_detail
    assert "/api/reference-relocations/${encodeURIComponent(event.id)}/image.jpg" in camera_detail
    assert 'image.loading = "lazy"' in camera_detail
    assert "relocationHistoryRetention" in translations


def test_webui_contract_supports_fault_and_processing_stale() -> None:
    app = (ASSET_ROOT / "app.js").read_text(encoding="utf-8")
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    warehouse = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")
    streams = (ASSET_ROOT / "camera-stream.js").read_text(encoding="utf-8")
    directory = (ASSET_ROOT / "camera-directory.js").read_text(encoding="utf-8")

    assert (
        'const STATE_CLASSES = ["empty", "occupied", "unknown", "fault", "misaligned", "candidate"]'
        in warehouse
    )
    assert 'MISALIGNED: "misaligned"' in warehouse
    assert "FAULT: \"fault\"" in warehouse
    assert "processing_stale" in streams
    assert 'from "./detection-overlay.js"' in streams
    assert "processing_stale" in directory
    assert 'this.text("allIds")' in streams
    assert 'this.text("allIds")' in directory
    assert "cameraTags" not in page + detail
    assert "suspend(host)" in streams
    assert "pause(host)" in streams
    assert 'image.removeAttribute("src")' in streams
    assert "host.replaceChildren()" in streams
    assert "activeCameraIds.clear();" in streams
    assert "this.activeByHost = new WeakMap();" in streams
    assert "this.activeOwnerByCameraId = new Map();" in streams
    assert "setActive(host, cameraId, active)" in streams
    assert "host.querySelectorAll(\"[data-camera-id]\")" in streams
    assert "overviewCameras.suspend();" in app
    assert 'if (viewName !== "camera") detail.suspendPreview();' in app
    assert "this.streams.suspend(this.preview);" in detail
    assert "this.streams.pause(this.preview);" in detail
    assert "this.streams.isActive(this.preview, item.id)" in detail
    assert 'document.addEventListener("visibilitychange"' in app
    assert 'window.addEventListener("pagehide"' in app


def test_overview_camera_view_supports_carousel_grid_and_wide_modes() -> None:
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    source = (ASSET_ROOT / "overview-camera-view.js").read_text(encoding="utf-8")

    assert 'id="cameraLayoutControl"' in page
    assert 'data-camera-layout="single"' in page
    assert 'data-camera-layout="grid"' in page
    assert 'id="overviewCarouselNav"' in page
    assert 'id="overviewFullscreen"' in page
    assert "move(direction)" in source
    assert "setPointerCapture" in source
    assert "% this.cameras.length" in source
    assert "setExpanded(expanded)" in source
    assert 'this.panel.classList.toggle("is-wide", expanded)' in source
    assert ".camera-grid.camera-grid-single" in styles
    assert "#overviewCameraPanel.is-wide" in styles


def test_warehouse_dimensions_use_family_capacity_instead_of_fixed_fifty() -> None:
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    source = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")

    assert 'id="warehouseRows" type="number" min="1" max="1000"' in page
    assert 'id="warehouseColumns" type="number" min="1" max="1000"' in page
    assert 'id="warehouseGridConstraint"' in page
    assert "Math.floor(limit / validColumns)" in source
    assert "Math.floor(limit / validRows)" in source
    assert "this.rows.max = String(maximumRows)" in source
    assert "this.columns.max = String(maximumColumns)" in source
    assert "maximumRows: this.formatNumber(maximumRows)" in source
    assert "maximumColumns: this.formatNumber(maximumColumns)" in source
    assert "warehouseGridUsageExceeded" in source
    assert 'this.text("warehouseRows"), 1, 50' not in source


def test_roi_has_one_state_machine_and_one_listener_per_action() -> None:
    source = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")

    assert 'this.mode = "idle"' in source
    assert 'this.mode = "loading"' in source
    assert 'this.mode = "selecting"' in source
    assert 'this.mode = "saving"' in source
    assert source.count('this.setupButton.addEventListener("click"') == 1
    assert source.count('this.finishButton.addEventListener("click"') == 1
    assert source.count('this.resetButton.addEventListener("click"') == 1
    assert source.count('this.form.addEventListener("submit"') == 1


def test_camera_image_profile_uses_progressive_disclosure() -> None:
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    source = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")

    assert 'id="cameraAutomaticSetup"' in page
    assert 'aria-controls="cameraManualSettings"' in page
    assert 'id="cameraManualSettings" class="camera-manual-settings" hidden' in page
    assert 'resolution_mode: "auto"' in source
    assert 'this.manualSettings.hidden = automatic;' in source
    assert 'this.setupModeToggle.setAttribute("aria-expanded", String(!automatic));' in source


def test_camera_performance_mode_uses_progressive_disclosure() -> None:
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    source = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")

    assert 'id="cameraAutomaticSetup"' in page
    assert 'aria-controls="cameraManualSettings"' in page
    assert 'data-i18n="automaticSetup"' in page
    assert 'id="cameraDetectorMaxWidth"' in page
    assert 'id="cameraDetectorMaxWidth" type="number" min="320" max="3840"' in page
    assert 'id="cameraMinimumTagEdge"' in page
    assert 'performance_mode: "auto"' in source
    assert 'detector_max_width: 1280' in source
    assert 'this.manualSettings.hidden = automatic;' in source
    assert 'performance_mode: automaticSetup ? "auto" : "manual"' in source
    assert 'detector_max_width: Number(' in source
    assert 'minimum_working_tag_edge_px: Number(' in source
    assert "detectorWorkWidth:" in translations
    assert "minimumReadableTagEdge:" in translations


def test_camera_debug_renders_effective_adaptive_runtime_metrics() -> None:
    source = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")

    assert "renderAdaptiveMetrics()" in source
    for field in (
        "effective_detector_width",
        "effective_detector_height",
        "effective_detector_threads",
        "effective_quad_decimate",
        "source_width",
        "source_height",
        "detector_backend",
        "decode_backend",
        "decode_fallback_reason",
        "adaptive_state",
        "adaptive_reason",
    ):
        assert field in source
    assert ".camera-runtime-metrics" in styles
    assert ".camera-decode-fallback" in styles
    assert "runtimeDetectorResolution:" in translations
    assert "runtimeSourceResolution:" in translations
    assert "decodeBackendHardware:" in translations
    assert "runtimeDecodeFallback:" in translations
    assert "adaptiveStateCpuLimited:" in translations
    assert "adaptiveReasonLabel(reason)" in source
    assert "adaptiveReasonLatencyAboveBudget:" in translations


def test_camera_debug_explains_hamming_corrections_in_words() -> None:
    source = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")

    assert "hammingStatus(value)" in source
    assert 'cameraDebugHammingClean' in source
    assert 'cameraDebugHammingCorrected' in source
    assert 'cameraDebugHammingWarning' in source
    assert 'cell.setAttribute("aria-label", hamming.description)' in source
    assert ".camera-debug-hamming.is-warning" in styles
    assert 'cameraDebugHamming: "Đọc mã (Hamming)"' in translations


def test_http_ignores_normal_browser_disconnects_while_writing_a_response() -> None:
    source = (PACKAGE_ROOT / "web" / "http.py").read_text(encoding="utf-8")

    assert "CLIENT_DISCONNECT_ERRORS" in source
    assert source.count("except CLIENT_DISCONNECT_ERRORS:") == 5
    assert "TimeoutError" in source
    assert "self.connection.settimeout(5.0)" in source


def test_webui_sse_keeps_liveness_and_uses_view_aware_metric_refresh() -> None:
    source = (ASSET_ROOT / "app.js").read_text(encoding="utf-8")

    assert 'addEventListener("heartbeat"' in source
    assert "lastSseMessageTime = Date.now()" in source
    assert "function activeStatusPollIntervalMs()" in source
    assert 'state.route.startsWith("camera/")' in source
    assert 'state.overviewMode === "cameras"' in source
    assert "warehouse.tickDurations()" in source
    assert "if (!sseHealthy || reconciliationDue)" in source


def test_web_requests_abort_when_a_response_stalls() -> None:
    source = (ASSET_ROOT / "api.js").read_text(encoding="utf-8")

    assert "const API_TIMEOUT_MS = 8000;" in source
    assert "const IMAGE_TIMEOUT_MS = 10000;" in source
    assert "new AbortController()" in source
    assert "setTimeout(() => controller.abort(), timeoutMs)" in source
    assert "clearTimeout(timeout);" in source


def test_camera_online_glow_is_driven_by_runtime_state() -> None:
    streams = (ASSET_ROOT / "camera-stream.js").read_text(encoding="utf-8")
    directory = (ASSET_ROOT / "camera-directory.js").read_text(encoding="utf-8")
    detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")

    assert 'classList.toggle("is-online", camera.state === "online")' in streams
    assert 'classList.toggle("is-online", state === "online")' in directory
    assert 'classList.toggle("is-online", runtime.state === "online")' in detail


def test_card_hover_glow_only_targets_hover_capable_pointers() -> None:
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    metric_block = styles.split(".metric {", 1)[1].split("}", 1)[0]

    assert "@media (hover: hover) and (pointer: fine)" in styles
    assert ".metric:hover" in styles
    assert ".camera-card.is-online:hover" in styles
    assert "border-color" not in metric_block
    assert "box-shadow" not in metric_block
    assert "--glow-shadow:" in styles
    assert "box-shadow: var(--glow-shadow)" in styles
    assert "--online-glow" not in styles
    assert "transform: translateY(-3px)" in styles
    assert ".event-list:hover" not in styles


def test_warehouse_settings_groups_are_pinned_to_one_row() -> None:
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")

    settings_block = styles.split(".warehouse-settings {", 1)[1].split("}", 1)[0]
    assert "justify-content: space-between;" in settings_block
    assert "justify-self: stretch;" in settings_block
    assert "width: 100%;" in settings_block
    assert "min-width: 0;" in settings_block

    for selector, column in (
        (".warehouse-settings-heading {", "1"),
        (".warehouse-setup-fields {", "2 / 5"),
        (".warehouse-settings-actions {", "5 / 7"),
    ):
        block = styles.split(selector, 1)[1].split("}", 1)[0]
        assert f"grid-column: {column};" in block
        assert "grid-row: 1;" in block

    for selector, column in (
        (".warehouse-settings > h3 {", "1"),
        (".warehouse-settings > .field-grid.two-columns {", "2 / 4"),
        (".warehouse-settings > .field:not(.field-grid) {", "4"),
        (".warehouse-settings > #warehouseGenerate {", "5"),
        (".warehouse-settings > #warehouseSave {", "6"),
    ):
        block = styles.split(selector, 1)[1].split("}", 1)[0]
        assert f"grid-column: {column};" in block
        assert "grid-row: 1;" in block


def test_warehouse_family_preview_and_grid_actions_share_field_alignment() -> None:
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    warehouse_layout = styles.split(".warehouse-family-summary {", 1)[1].split(
        ".count-chip", 1
    )[0]

    title_position = page.index('id="warehouseFamilyTitle"')
    sample_position = page.index('class="warehouse-tag-sample"')
    copy_position = page.index('class="warehouse-family-copy"')
    assert title_position < sample_position < copy_position
    assert "grid-template-rows: auto 84px;" in warehouse_layout
    assert ".warehouse-family-summary > .field-label {" in warehouse_layout
    assert "align-self: start;" in warehouse_layout
    assert "margin-top: 23px;" in warehouse_layout


def test_warehouse_mobile_layout_is_contained_inside_the_viewport() -> None:
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    mobile = styles.split("@media (max-width: 620px) {", 1)[1].split(
        "@media (prefers-reduced-motion: reduce)", 1
    )[0]

    assert "#view-warehouse { overflow-x: clip; }" in mobile
    assert "grid-template-columns: repeat(3, minmax(0, 1fr));" in mobile
    assert ".warehouse-settings-heading {" in mobile
    assert ".warehouse-settings-actions {" in mobile
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in mobile
    assert "margin-top: 0;" in mobile
    assert ".warehouse-board { padding: 12px; overflow: hidden; }" in mobile
    assert "overscroll-behavior-inline: contain;" in mobile
    assert ".warehouse-status-table { min-width: 560px; }" in mobile


def test_empty_slot_timer_has_a_stable_layout_and_uses_backend_age() -> None:
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")
    script = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")

    assert "formatDuration(seconds)" in script
    assert "warehouseStatus.state_age_s" in script
    assert 'timer.className = "empty-duration"' in script
    assert "timer.dataset.ageBaseSeconds" in script
    assert "timer.dataset.ageSampledAt" in script
    assert "tickDurations(now = Date.now())" in script
    assert 'state !== "EMPTY"' in script
    assert "age == null" in script
    duration_block = styles.split(".empty-duration {", 1)[1].split("}", 1)[0]
    assert "min-width: 8ch;" in duration_block
    assert "monospace" in duration_block


def test_slot_history_exposes_a_professional_confirmation_snapshot() -> None:
    script = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")
    translations = (ASSET_ROOT / "i18n.js").read_text(encoding="utf-8")
    styles = (ASSET_ROOT / "app.css").read_text(encoding="utf-8")

    assert "renderHistoryDiagnostics(event" in script
    assert "historyReasonLabel(reason)" in script
    assert "slotHistoryTechnicalSnapshot" in script
    assert (
        'slotHistoryTechnicalSnapshot: "Thông số kỹ thuật tại thời điểm xác nhận"'
        in translations
    )
    assert 'slotHistoryReason: "Cơ sở xác nhận: {reason}"' in translations
    assert ".slot-history-technical-grid" in styles
    assert ".image-lightbox-diagnostics" in styles
