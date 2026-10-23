"""detection/apriltag_detector.py — Phát hiện AprilTag trong ảnh.

File này là cầu nối giữa ứng dụng và thư viện pupil-apriltags (bản Python
của thư viện AprilTag 3 gốc C). Nó chịu trách nhiệm:
1. Chuyển ảnh màu BGR → ảnh xám (grayscale) — AprilTag chỉ xử lý ảnh xám
2. Gọi detector của pupil_apriltags
3. Lọc kết quả dựa trên decision_margin (chất lượng detection)
4. Đóng gói kết quả thành TagDetection (model chuẩn)

Ý nghĩa từng thư viện:
- cv2: Chuyển BGR → grayscale (cv2.cvtColor)
- numpy: Chuyển đổi kiểu dữ liệu (astype)
- pupil_apriltags.Detector: Lõi C của AprilTag, được gọi từ Python

Về AprilTag detection:
- Đầu vào: ảnh xám (grayscale) 8-bit
- Đầu ra: danh sách các tag tìm thấy, mỗi tag có:
  - tag_id: số ID (0-2114 cho tagStandard41h12)
  - corners: 4 góc (pixel)
  - center: tâm tag
  - decision_margin: điểm tin cậy
  - hamming: số lỗi bit

Quá trình detection của thư viện gốc:
1. Tìm các "quad" (tứ giác) trong ảnh bằng cách dò biên
2. Với mỗi quad, giải mã xem có phải AprilTag không
3. Kiểm tra và sửa lỗi bằng Reed-Solomon
4. Trả về kết quả
"""

from __future__ import annotations

import ctypes
import logging  # Ghi log
import os
import sys
import threading
from pathlib import Path

import cv2  # Chuyển ảnh màu sang xám
import numpy as np  # Xử lý mảng
import pupil_apriltags
from pupil_apriltags import Detector  # Thư viện AprilTag chính

from tunglam_apriltag.models import FramePacket, TagDetection  # Data contracts

LOGGER = logging.getLogger(__name__)

try:
    from tunglam_apriltag.detection import _native_detector
except ImportError:
    _native_detector = None


