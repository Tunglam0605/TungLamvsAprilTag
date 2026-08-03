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
    assert "from tunglam_apriltag.web.http import make_handler" in source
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


def test_login_focus_does_not_scroll_the_centered_card() -> None:
    login_script = (ASSET_ROOT / "login.js").read_text(encoding="utf-8")

    assert 'matchMedia("(pointer: fine)")' in login_script
    assert "focus({preventScroll: true})" in login_script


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
    camera_directory = (ASSET_ROOT / "camera-directory.js").read_text(encoding="utf-8")
    overview_cameras = (ASSET_ROOT / "overview-camera-view.js").read_text(encoding="utf-8")
    warehouse = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")

    assert 'from "./camera-access.js"' in app
    assert 'from "./camera-detail.js"' in app
    assert 'from "./camera-directory.js"' in app
    assert 'from "./overview-camera-view.js"' in app
    assert 'from "./warehouse.js"' in app
    assert "export class CameraAccess" in camera_access
    assert "export class CameraDetail" in camera_detail
    assert "export class CameraDirectory" in camera_directory
    assert "export class OverviewCameraView" in overview_cameras
    assert "export class WarehouseView" in warehouse
    assert "prototype." not in (
        app + camera_access + camera_detail + camera_directory + overview_cameras + warehouse
    )
    assert "window.openCamera" not in app + camera_detail
    assert "PAGE.replace" not in "".join(
        path.read_text(encoding="utf-8")
        for path in ASSET_ROOT.glob("*.js")
    )


def test_webui_contract_supports_fault_and_processing_stale() -> None:
    app = (ASSET_ROOT / "app.js").read_text(encoding="utf-8")
    page = (ASSET_ROOT / "app.html").read_text(encoding="utf-8")
    detail = (ASSET_ROOT / "camera-detail.js").read_text(encoding="utf-8")
    warehouse = (ASSET_ROOT / "warehouse.js").read_text(encoding="utf-8")
    streams = (ASSET_ROOT / "camera-stream.js").read_text(encoding="utf-8")
    directory = (ASSET_ROOT / "camera-directory.js").read_text(encoding="utf-8")

    assert (
        'const STATE_CLASSES = ["empty", "occupied", "unknown", "fault", "candidate"]'
        in warehouse
    )
    assert "FAULT: \"fault\"" in warehouse
    assert "processing_stale" in streams
    assert "processing_stale" in directory
    assert 'this.text("allIds")' in streams
    assert 'this.text("allIds")' in directory
    assert "cameraTags" not in page + detail
    assert "suspend(host)" in streams
    assert "host.replaceChildren()" in streams
    assert "this.activeFor(host).clear();" in streams
    assert "this.activeByHost = new WeakMap();" in streams
    assert "setActive(host, cameraId, active)" in streams
    assert "host.querySelectorAll(\"[data-camera-id]\")" in streams
    assert "overviewCameras.suspend();" in app
    assert 'if (viewName !== "camera") detail.suspendPreview();' in app
    assert "this.streams.suspend(this.preview);" in detail
    assert "this.streams.isActive(this.preview, item.id)" in detail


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
    assert ".event-list:hover { transform: none; }" in styles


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
    assert ".warehouse-board { padding: 12px; overflow: hidden; }" in mobile
    assert "overscroll-behavior-inline: contain;" in mobile
    assert ".warehouse-status-table { min-width: 560px; }" in mobile
