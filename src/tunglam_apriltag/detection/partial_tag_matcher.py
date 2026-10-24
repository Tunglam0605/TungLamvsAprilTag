"""Lightweight visibility matching against one already commissioned AprilTag."""

from __future__ import annotations

import dataclasses
import math
import time
from enum import Enum
from typing import Callable

import cv2
import numpy as np

from tunglam_apriltag.detection.geometry_guard import GeometryAssessment
from tunglam_apriltag.detection.tag_reference import ExpectedTagPattern


class CellReading(str, Enum):
    """A sampled data cell can be confidently black/white or unreadable."""

    BLACK = "BLACK"
    WHITE = "WHITE"
    UNKNOWN = "UNKNOWN"


@dataclasses.dataclass(frozen=True)
class AdaptiveEmptyReferenceSnapshot:
    """Validated, frame-free state needed to restore an adaptive empty model."""

    reference: tuple[float, ...]
    samples: int
    updated_at: float | None = None
    initial_thumbnails: tuple[bytes, ...] = ()
    recent_thumbnails: tuple[bytes, ...] = ()


@dataclasses.dataclass(frozen=True)
class TagVisibilityResult:
    """Deterministic evidence produced for one configured slot view."""

    expected_tag_id: int
    total_bits: int
    readable_bits: int
    matched_bits: int
    mismatched_bits: int
    unknown_bits: int
    coverage_ratio: float
    match_ratio: float
    visibility_score: float
    visible: bool
    matcher_latency_ms: float
    readings: tuple[CellReading, ...] = ()
    contrast_quality: float = 1.0
    sharpness_quality: float = 1.0
    required_matched_bits: int = 18
    alignment_offset_x_px: float = 0.0
    alignment_offset_y_px: float = 0.0
    alignment_searched: bool = False
    adaptive_reference_ready: bool = False
    adaptive_reference_samples: int = 0
    empty_reference_similarity: float | None = None
    visibility_source: str = "bit_match"
    adaptive_shadow_match: bool = False

    @property
    def tag_visibility_percent(self) -> float:
        """Return visibility on the operator-facing 0..100 scale."""
        return self.visibility_score * 100.0


@dataclasses.dataclass(frozen=True)
class SlotVisibilityEvidence:
    """Matcher evidence already associated with one configured physical slot."""

    slot_id: str
    tag_id: int
    result: TagVisibilityResult
    reference_corners: tuple[tuple[float, float], ...] = ()
    geometry: GeometryAssessment | None = None
    commissioning_status: str = "ACTIVE"

    @property
    def occupancy_eligible(self) -> bool:
        """Pending manual geometry must never vote on warehouse occupancy."""
        return self.commissioning_status in {"ACTIVE", "RUNTIME_VERIFIED"}

    @property
    def safe_for_missing_evidence(self) -> bool:
        """Reject only missing evidence proven unsafe by independent geometry."""
        return not (
            not self.result.visible
            and self.geometry is not None
            and self.geometry.blocks_missing_evidence
        )