class AprilTagDetector:
    """AprilTagDetector — Phát hiện AprilTag trong frame.

    Wrap thư viện pupil_apriltags và thêm:
    - Tự động chuyển BGR → grayscale
    - Lọc detection yếu (decision_margin < ngưỡng)
    - Đóng gói vào TagDetection

    Parameters
    ----------
    family: str
        Họ AprilTag. Mặc định 'tagStandard41h12' — có 2.115 ID hợp lệ.
        Các họ khác: tag16h5, tag25h9, tag36h10, tagCircle21h7, ...
    threads: int
        Số luồng xử lý song song. Mặc định 4. Càng nhiều luồng càng nhanh
        nhưng tốn CPU.
    quad_decimate: float
        Giảm độ phân giải ảnh trước khi detect. 1.0 = giữ nguyên, 2.0 = 1/2.
        Càng cao: phát hiện càng nhanh nhưng tag nhỏ/xa dễ bị bỏ lỡ.
    refine_edges: bool
        Tinh chỉnh vị trí cạnh tag bằng sub-pixel. True = chính xác hơn,
        False = nhanh hơn.
    minimum_decision_margin: float
        Ngưỡng chất lượng tối thiểu. Detection nào có margin < ngưỡng
        sẽ bị bỏ qua. Mặc định 35.0 (theo khuyến cáo của AprilTag).
        Giảm xuống nếu muốn bắt được nhiều tag hơn (nhưng dễ sai).
    """

    def __init__(
        self,
        family: str = "tagStandard41h12",
        threads: int = 4,
        quad_decimate: float = 1.0,
        refine_edges: bool = True,
        minimum_decision_margin: float = 35.0,
    ) -> None:
        """Initialize the native C++ detector when available, else ctypes fallback."""
        # Lưu tham số
        self._family = family
        self._minimum_decision_margin = minimum_decision_margin
        self._lifecycle_lock = threading.Lock()
        self._closed = False

        self._native = None
        self._native_bridge = None
        self._native_dependencies: tuple[object, ...] = ()
        native_enabled = os.environ.get("APRILTAG_NATIVE_DETECTOR", "1").strip().lower()
        if _native_detector is not None and native_enabled not in {"0", "false", "no", "off"}:
            try:
                library_path, dependencies = _native_apriltag_runtime()
                self._native_dependencies = dependencies
                self._native = _native_detector.create_detector(
                    str(library_path),
                    family,
                    threads=threads,
                    quad_decimate=quad_decimate,
                    refine_edges=int(refine_edges),
                )
                self._native_bridge = _native_detector
            except (OSError, RuntimeError, ValueError):
                self._native_dependencies = ()
                LOGGER.exception(
                    "Native detector initialization failed; using pupil-apriltags fallback"
                )

        self._detector = None
        if self._native is None:
            # Tạo đối tượng detector từ thư viện pupil-apriltags
            self._detector = Detector(
                families=family,        # Họ tag, vd: "tag36h11"
                nthreads=threads,       # Số luồng xử lý
                quad_decimate=quad_decimate,  # Giảm độ phân giải
                refine_edges=refine_edges,    # Tinh chỉnh cạnh
            )
        self._backend = "cpp" if self._native is not None else "python-ctypes"

    def detect(self, frame: FramePacket) -> list[TagDetection]:
        """detect() — Phát hiện AprilTag trong một frame.

        Parameters
        ----------
        frame: FramePacket
            Gói tin chứa ảnh BGR và timestamp.

        Returns
        -------
        list[TagDetection]
            Danh sách các tag tìm thấy (đã lọc). Empty list nếu không có tag nào.
        """
        with self._lifecycle_lock:
            if self._closed:
                raise RuntimeError("AprilTag detector is closed")
            return self._detect_open(frame)

    def _detect_open(self, frame: FramePacket) -> list[TagDetection]:
        """Run one detection while the lifecycle lock guarantees a live backend."""
        if self._native is not None:
            grayscale = _to_grayscale(frame.frame_bgr)
            raw = self._native_bridge.detect(self._native, grayscale)
            return self._native_results(raw, frame.captured_at_s)

        # Fallback dùng khi extension C++ chưa được build hoặc bị tắt.
        grayscale = _to_grayscale(frame.frame_bgr)
        raw = self._detector.detect(grayscale)

        # Bước 3: Lọc và đóng gói kết quả
        results: list[TagDetection] = []
        for det in raw:
            # Lọc bỏ detection có chất lượng thấp (margin < ngưỡng)
            if det.decision_margin < self._minimum_decision_margin:
                LOGGER.debug(
                    "Skipping id=%d decision_margin=%.2f < %.2f",
                    det.tag_id,
                    det.decision_margin,
                    self._minimum_decision_margin,
                )
                continue  # Bỏ qua, không thêm vào kết quả

            # Chuyển đổi toạ độ sang float64 (numpy mặc định)
            # corners: shape (4, 2) — 4 góc tag, mỗi góc (x, y) pixel
            corners = det.corners.astype(np.float64)
            # center: shape (2,) — tâm tag (x, y) pixel
            center = det.center.astype(np.float64)

            # Đóng gói vào TagDetection — data contract chuẩn
            results.append(
                TagDetection(
                    family=self._family,                # Họ tag
                    tag_id=det.tag_id,                  # ID của tag
                    corners_px=corners,                 # 4 góc
                    center_px=center,                   # Tâm tag
                    hamming=det.hamming,                # Số lỗi bit
                    decision_margin=det.decision_margin,  # Điểm chất lượng
                    captured_at_s=frame.captured_at_s,  # Timestamp từ frame gốc
                )
            )

        return results

    def close(self) -> None:
        """Release detector resources exactly once while their dependencies are loaded."""
        with self._lifecycle_lock:
            if self._closed:
                return
            self._closed = True
            native = self._native
            native_bridge = self._native_bridge
            fallback = self._detector
            self._native = None
            self._native_bridge = None
            self._detector = None
            try:
                if native is not None and native_bridge is not None:
                    native_bridge.close_detector(native)
                elif fallback is not None:
                    _close_pupil_detector(fallback)
            finally:
                # Keep dependent DLLs loaded until native teardown has completed.
                self._native_dependencies = ()

    def __enter__(self) -> AprilTagDetector:
        """Return this live detector for deterministic context-managed cleanup."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close detector resources when leaving a context manager."""
        self.close()

    def __del__(self) -> None:
        """Best-effort fallback for callers that did not close the detector."""
        try:
            self.close()
        except Exception:
            # Interpreter shutdown must never surface destructor exceptions.
            pass

    def _native_results(
        self, raw: list[tuple[float, ...]], captured_at_s: float
    ) -> list[TagDetection]:
        """Validate and convert compact native tuples to the public model."""
        results: list[TagDetection] = []
        for det in raw:
            tag_id = int(det[0])
            decision_margin = float(det[2])
            if decision_margin < self._minimum_decision_margin:
                LOGGER.debug(
                    "Skipping id=%d decision_margin=%.2f < %.2f",
                    tag_id,
                    decision_margin,
                    self._minimum_decision_margin,
                )
                continue
            results.append(
                TagDetection(
                    family=self._family,
                    tag_id=tag_id,
                    hamming=int(det[1]),
                    decision_margin=decision_margin,
                    center_px=np.asarray(det[3:5], dtype=np.float64),
                    corners_px=np.asarray(det[5:13], dtype=np.float64).reshape(4, 2),
                    captured_at_s=captured_at_s,
                )
            )
        return results

    @property
    def family(self) -> str:
        """Họ AprilTag đang dùng."""
        return self._family

    @property
    def backend(self) -> str:
        """Detector backend selected for this instance."""
        return self._backend


