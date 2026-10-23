"""On-demand WebUI preview and evidence encoding for camera workers."""

from __future__ import annotations

import dataclasses
import itertools
import threading
import time
from typing import Any, Callable

import cv2
import numpy as np

from tunglam_apriltag.camera.models import CameraSnapshot
from tunglam_apriltag.compat.fast_jpeg import encode_jpeg


@dataclasses.dataclass(frozen=True)
class PreviewProfile:
    """One WebUI-only JPEG profile; detector frames are never resized here."""

    maximum_width: int | None
    quality: int
    maximum_fps: float | None


PREVIEW_PROFILES: dict[str, PreviewProfile] = {
    "smooth": PreviewProfile(maximum_width=1280, quality=72, maximum_fps=10.0),
    # Internal default for LIVE_MONITOR cameras: keep 15 FPS motion while
    # bounding decode/copy/JPEG cost for multi-camera viewing.
    "live": PreviewProfile(maximum_width=1280, quality=76, maximum_fps=15.0),
    # Recognition may consume the camera's native 20/25 FPS, while WebUI stays
    # at the smoother and substantially lighter 15 FPS proven by the baseline.
    "high": PreviewProfile(maximum_width=1920, quality=80, maximum_fps=15.0),
    "original": PreviewProfile(maximum_width=None, quality=82, maximum_fps=15.0),
}
DEFAULT_PREVIEW_PROFILE = "high"
LEGACY_PREVIEW_PROFILE = "original"
_JPEG_SEQUENCE = itertools.count(1)


def normalize_preview_profile(value: object) -> str:
    """Return a safe server-side preview profile for untrusted query input."""
    profile = str(value or "").strip().lower()
    return profile if profile in PREVIEW_PROFILES else DEFAULT_PREVIEW_PROFILE


@dataclasses.dataclass(frozen=True)
class _PreviewFrame:
    """One immutable preview job; a newer queued job replaces an older one."""

    frame: np.ndarray
    epoch: int
    debug_detections: tuple[dict[str, Any], ...]
    frame_width: int
    frame_height: int


@dataclasses.dataclass(frozen=True)
class _PreviewVariant:
    """Latest encoded WebUI image for one requested quality profile."""

    jpeg: bytes
    sequence: int
    published_at: float
    debug_detections: tuple[dict[str, Any], ...]
    frame_width: int
    frame_height: int