class PartialTagMatcher:
    """Compare sampled cells with one expected codeword without decoding an ID."""

    def __init__(
        self,
        pattern: ExpectedTagPattern,
        normalized_corners: tuple[tuple[float, float], ...],
        *,
        normalized_roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        visible_threshold: float = 0.5,
        minimum_matched_bits: int = 18,
        pixels_per_cell: int = 12,
        central_sample_ratio: float = 0.5,
        minimum_contrast: float = 18.0,
        ambiguous_fraction: float = 0.14,
        match_exponent: float = 3.0,
        adaptive_empty_enabled: bool = True,
        adaptive_empty_mode: str = "assist",
        adaptive_empty_min_samples: int = 5,
        adaptive_empty_similarity_threshold: float = 0.96,
        adaptive_empty_ready_callback: Callable[[AdaptiveEmptyReferenceSnapshot], None]
        | None = None,
    ) -> None:
        """Cache all constant geometry and thresholds for one slot/camera view."""
        if len(normalized_corners) != 4 or any(
            len(point) != 2 or any(value < 0.0 or value > 1.0 for value in point)
            for point in normalized_corners
        ):
            raise ValueError("normalized_corners must contain four points in [0, 1]")
        if not 0.0 <= visible_threshold <= 1.0:
            raise ValueError("visible_threshold must be in [0, 1]")
        if minimum_matched_bits < 1:
            raise ValueError("minimum_matched_bits must be at least 1")
        roi_x, roi_y, roi_width, roi_height = normalized_roi
        if (
            roi_x < 0.0
            or roi_y < 0.0
            or roi_width <= 0.0
            or roi_height <= 0.0
            or roi_x + roi_width > 1.0
            or roi_y + roi_height > 1.0
        ):
            raise ValueError("normalized_roi must stay inside [0, 1]")
        if pixels_per_cell < 4:
            raise ValueError("pixels_per_cell must be at least 4")
        if not 0.1 <= central_sample_ratio <= 0.9:
            raise ValueError("central_sample_ratio must be in [0.1, 0.9]")
        if match_exponent < 1.0:
            raise ValueError("match_exponent must be at least 1")
        if adaptive_empty_mode not in {"assist", "shadow"}:
            raise ValueError("adaptive_empty_mode must be 'assist' or 'shadow'")
        if adaptive_empty_min_samples < 1:
            raise ValueError("adaptive_empty_min_samples must be at least 1")
        if not 0.0 <= adaptive_empty_similarity_threshold <= 1.0:
            raise ValueError("adaptive_empty_similarity_threshold must be in [0, 1]")
        self.pattern = pattern
        self.normalized_corners = np.asarray(normalized_corners, dtype=np.float32)
        self.normalized_roi = normalized_roi
        self.visible_threshold = visible_threshold
        self.minimum_matched_bits = minimum_matched_bits
        self.pixels_per_cell = pixels_per_cell
        self.minimum_contrast = minimum_contrast
        self.ambiguous_fraction = ambiguous_fraction
        self.match_exponent = match_exponent
        self.adaptive_empty_enabled = adaptive_empty_enabled
        self.adaptive_empty_mode = adaptive_empty_mode
        self.adaptive_empty_min_samples = adaptive_empty_min_samples
        self.adaptive_empty_similarity_threshold = adaptive_empty_similarity_threshold
        self._adaptive_empty_ready_callback = adaptive_empty_ready_callback
        self._canonical_size = pattern.total_width * pixels_per_cell
        self._destination_corners = self._make_destination_corners()
        self._sample_y, self._sample_x = self._make_sample_indices(central_sample_ratio)
        self._synthetic_canonical = self._make_synthetic_canonical()
        self._expected_white = np.fromiter(
            (bit == "1" for bit in self.pattern.expected_bits),
            dtype=np.bool_,
            count=self.pattern.total_bits,
        )
        self._not_expected_white = ~self._expected_white
        sample_count = self._sample_x.shape[1]

        def _percentile_indices(q: float, n: int) -> tuple[int, int, float]:
            if n <= 1:
                return 0, 0, 0.0
            idx = (q / 100.0) * (n - 1)
            k = int(math.floor(idx))
            k_next = min(n - 1, k + 1)
            return k, k_next, float(idx - k)

        self._k10, self._k10_next, self._f10 = _percentile_indices(10.0, sample_count)
        self._k50, self._k50_next, self._f50 = _percentile_indices(50.0, sample_count)
        self._k90, self._k90_next, self._f90 = _percentile_indices(90.0, sample_count)
        self._homography_key: tuple[int, ...] | None = None
        self._homography: np.ndarray | None = None
        # The commissioned corners remain immutable. This small runtime offset
        # follows camera vibration without invoking the full AprilTag decoder.
        self._alignment_offset_px = np.zeros(2, dtype=np.float32)
        self._alignment_frame_shape: tuple[int, int] | None = None
        self._frames_since_alignment_search = 0
        self._consecutive_missing_frames = 0
        self._tracking_template: np.ndarray | None = None
        self._tracking_template_origin = np.zeros(2, dtype=np.float32)
        self._tracking_template_offset = np.zeros(2, dtype=np.float32)
        self._tracking_template_observed = False
        self._adaptive_empty_reference: np.ndarray | None = None
        self._adaptive_empty_samples = 0
        self._adaptive_empty_updated_at: float | None = None
        self._adaptive_empty_initial_thumbnails: list[bytes] = []
        self._adaptive_empty_recent_thumbnails: list[bytes] = []
        self._adaptive_empty_last_persisted_at: float | None = None

    @property
    def canonical_size(self) -> int:
        """Return the square working-image width used by this matcher."""
        return self._canonical_size

    @property
    def aligned_normalized_corners(self) -> tuple[tuple[float, float], ...]:
        """Return reference corners translated to the latest tracked position."""
        if self._alignment_frame_shape is None:
            aligned = self.normalized_corners
        else:
            height, width = self._alignment_frame_shape
            normalized_offset = self._alignment_offset_px / np.asarray(
                [width, height], dtype=np.float32
            )
            aligned = self.normalized_corners + normalized_offset
        return tuple(tuple(float(value) for value in point) for point in aligned)

    def adaptive_empty_snapshot(self) -> AdaptiveEmptyReferenceSnapshot | None:
        """Return a safe immutable snapshot only after the model is trusted."""
        if (
            not self.adaptive_empty_enabled
            or self._adaptive_empty_reference is None
            or self._adaptive_empty_samples < self.adaptive_empty_min_samples
        ):
            return None
        return AdaptiveEmptyReferenceSnapshot(
            tuple(float(value) for value in self._adaptive_empty_reference),
            self._adaptive_empty_samples,
            self._adaptive_empty_updated_at,
            tuple(self._adaptive_empty_initial_thumbnails),
            tuple(self._adaptive_empty_recent_thumbnails),
        )

    def restore_adaptive_empty_snapshot(self, snapshot: AdaptiveEmptyReferenceSnapshot) -> bool:
        """Restore only a complete finite signature compatible with this tag."""
        if (
            not self.adaptive_empty_enabled
            or snapshot.samples < self.adaptive_empty_min_samples
            or len(snapshot.reference) != self.pattern.total_bits
        ):
            return False
        reference = np.asarray(snapshot.reference, dtype=np.float64)
        if not np.all(np.isfinite(reference)):
            return False
        centered = reference - float(np.mean(reference))
        norm = float(np.linalg.norm(centered))
        if norm <= 1e-6:
            return False
        self._adaptive_empty_reference = (centered / norm).astype(np.float32)
        self._adaptive_empty_samples = int(snapshot.samples)
        self._adaptive_empty_updated_at = snapshot.updated_at
        self._adaptive_empty_initial_thumbnails = list(snapshot.initial_thumbnails[:5])
        self._adaptive_empty_recent_thumbnails = list(snapshot.recent_thumbnails[-5:])
        self._adaptive_empty_last_persisted_at = snapshot.updated_at
        return True

    def match(
        self,
        frame_bgr: np.ndarray,
        *,
        grayscale: np.ndarray | None = None,
    ) -> TagVisibilityResult:
        """Compare one frame and locally compensate small camera translations."""
        started = time.perf_counter()
        full_height, full_width = (
            grayscale.shape[:2] if grayscale is not None else frame_bgr.shape[:2]
        )
        frame_shape = (full_height, full_width)
        if self._alignment_frame_shape != frame_shape:
            self._alignment_offset_px[:] = 0.0
            self._alignment_frame_shape = frame_shape
            self._frames_since_alignment_search = 0
            self._consecutive_missing_frames = 0
            self._tracking_template = None
            self._tracking_template_observed = False
        x0, y0, x1, y1 = self._roi_bounds(full_width, full_height)
        if grayscale is not None:
            if grayscale.shape[:2] == frame_shape:
                roi_gray = np.ascontiguousarray(grayscale[y0:y1, x0:x1])
            else:
                roi_gray = _grayscale(grayscale)
        else:
            roi_gray = _grayscale(frame_bgr[y0:y1, x0:x1])
        roi_bounds = (x0, y0, x1, y1)
        self._ensure_synthetic_tracking_template(frame_shape, roi_bounds)
        evaluation = self._evaluate_offset(
            roi_gray,
            frame_shape,
            roi_bounds,
            self._alignment_offset_px,
        )
        self._frames_since_alignment_search += 1
        bit_visible = _matched_bits_are_visible(
            evaluation.matched_bits,
            self.pattern.total_bits,
            self.minimum_matched_bits,
        )
        empty_similarity = self._empty_reference_similarity(evaluation.medians)
        adaptive_visible = self._adaptive_empty_visible(empty_similarity)
        currently_visible = bit_visible or (
            adaptive_visible and self.adaptive_empty_mode == "assist"
        )
        # A translation can still leave 18 valid bits while the sampling grid
        # is visibly displaced. Recheck degraded-but-visible evidence at a low
        # duty cycle so the overlay follows slow drift without taxing every
        # frame.  A trusted local reference turns complete missing evidence
        # into a frozen position: goods covering a tag must not let relocation
        # drift to a look-alike patch.  Cold-start references retain bounded
        # search so a moved, clean tag can still be commissioned automatically.
        degraded = evaluation.matched_bits < round(self.pattern.total_bits * 0.85)
        partial_evidence_floor = max(
            4,
            round(min(self.minimum_matched_bits, self.pattern.total_bits) * 0.5),
        )
        if currently_visible:
            self._consecutive_missing_frames = 0
            alignment_searched = (
                bit_visible
                and degraded
                and self._frames_since_alignment_search >= 8
            )
        else:
            self._consecutive_missing_frames += 1
            template_similarity = None
            if self._tracking_template_observed:
                template_candidate = self._template_alignment_candidate(roi_gray)
                template_similarity = (
                    template_candidate[1] if template_candidate is not None else None
                )
            trusted_relocation = bool(
                template_similarity is not None and template_similarity >= 0.75
            )
            enough_tag_evidence = evaluation.matched_bits >= partial_evidence_floor
            if self._tracking_template_observed:
                alignment_searched = enough_tag_evidence or trusted_relocation
            elif self._consecutive_missing_frames == 1:
                alignment_searched = True
            elif evaluation.contrast_quality < 0.35:
                alignment_searched = False
            elif self._consecutive_missing_frames < 20:
                alignment_searched = self._frames_since_alignment_search >= 6
            elif self._consecutive_missing_frames < 60:
                alignment_searched = self._frames_since_alignment_search >= 12
            else:
                alignment_searched = self._frames_since_alignment_search >= 60
        if alignment_searched:
            alignment_searched = True
            evaluation, offset = self._search_alignment(
                roi_gray,
                frame_shape,
                roi_bounds,
                evaluation,
            )
            self._alignment_offset_px[:] = offset
            self._frames_since_alignment_search = 0

        if evaluation.matched_bits >= round(self.pattern.total_bits * 0.95) and (
            not self._tracking_template_observed or alignment_searched
        ):
            self._remember_tracking_template(roi_gray, frame_shape, roi_bounds)

        required_matched_bits = min(self.minimum_matched_bits, self.pattern.total_bits)
        bit_visible = _matched_bits_are_visible(
            evaluation.matched_bits,
            self.pattern.total_bits,
            self.minimum_matched_bits,
        )
        empty_similarity = self._empty_reference_similarity(evaluation.medians)
        adaptive_visible = self._adaptive_empty_visible(empty_similarity)
        self._learn_empty_reference(evaluation)
        adaptive_authorized = adaptive_visible and self.adaptive_empty_mode == "assist"
        visible = bit_visible or adaptive_authorized
        visibility_source = (
            "bit_match"
            if bit_visible
            else "adaptive_empty_reference"
            if adaptive_authorized
            else "missing"
        )
        visibility_score = (
            max(evaluation.visibility_score, empty_similarity or 0.0)
            if adaptive_authorized
            else evaluation.visibility_score
        )
        latency_ms = (time.perf_counter() - started) * 1000.0
        public_readings = tuple(
            CellReading.WHITE
            if value == _WHITE
            else CellReading.BLACK
            if value == _BLACK
            else CellReading.UNKNOWN
            for value in evaluation.readings.tolist()
        )
        return TagVisibilityResult(
            expected_tag_id=self.pattern.tag_id,
            total_bits=self.pattern.total_bits,
            readable_bits=evaluation.readable_bits,
            matched_bits=evaluation.matched_bits,
            mismatched_bits=evaluation.mismatched_bits,
            unknown_bits=self.pattern.total_bits - evaluation.readable_bits,
            coverage_ratio=evaluation.coverage_ratio,
            match_ratio=evaluation.match_ratio,
            visibility_score=visibility_score,
            visible=visible,
            matcher_latency_ms=latency_ms,
            readings=public_readings,
            contrast_quality=evaluation.contrast_quality,
            sharpness_quality=evaluation.sharpness_quality,
            required_matched_bits=required_matched_bits,
            alignment_offset_x_px=float(self._alignment_offset_px[0]),
            alignment_offset_y_px=float(self._alignment_offset_px[1]),
            alignment_searched=alignment_searched,
            adaptive_reference_ready=(
                self.adaptive_empty_enabled
                and self._adaptive_empty_samples >= self.adaptive_empty_min_samples
            ),
            adaptive_reference_samples=self._adaptive_empty_samples,
            empty_reference_similarity=empty_similarity,
            visibility_source=visibility_source,
            adaptive_shadow_match=(
                self.adaptive_empty_mode == "shadow" and adaptive_visible and not bit_visible
            ),
        )

    def _evaluate_offset(
        self,
        grayscale: np.ndarray,
        full_shape: tuple[int, int],
        roi_bounds: tuple[int, int, int, int],
        offset_px: np.ndarray,
        *,
        compute_sharpness: bool = True,
    ) -> _MatchEvaluation:
        """Evaluate one translation candidate in the canonical tag space."""
        homography = self._homography_for(full_shape, roi_bounds, offset_px)
        canonical = cv2.warpPerspective(
            grayscale,
            homography,
            (self._canonical_size, self._canonical_size),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=127,
        )
        samples = canonical[self._sample_y, self._sample_x]
        samples.sort(axis=1)
        if self._f50 > 0.0:
            medians = (
                (1.0 - self._f50) * samples[:, self._k50]
                + self._f50 * samples[:, self._k50_next]
            )
        else:
            medians = samples[:, self._k50].astype(np.float64)

        if self._f10 > 0.0:
            low = (
                (1.0 - self._f10) * samples[:, self._k10]
                + self._f10 * samples[:, self._k10_next]
            )
        else:
            low = samples[:, self._k10].astype(np.float64)

        if self._f90 > 0.0:
            high = (
                (1.0 - self._f90) * samples[:, self._k90]
                + self._f90 * samples[:, self._k90_next]
            )
        else:
            high = samples[:, self._k90].astype(np.float64)

        readings, contrast = self._classify(medians, low, high)
        readable = readings != _UNKNOWN
        observed_white = readings == _WHITE
        matched = readable & (observed_white == self._expected_white)
        readable_count = int(np.count_nonzero(readable))
        matched_count = int(np.count_nonzero(matched))
        total = self.pattern.total_bits
        coverage = readable_count / total if total else 0.0
        match_ratio = matched_count / readable_count if readable_count else 0.0
        contrast_quality = float(np.clip(contrast / 100.0, 0.0, 1.0))
        if compute_sharpness:
            laplacian_variance = float(cv2.Laplacian(canonical, cv2.CV_32F).var())
            normalized_sharpness = laplacian_variance / max(contrast**2, 1.0)
            sharpness_quality = 0.75 + 0.25 * float(
                np.clip(normalized_sharpness / 0.04, 0.0, 1.0)
            )
        else:
            sharpness_quality = 1.0
        # Coverage prevents a tiny number of coincidentally correct cells from
        # yielding a high score. Cubic agreement is deliberate: two valid
        # family codewords can naturally share most cells, so a linear match
        # ratio would mistake another ID for a heavily damaged expected tag.
        # Unknown cells remain a linear coverage penalty, while confidently
        # wrong cells receive the stronger, tunable agreement penalty.
        visibility = (
            coverage
            * match_ratio**self.match_exponent
            * contrast_quality
            * sharpness_quality
        )
        return _MatchEvaluation(
            canonical=canonical,
            readings=readings,
            medians=medians,
            readable_bits=readable_count,
            matched_bits=matched_count,
            mismatched_bits=readable_count - matched_count,
            coverage_ratio=coverage,
            match_ratio=match_ratio,
            visibility_score=visibility,
            contrast_quality=contrast_quality,
            sharpness_quality=sharpness_quality,
        )

    def _empty_reference_similarity(self, medians: np.ndarray) -> float | None:
        """Compare current cells with the trusted empty appearance invariant to light."""
        if not self.adaptive_empty_enabled or self._adaptive_empty_reference is None:
            return None
        signature = _normalized_signature(medians)
        if signature is None:
            return None
        return float(
            np.clip(np.dot(signature, self._adaptive_empty_reference), -1.0, 1.0)
        )

    def _adaptive_empty_visible(self, similarity: float | None) -> bool:
        return bool(
            self.adaptive_empty_enabled
            and self._adaptive_empty_samples >= self.adaptive_empty_min_samples
            and similarity is not None
            and similarity >= self.adaptive_empty_similarity_threshold
        )

    def _learn_empty_reference(self, evaluation: _MatchEvaluation) -> None:
        """Learn only from strong bit proof, never from inferred empty appearance."""
        if not self.adaptive_empty_enabled:
            return
        required = max(
            min(self.minimum_matched_bits, self.pattern.total_bits),
            round(self.pattern.total_bits * 0.85),
        )
        if evaluation.matched_bits < required:
            return
        signature = _normalized_signature(evaluation.medians)
        if signature is None:
            return
        was_ready = self.adaptive_empty_snapshot() is not None
        now = time.time()
        initial_thumbnail_added = False
        recent_thumbnail_added = False
        if len(self._adaptive_empty_initial_thumbnails) < 5:
            thumbnail = self._encode_adaptive_thumbnail(evaluation.canonical)
            if thumbnail is not None:
                self._adaptive_empty_initial_thumbnails.append(thumbnail)
                initial_thumbnail_added = True
        elif (
            self._adaptive_empty_last_persisted_at is None
            or now - self._adaptive_empty_last_persisted_at >= 300.0
        ):
            thumbnail = self._encode_adaptive_thumbnail(evaluation.canonical)
            if thumbnail is not None:
                self._adaptive_empty_recent_thumbnails.append(thumbnail)
                del self._adaptive_empty_recent_thumbnails[:-5]
                recent_thumbnail_added = True
        if self._adaptive_empty_reference is None:
            self._adaptive_empty_reference = signature
        else:
            alpha = 1.0 / min(self._adaptive_empty_samples + 1, 20)
            updated = (1.0 - alpha) * self._adaptive_empty_reference + alpha * signature
            normalized = _normalized_signature(updated)
            if normalized is not None:
                self._adaptive_empty_reference = normalized
        self._adaptive_empty_samples += 1
        self._adaptive_empty_updated_at = now
        snapshot = self.adaptive_empty_snapshot()
        should_persist = (
            snapshot is not None
            and (not was_ready or initial_thumbnail_added or recent_thumbnail_added)
        )
        if should_persist:
            self._adaptive_empty_last_persisted_at = now
            if self._adaptive_empty_ready_callback:
                self._adaptive_empty_ready_callback(snapshot)

    @staticmethod
    def _encode_adaptive_thumbnail(canonical: np.ndarray) -> bytes | None:
        """Encode one small canonical ROI only at a controlled persistence point."""
        encoded, thumbnail = cv2.imencode(
            ".jpg", canonical, [cv2.IMWRITE_JPEG_QUALITY, 85]
        )
        return bytes(thumbnail) if encoded else None

    def _search_alignment(
        self,
        grayscale: np.ndarray,
        full_shape: tuple[int, int],
        roi_bounds: tuple[int, int, int, int],
        initial: _MatchEvaluation,
    ) -> tuple[_MatchEvaluation, np.ndarray]:
        """Search nearby translations only after the tracked position is lost."""
        height, width = full_shape
        corners_px = self.normalized_corners * np.asarray(
            [width, height], dtype=np.float32
        )
        edge_lengths = np.linalg.norm(np.roll(corners_px, -1, axis=0) - corners_px, axis=1)
        edge = max(4.0, float(np.mean(edge_lengths)))
        step = max(2.0, round(edge * 0.075))
        max_shift = max(step, round(edge * 0.20))
        origin = self._alignment_offset_px.copy()
        best = initial
        best_offset = origin

        # Two inexpensive 3x3 passes cover roughly 15% of the tag edge while
        # keeping normal aligned frames at exactly one perspective warp.
        for _pass in range(2):
            center = best_offset.copy()
            for dy in (-step, 0.0, step):
                for dx in (-step, 0.0, step):
                    candidate_offset = center + np.asarray([dx, dy], dtype=np.float32)
                    candidate_offset = np.clip(candidate_offset, -max_shift, max_shift)
                    if np.array_equal(candidate_offset, best_offset) or np.array_equal(
                        candidate_offset, origin
                    ):
                        continue
                    candidate = self._evaluate_offset(
                        grayscale,
                        full_shape,
                        roi_bounds,
                        candidate_offset,
                        compute_sharpness=False,
                    )
                    if _alignment_rank(candidate, candidate_offset, origin) > _alignment_rank(
                        best, best_offset, origin
                    ):
                        best = candidate
                        best_offset = candidate_offset
            if best.matched_bits >= round(self.pattern.total_bits * 0.85):
                break

        # If somebody physically moves the printed marker farther away, use a
        # compact image template remembered from the last clean observation to
        # jump directly to its new position anywhere inside the unchanged ROI.
        # OpenCV performs this correlation in native code, so it is much less
        # expensive than evaluating a dense Python grid of perspective warps.
        template_candidate = self._template_alignment_candidate(grayscale)
        if (
            best.matched_bits < round(self.pattern.total_bits * 0.85)
            and template_candidate is not None
        ):
            candidate_offset, correlation = template_candidate
            minimum_correlation = 0.75 if self._tracking_template_observed else 0.35
            if correlation >= minimum_correlation:
                candidate = self._evaluate_offset(
                    grayscale,
                    full_shape,
                    roi_bounds,
                    candidate_offset,
                    compute_sharpness=False,
                )
                if _alignment_rank(candidate, candidate_offset, origin) > _alignment_rank(
                    best, best_offset, origin
                ):
                    best = candidate
                    best_offset = candidate_offset
                # Refine the integer template location by one sampling step.
                center = best_offset.copy()
                for dy in (-step, 0.0, step):
                    for dx in (-step, 0.0, step):
                        candidate_offset = center + np.asarray(
                            [dx, dy], dtype=np.float32
                        )
                        if np.array_equal(candidate_offset, best_offset):
                            continue
                        candidate = self._evaluate_offset(
                            grayscale,
                            full_shape,
                            roi_bounds,
                            candidate_offset,
                            compute_sharpness=False,
                        )
                        if _alignment_rank(
                            candidate, candidate_offset, origin
                        ) > _alignment_rank(best, best_offset, origin):
                            best = candidate
                            best_offset = candidate_offset

        if not np.array_equal(best_offset, origin):
            best = self._evaluate_offset(
                grayscale,
                full_shape,
                roi_bounds,
                best_offset,
                compute_sharpness=True,
            )

        # Noise or heavy occlusion must not make the tracker wander. Require a
        # material improvement before moving away from the last stable offset.
        improved = (
            best.matched_bits >= initial.matched_bits + 2
            and best.visibility_score >= initial.visibility_score + 0.03
        )
        if not improved:
            return initial, origin
        return best, best_offset

    def _remember_tracking_template(
        self,
        grayscale: np.ndarray,
        full_shape: tuple[int, int],
        roi_bounds: tuple[int, int, int, int],
    ) -> None:
        """Remember the clean tag pixels used for fast ROI-wide relocation."""
        height, width = full_shape
        x0, y0, _x1, _y1 = roi_bounds
        corners = (
            self.normalized_corners * np.asarray([width, height], dtype=np.float32)
            + self._alignment_offset_px
            - np.asarray([x0, y0], dtype=np.float32)
        )
        center = np.mean(corners, axis=0)
        expansion = self.pattern.total_width / self.pattern.width_at_border
        outer_corners = center + (corners - center) * expansion
        left = max(0, int(np.floor(np.min(outer_corners[:, 0]))))
        top = max(0, int(np.floor(np.min(outer_corners[:, 1]))))
        right = min(grayscale.shape[1], int(np.ceil(np.max(outer_corners[:, 0]))))
        bottom = min(grayscale.shape[0], int(np.ceil(np.max(outer_corners[:, 1]))))
        if right - left < 8 or bottom - top < 8:
            return
        self._tracking_template = np.ascontiguousarray(
            grayscale[top:bottom, left:right].copy()
        )
        self._tracking_template_origin[:] = (left, top)
        self._tracking_template_offset[:] = self._alignment_offset_px
        self._tracking_template_observed = True

    def _ensure_synthetic_tracking_template(
        self,
        full_shape: tuple[int, int],
        roi_bounds: tuple[int, int, int, int],
    ) -> None:
        """Build a codeword template so ROI-wide search works after restart."""
        if self._tracking_template is not None:
            return
        height, width = full_shape
        x0, y0, x1, y1 = roi_bounds
        roi_width = x1 - x0
        roi_height = y1 - y0
        corners = (
            self.normalized_corners * np.asarray([width, height], dtype=np.float32)
            - np.asarray([x0, y0], dtype=np.float32)
        )
        center = np.mean(corners, axis=0)
        expansion = self.pattern.total_width / self.pattern.width_at_border
        outer_corners = center + (corners - center) * expansion
        left = max(0, int(np.floor(np.min(outer_corners[:, 0]))))
        top = max(0, int(np.floor(np.min(outer_corners[:, 1]))))
        right = min(roi_width, int(np.ceil(np.max(outer_corners[:, 0]))))
        bottom = min(roi_height, int(np.ceil(np.max(outer_corners[:, 1]))))
        if right - left < 8 or bottom - top < 8:
            return
        template_corners = corners - np.asarray([left, top], dtype=np.float32)
        canonical_to_template = cv2.getPerspectiveTransform(
            self._destination_corners,
            template_corners,
        )
        self._tracking_template = cv2.warpPerspective(
            self._synthetic_canonical,
            canonical_to_template,
            (right - left, bottom - top),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=127,
        )
        self._tracking_template_origin[:] = (left, top)
        self._tracking_template_offset[:] = 0.0
        self._tracking_template_observed = False

    def _template_alignment_candidate(
        self,
        grayscale: np.ndarray,
    ) -> tuple[np.ndarray, float] | None:
        """Locate the last clean tag template anywhere inside the fixed ROI."""
        template = self._tracking_template
        if template is None or (
            grayscale.shape[0] < template.shape[0]
            or grayscale.shape[1] < template.shape[1]
        ):
            return None
        response = cv2.matchTemplate(grayscale, template, cv2.TM_CCOEFF_NORMED)
        _minimum, maximum, _minimum_location, maximum_location = cv2.minMaxLoc(response)
        relocated_origin = np.asarray(maximum_location, dtype=np.float32)
        offset = (
            self._tracking_template_offset
            + relocated_origin
            - self._tracking_template_origin
        )
        return offset, float(maximum)

    def _make_destination_corners(self) -> np.ndarray:
        offset = -self.pattern.minimum_coordinate * self.pixels_per_cell
        border = self.pattern.width_at_border * self.pixels_per_cell
        # AprilTag detection corners are bottom-left, bottom-right,
        # top-right, top-left. They bound width_at_border, not necessarily the
        # complete total_width layout used by flexible tag families.
        return np.asarray(
            [
                [offset, offset + border],
                [offset + border, offset + border],
                [offset + border, offset],
                [offset, offset],
            ],
            dtype=np.float32,
        )

    def _make_sample_indices(self, ratio: float) -> tuple[np.ndarray, np.ndarray]:
        side = max(2, round(self.pixels_per_cell * ratio))
        inset = (self.pixels_per_cell - side) // 2
        offsets_y, offsets_x = np.mgrid[0:side, 0:side]
        minimum = self.pattern.minimum_coordinate
        xs: list[np.ndarray] = []
        ys: list[np.ndarray] = []
        for bit_x, bit_y in self.pattern.bit_coordinates:
            cell_x = (bit_x - minimum) * self.pixels_per_cell + inset
            cell_y = (bit_y - minimum) * self.pixels_per_cell + inset
            xs.append((cell_x + offsets_x).reshape(-1))
            ys.append((cell_y + offsets_y).reshape(-1))
        return np.asarray(ys, dtype=np.intp), np.asarray(xs, dtype=np.intp)

    def _make_synthetic_canonical(self) -> np.ndarray:
        """Render saved codeword cells for relocation after a cold start."""
        image = np.full(
            (self._canonical_size, self._canonical_size), 127, dtype=np.uint8
        )
        minimum = self.pattern.minimum_coordinate
        for bit, (bit_x, bit_y) in zip(
            self.pattern.expected_bits, self.pattern.bit_coordinates
        ):
            left = (bit_x - minimum) * self.pixels_per_cell
            top = (bit_y - minimum) * self.pixels_per_cell
            image[
                top : top + self.pixels_per_cell,
                left : left + self.pixels_per_cell,
            ] = 255 if bit == "1" else 0
        return image

    def _roi_bounds(self, width: int, height: int) -> tuple[int, int, int, int]:
        roi_x, roi_y, roi_width, roi_height = self.normalized_roi
        x0 = min(width - 1, max(0, round(roi_x * width)))
        y0 = min(height - 1, max(0, round(roi_y * height)))
        x1 = min(width, max(x0 + 1, round((roi_x + roi_width) * width)))
        y1 = min(height, max(y0 + 1, round((roi_y + roi_height) * height)))
        return x0, y0, x1, y1

    def _homography_for(
        self,
        full_shape: tuple[int, int],
        roi_bounds: tuple[int, int, int, int],
        offset_px: np.ndarray,
    ) -> np.ndarray:
        height, width = full_shape
        x0, y0, x1, y1 = roi_bounds
        offset_x = float(offset_px[0])
        offset_y = float(offset_px[1])
        key = (height, width, x0, y0, x1, y1, offset_x, offset_y)
        if self._homography is None or self._homography_key != key:
            source = (
                self.normalized_corners * np.asarray([width, height], dtype=np.float32)
                + np.asarray([offset_x, offset_y], dtype=np.float32)
                - np.asarray([x0, y0], dtype=np.float32)
            )
            self._homography = cv2.getPerspectiveTransform(source, self._destination_corners)
            self._homography_key = key
        return self._homography

    def _classify(
        self,
        medians: np.ndarray,
        low: np.ndarray,
        high: np.ndarray,
        expected_white: np.ndarray | None = None,
    ) -> tuple[np.ndarray, float]:
        expected = self._expected_white if expected_white is None else expected_white
        not_expected = self._not_expected_white if expected_white is None else ~expected
        result = np.full(medians.shape, _UNKNOWN, dtype=np.int8)
        black_values = medians[not_expected]
        white_values = medians[expected]
        if not black_values.size or not white_values.size:
            return result, 0.0
        black_level = float(np.median(black_values))
        white_level = float(np.median(white_values))
        contrast = white_level - black_level
        if contrast < self.minimum_contrast:
            return result, max(0.0, contrast)
        threshold = (black_level + white_level) / 2.0
        ambiguity = max(3.0, contrast * self.ambiguous_fraction)
        confident = np.abs(medians - threshold) >= ambiguity
        # A cell straddling an occlusion/glare boundary has a broad central
        # patch distribution and is evidence we cannot safely classify.
        coherent = (high - low) <= max(24.0, contrast * 0.65)
        # Saturated white over an expected black cell is characteristic of
        # glare. It is unknown, not a confidently mismatching white bit.
        glare_over_black = not_expected & (medians >= 250.0)
        readable = confident & coherent & ~glare_over_black
        result[readable & (medians < threshold)] = _BLACK
        result[readable & (medians >= threshold)] = _WHITE
        return result, contrast