def _native_apriltag_runtime() -> tuple[Path, tuple[object, ...]]:
    """Locate pupil-apriltags' shared library and preload platform dependencies."""
    package_dir = Path(pupil_apriltags.__file__).resolve().parent
    if sys.platform == "win32":
        library_path = package_dir / "lib" / "apriltag.dll"
        dependency_dir = package_dir.parent / "pupil_apriltags.libs"
        dependencies = tuple(
            ctypes.WinDLL(str(dependency_dir / name))
            for name in ("msvcr100.dll", "pthreadVC2.dll")
        )
        return library_path, dependencies
    if sys.platform.startswith("linux"):
        candidates = (
            package_dir / "lib64" / "libapriltag.so",
            package_dir / "lib" / "libapriltag.so",
        )
        for library_path in candidates:
            if library_path.is_file():
                return library_path, ()
        raise OSError(f"pupil-apriltags shared library was not found below {package_dir}")
    raise OSError(f"native detector is not supported on platform {sys.platform!r}")


def _close_pupil_detector(detector: object) -> None:
    """Close pupil-apriltags in detector-before-family order.

    pupil-apriltags 1.0.x destroys families first in ``Detector.__del__``.
    AprilTag detector teardown still references those families, so perform the
    safe order here and scrub the attributes to make the third-party destructor
    a no-op later.
    """
    library = getattr(detector, "libc", None)
    if library is None:
        return
    detector_pointer = getattr(detector, "tag_detector_ptr", None)
    families = dict(getattr(detector, "tag_families", {}) or {})
    if detector_pointer is not None:
        destroy_detector = getattr(library, "apriltag_detector_destroy")
        destroy_detector.restype = None
        destroy_detector(detector_pointer)
        setattr(detector, "tag_detector_ptr", None)
    try:
        for family_name, family_pointer in families.items():
            destroy_family = getattr(library, f"{family_name}_destroy", None)
            if destroy_family is None:
                continue
            destroy_family.restype = None
            destroy_family(family_pointer)
    finally:
        tag_families = getattr(detector, "tag_families", None)
        if hasattr(tag_families, "clear"):
            tag_families.clear()


def _to_grayscale(frame_bgr: np.ndarray) -> np.ndarray:
    """_to_grayscale — Chuyển ảnh BGR (3 kênh) sang grayscale (1 kênh).

    AprilTag detector yêu cầu ảnh đầu vào là grayscale 8-bit.
    Hàm này xử lý cả 3 trường hợp:
    - Ảnh 3 kênh BGR (thông thường) → dùng OpenCV để chuyển
    - Ảnh 2D đã là grayscale → giữ nguyên
    - Ảnh 3D nhưng chỉ 1 kênh → squeeze bỏ kênh thừa

    Parameters
    ----------
    frame_bgr: np.ndarray
        Ảnh đầu vào, có thể là BGR (H, W, 3) hoặc grayscale (H, W)

    Returns
    -------
    np.ndarray
        Ảnh grayscale, shape (H, W), dtype uint8
    """
    if frame_bgr.ndim == 2:
        # Đã là grayscale (H, W) — không cần chuyển
        return frame_bgr
    if frame_bgr.shape[2] == 1:
        # Ảnh (H, W, 1) — bỏ kênh thừa
        return frame_bgr[:, :, 0]
    # Ảnh BGR (H, W, 3) — dùng OpenCV chuyển sang grayscale
    return cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)