class CameraPreviewMixin:
    """Preview subsystem mixed into ``CameraWorker`` without owning detection."""

    def _initialize_preview_state(
        self,
        camera_id: str,
        jpeg_encoder: Callable[[np.ndarray, int], bytes | None] = encode_jpeg,
    ) -> None:
        self._preview_jpeg_encoder = jpeg_encoder
        self._preview_lock = threading.Lock()
        self._preview_ready = threading.Condition(self._preview_lock)
        self._preview_clients = 0
        self._preview_profile_clients = {profile: 0 for profile in PREVIEW_PROFILES}
        self._preview_variants: dict[str, _PreviewVariant] = {}
        self._preview_next_encode_at = {profile: 0.0 for profile in PREVIEW_PROFILES}
        self._preview_epoch = 0
        self._pending_preview: _PreviewFrame | None = None
        self._external_color_preview = False
        self._shared_capture_preview = False
        self._latest_color_frame: np.ndarray | None = None
        self._latest_preview_debug: tuple[dict[str, Any], ...] = ()
        self._preview_thread = threading.Thread(
            target=self._encode_previews,
            name=f"apriltag-preview-{camera_id}",
        )

    def snapshot(self, preview_profile: str | None = None) -> CameraSnapshot:
        """Return detector state, optionally joined with one preview variant."""
        with self._lock:
            snapshot = self._snapshot
            if preview_profile is None:
                return snapshot
            variant = self._preview_variants.get(normalize_preview_profile(preview_profile))
            if variant is None:
                return dataclasses.replace(
                    snapshot,
                    jpeg=None,
                    jpeg_sequence=None,
                    jpeg_published_at=None,
                )
            return dataclasses.replace(
                snapshot,
                jpeg=variant.jpeg,
                jpeg_sequence=variant.sequence,
                jpeg_published_at=variant.published_at,
                debug_detections=variant.debug_detections,
                frame_width=variant.frame_width,
                frame_height=variant.frame_height,
            )

    def source_jpeg(
        self,
        *,
        maximum_width: int | None = None,
        quality: int = 82,
    ) -> bytes | None:
        """Encode the newest full frame for ROI setup on demand."""
        with self._frame_ready:
            latest = self._latest_frame
        if latest is None:
            return None
        with self._preview_lock:
            color_frame = self._latest_color_frame
        image = _resize_to_width(
            color_frame if color_frame is not None else latest[0],
            maximum_width,
        )
        return self._preview_jpeg_encoder(image, quality=max(1, min(100, int(quality))))

    def history_evidence_jpeg(
        self,
        *,
        roi: tuple[float, float, float, float] | None = None,
        slot_id: str | None = None,
        tag_id: int | None = None,
        state: str | None = None,
        maximum_width: int | None = 1280,
        quality: int = 76,
    ) -> bytes | None:
        """Encode a full-scene evidence image with the monitored slot highlighted."""
        with self._frame_ready:
            latest = self._latest_frame
        with self._preview_lock:
            color_frame = self._latest_color_frame
        base_frame = (
            color_frame
            if color_frame is not None
            else (latest[0] if latest is not None else None)
        )
        if base_frame is None:
            return None
        if base_frame.ndim == 2:
            base_frame = cv2.cvtColor(base_frame, cv2.COLOR_GRAY2BGR)
        image = _resize_to_width(base_frame.copy(), maximum_width)
        _draw_evidence_roi(image, roi, slot_id=slot_id, tag_id=tag_id, state=state)
        return self._preview_jpeg_encoder(image, quality=max(1, min(100, int(quality))))

    def add_preview_client(self, delta: int, profile: str = LEGACY_PREVIEW_PROFILE) -> None:
        """Enable only the requested WebUI JPEG profile while it has viewers."""
        profile = normalize_preview_profile(profile)
        with self._preview_ready:
            previous = self._preview_clients
            previous_profile = self._preview_profile_clients[profile]
            self._preview_profile_clients[profile] = max(0, previous_profile + delta)
            self._preview_clients = max(0, self._preview_clients + delta)
            if previous_profile == 0 and self._preview_profile_clients[profile] > 0:
                self._preview_next_encode_at[profile] = 0.0
            if previous_profile > 0 and self._preview_profile_clients[profile] == 0:
                self._preview_next_encode_at[profile] = 0.0
                with self._lock:
                    self._preview_variants.pop(profile, None)
            if previous > 0 and self._preview_clients == 0:
                self._pending_preview = None
                self._preview_epoch += 1
                with self._lock:
                    self._preview_variants.clear()
                    self._snapshot = dataclasses.replace(
                        self._snapshot,
                        jpeg=None,
                        jpeg_sequence=None,
                        jpeg_published_at=None,
                        debug_detections=(),
                        frame_width=0,
                        frame_height=0,
                    )
                with self._performance_lock:
                    self._jpeg_latency_ms = None
            self._preview_ready.notify_all()
            active = self._preview_clients > 0
            became_active = previous == 0 and active
        changed = getattr(self, "_preview_clients_changed", None)
        if callable(changed):
            changed(active)
        if became_active and (
            self._external_color_preview or self._shared_capture_preview
        ):
            self._queue_recognition_bootstrap()

    def _use_external_color_preview(self) -> None:
        """Prevent grayscale recognition frames from replacing color preview."""
        with self._preview_ready:
            self._external_color_preview = True

    def _use_shared_capture_preview(self) -> None:
        """Feed WebUI directly from the single BGR RTSP capture."""
        with self._preview_ready:
            self._shared_capture_preview = True

    def _publish_recognition_preview(
        self,
        frame: np.ndarray,
        debug_detections: tuple[dict[str, Any], ...],
    ) -> None:
        """Update overlay data and queue only legacy BGR recognition frames."""
        with self._preview_ready:
            self._latest_preview_debug = debug_detections
            capture_driven = self._external_color_preview or self._shared_capture_preview
        if not capture_driven:
            self._queue_preview(frame, debug_detections)

    def _offer_shared_capture_frame(self, frame: np.ndarray) -> None:
        """Queue one frame before recognition without opening another RTSP source."""
        with self._preview_ready:
            self._latest_color_frame = frame
            if not self._shared_capture_preview or self._preview_clients <= 0:
                return
            debug = self._latest_preview_debug
        self._queue_preview(frame, debug)

    def _offer_external_color_frame(self, frame: np.ndarray) -> None:
        """Queue one BGR frame from the demand-driven independent source."""
        with self._preview_ready:
            self._latest_color_frame = frame
            debug = self._latest_preview_debug
        self._queue_preview(frame, debug)

    def _queue_recognition_bootstrap(self) -> None:
        """Show the current GRAY8 frame while a color RTSP keyframe is pending."""
        with self._frame_ready:
            latest = self._latest_frame
        if latest is None:
            return
        with self._preview_lock:
            debug = self._latest_preview_debug
        self._queue_preview(latest[0], debug)

    def _has_preview_clients(self) -> bool:
        with self._preview_lock:
            return self._preview_clients > 0

    def _external_preview_capture_options(self) -> tuple[int | None, float | None]:
        """Return the largest active profile needed by the color RTSP source."""
        with self._preview_lock:
            profiles = tuple(
                PREVIEW_PROFILES[name]
                for name, clients in self._preview_profile_clients.items()
                if clients > 0
            )
        if not profiles:
            return None, None
        maximum_width = (
            None
            if any(profile.maximum_width is None for profile in profiles)
            else max(int(profile.maximum_width or 0) for profile in profiles)
        )
        maximum_fps = (
            None
            if any(profile.maximum_fps is None for profile in profiles)
            else max(float(profile.maximum_fps or 0.0) for profile in profiles)
        )
        return maximum_width, maximum_fps

    def _record_jpeg_latency(self, jpeg_latency_ms: float) -> None:
        with self._performance_lock:
            self._jpeg_latency_ms = self._ewma(self._jpeg_latency_ms, jpeg_latency_ms)

    def _queue_preview(
        self,
        frame: np.ndarray,
        debug_detections: tuple[dict[str, Any], ...],
    ) -> None:
        """Offer a processed ROI to the encoder without blocking detection."""
        with self._preview_ready:
            if self._stop_event.is_set() or self._preview_clients <= 0:
                return
            self._pending_preview = _PreviewFrame(
                frame=frame,
                epoch=self._preview_epoch,
                debug_detections=debug_detections,
                frame_width=frame.shape[1],
                frame_height=frame.shape[0],
            )
            self._preview_ready.notify()

    def _next_preview(self) -> _PreviewFrame | None:
        with self._preview_ready:
            while not self._stop_event.is_set() and self._pending_preview is None:
                self._preview_ready.wait(timeout=0.25)
            if self._stop_event.is_set():
                return None
            preview = self._pending_preview
            self._pending_preview = None
            return preview

    def _encode_previews(self) -> None:
        """Encode active WebUI profiles without ever blocking detector work."""
        while not self._stop_event.is_set():
            preview = self._next_preview()
            if preview is None:
                return
            with self._preview_ready:
                active_profiles = tuple(
                    profile
                    for profile, clients in self._preview_profile_clients.items()
                    if clients > 0
                )
            total_latency_ms = 0.0
            for profile_name in active_profiles:
                profile = PREVIEW_PROFILES[profile_name]
                now = time.perf_counter()
                if not self._preview_frame_is_due(profile_name, profile, now):
                    continue
                image = _resize_to_width(preview.frame, profile.maximum_width)
                started_at = time.perf_counter()
                jpeg = self._preview_jpeg_encoder(image, quality=profile.quality)
                encoded_at = time.perf_counter()
                total_latency_ms += (encoded_at - started_at) * 1000.0
                if jpeg is None:
                    continue
                with self._preview_ready:
                    if (
                        self._stop_event.is_set()
                        or self._preview_profile_clients[profile_name] <= 0
                        or preview.epoch != self._preview_epoch
                    ):
                        continue
                    variant = _PreviewVariant(
                        jpeg=jpeg,
                        sequence=next(_JPEG_SEQUENCE),
                        published_at=time.time(),
                        debug_detections=preview.debug_detections,
                        frame_width=preview.frame_width,
                        frame_height=preview.frame_height,
                    )
                with self._lock:
                    self._preview_variants[profile_name] = variant
                    self._snapshot = dataclasses.replace(
                        self._snapshot,
                        jpeg=variant.jpeg,
                        jpeg_sequence=variant.sequence,
                        jpeg_published_at=variant.published_at,
                        debug_detections=variant.debug_detections,
                        frame_width=variant.frame_width,
                        frame_height=variant.frame_height,
                    )
            if total_latency_ms > 0.0:
                self._record_jpeg_latency(total_latency_ms)

    def _preview_frame_is_due(
        self,
        profile_name: str,
        profile: PreviewProfile,
        now: float,
    ) -> bool:
        """Schedule capped previews without accidentally halving source FPS."""
        if profile.maximum_fps is None:
            return True
        interval = 1.0 / profile.maximum_fps
        deadline = self._preview_next_encode_at[profile_name]
        # Camera/decoder timing is never phase-perfect. At 15 FPS, rejecting a
        # frame that arrives only a few milliseconds before the nominal deadline
        # creates visible cadence differences between otherwise identical feeds.
        # Accept a small early window while preserving the long-term deadline
        # cadence, so jitter is absorbed without turning the limiter into "no cap".
        jitter_tolerance = min(0.010, interval * 0.20)
        if deadline > 0.0 and now + jitter_tolerance < deadline:
            return False
        if deadline <= 0.0 or now - deadline >= interval:
            self._preview_next_encode_at[profile_name] = now + interval
        else:
            self._preview_next_encode_at[profile_name] = deadline + interval
        return True

    def _invalidate_preview(self) -> None:
        """Discard queued/in-flight output after a stream or processing failure."""
        with self._preview_ready:
            self._pending_preview = None
            self._preview_epoch += 1
            with self._lock:
                self._preview_variants.clear()
            self._preview_ready.notify_all()