_BLACK = np.int8(0)
_WHITE = np.int8(1)
_UNKNOWN = np.int8(2)


@dataclasses.dataclass(frozen=True)
class _MatchEvaluation:
    """Internal metrics for one candidate camera-shake translation."""

    canonical: np.ndarray
    readings: np.ndarray
    medians: np.ndarray
    readable_bits: int
    matched_bits: int
    mismatched_bits: int
    coverage_ratio: float
    match_ratio: float
    visibility_score: float
    contrast_quality: float
    sharpness_quality: float


def _alignment_rank(
    evaluation: _MatchEvaluation,
    offset_px: np.ndarray,
    previous_offset_px: np.ndarray,
) -> tuple[float, ...]:
    """Prefer correct evidence, then the smallest movement from tracked state."""
    movement = float(np.linalg.norm(offset_px - previous_offset_px))
    return (
        float(evaluation.matched_bits),
        -float(evaluation.mismatched_bits),
        evaluation.visibility_score,
        float(evaluation.readable_bits),
        -movement,
    )


def _matched_bits_are_visible(
    matched_bits: int,
    total_bits: int,
    minimum_matched_bits: int = 18,
) -> bool:
    """Apply the configured absolute matched-bit presence rule."""
    required = min(minimum_matched_bits, total_bits)
    return total_bits > 0 and matched_bits >= required


def _normalized_signature(values: np.ndarray) -> np.ndarray | None:
    """Remove global brightness/contrast while retaining the learned cell pattern."""
    signature = np.asarray(values, dtype=np.float32)
    centered = signature - float(np.mean(signature))
    norm = float(np.linalg.norm(centered))
    if norm < 1.0:
        return None
    return centered / norm


def _grayscale(image: np.ndarray) -> np.ndarray:
    """Return a contiguous uint8 grayscale view accepted by OpenCV."""
    if image.ndim == 2:
        grayscale = image
    elif image.ndim == 3 and image.shape[2] == 1:
        grayscale = image[:, :, 0]
    elif image.ndim == 3 and image.shape[2] == 3:
        grayscale = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        raise ValueError("image must be grayscale or BGR")
    if grayscale.dtype != np.uint8:
        grayscale = np.clip(grayscale, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(grayscale)