def _resize_to_width(image: np.ndarray, maximum_width: int | None) -> np.ndarray:
    if maximum_width is None or image.shape[1] <= maximum_width:
        return image
    scale = maximum_width / image.shape[1]
    return cv2.resize(
        image,
        (maximum_width, max(1, round(image.shape[0] * scale))),
        interpolation=cv2.INTER_AREA,
    )


def _draw_evidence_roi(
    image: np.ndarray,
    roi: tuple[float, float, float, float] | None,
    *,
    slot_id: str | None,
    tag_id: int | None,
    state: str | None,
) -> None:
    if roi is None or len(roi) != 4:
        return
    rx, ry, rw, rh = roi
    if rw <= 0.001 or rh <= 0.001 or (
        rw >= 0.999 and rh >= 0.999 and rx <= 0.001 and ry <= 0.001
    ):
        return
    height, width = image.shape[:2]
    x1 = max(0, min(width - 1, int(round(rx * width))))
    y1 = max(0, min(height - 1, int(round(ry * height))))
    x2 = max(0, min(width - 1, int(round((rx + rw) * width))))
    y2 = max(0, min(height - 1, int(round((ry + rh) * height))))
    if x2 <= x1 + 4 or y2 <= y1 + 4:
        return
    color = (
        (50, 205, 50)
        if state == "EMPTY"
        else ((0, 140, 255) if state == "OCCUPIED" else (0, 215, 255))
    )
    cv2.rectangle(image, (x1, y1), (x2, y2), (10, 15, 25), thickness=5)
    cv2.rectangle(image, (x1, y1), (x2, y2), color, thickness=3)
    label_parts = []
    if slot_id:
        label_parts.append(str(slot_id))
    if tag_id is not None:
        label_parts.append(f"Tag {tag_id}")
    if state:
        label_parts.append("TRONG" if state == "EMPTY" else "CO HANG")
    label_text = " - ".join(label_parts)
    if not label_text:
        return
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale_font = max(0.42, min(0.65, width / 1800.0))
    (text_width, text_height), _ = cv2.getTextSize(label_text, font, scale_font, 1)
    box_x1 = max(0, x1)
    box_y1 = max(0, y1 - text_height - 10)
    box_x2 = min(width - 1, x1 + text_width + 12)
    box_y2 = max(text_height + 10, y1)
    cv2.rectangle(image, (box_x1, box_y1), (box_x2, box_y2), (15, 23, 42), -1)
    cv2.rectangle(image, (box_x1, box_y1), (box_x2, box_y2), color, 1)
    cv2.putText(
        image,
        label_text,
        (box_x1 + 6, box_y2 - 5),
        font,
        scale_font,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )

