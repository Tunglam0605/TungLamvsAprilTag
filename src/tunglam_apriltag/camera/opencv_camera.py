"""camera/opencv_camera.py — Camera adapter dùng OpenCV VideoCapture.

CameraSource cụ thể dùng thư viện OpenCV để đọc webcam.
Đây là implementation phổ biến nhất — hoạt động với mọi webcam USB,
camera laptop, camera phone qua DroidCam, ...

Ý nghĩa từng thư viện:
- cv2 (OpenCV): Thư viện thị giác máy tính số 1 Python.
  cv2.VideoCapture: đọc video từ camera hoặc file.
- time: time.monotonic() — đồng hồ không bị chỉnh, dùng để timestamp.

Cách hoạt động:
1. open():
   - Tạo cv2.VideoCapture(index) — mở camera
   - Set độ phân giải (width, height) và FPS
   - Kiểm tra camera có mở được không
2. read():
   - cap.read() trả về (ret, frame) — ret=True nếu thành công
   - Ghi lại timestamp ngay sau khi đọc (time.monotonic())
   - Tăng sequence number
3. release():
   - cap.release() — giải phóng camera
   - Nếu quên, camera có thể bị lock ở lần chạy sau
"""

from __future__ import annotations

import logging  # Ghi log
import os
import shutil
import subprocess
import time  # Đo thời gian monotonic
from collections.abc import Iterator

import cv2  # OpenCV
import numpy as np  # Mảng số

from tunglam_apriltag.camera.base import CameraSource  # Interface cha

# Logger riêng
LOGGER = logging.getLogger(__name__)


class OpencvCamera(CameraSource):
    """OpencvCamera — Camera thật qua OpenCV VideoCapture.

    Kế thừa CameraSource, implement đầy đủ 3 phương thức: open(), read(), release().

    Parameters
    ----------
    index: int
        Số camera (0 = camera mặc định, 1 = camera thứ hai, ...)
    width: int
        Chiều rộng ảnh mong muốn (pixel). Camera có thể không hỗ trợ chính xác.
    height: int
        Chiều cao ảnh mong muốn (pixel).
    fps: int
        Số khung hình/giây mong muốn.
    """

    def __init__(
        self,
        index: int = 0,
        source: str | int | None = None,
        width: int = 640,
        height: int = 480,
        fps: int = 30,
        max_read_failures: int = 5,
        read_retry_delay_s: float = 0.02,
        reconnect_delay_s: float = 2.0,
    ) -> None:
        # Lưu tham số
        self._index = index
        self._source = index if source is None or source == "" else source
        self._width = width
        self._height = height
        self._fps = fps
        self._max_read_failures = max(1, max_read_failures)
        self._read_retry_delay_s = max(0.0, read_retry_delay_s)
        self._reconnect_delay_s = max(0.0, reconnect_delay_s)

        # Trạng thái internal
        self._cap: cv2.VideoCapture | None = None  # None = chưa mở
        self._ffmpeg_process: subprocess.Popen[bytes] | None = None
        self._ffmpeg_frame_size = self._width * self._height * 3
        self._sequence: int = 0                     # Số thứ tự frame
        self._actual_width: int | None = None       # Resolution thực tế sau khi open()
        self._actual_height: int | None = None
        self._actual_fps: float | None = None

    # ------------------------------------------------------------------
    # CameraSource interface — bắt buộc implement
    # ------------------------------------------------------------------

    def open(self) -> None:
        """Mở camera. Tự động gọi bởi context manager (__enter__)."""
        # Nếu camera đã mở, đóng lại trước khi mở mới
        if self._cap is not None or self._ffmpeg_process is not None:
            LOGGER.warning("Camera %s already open, closing first", self._source)
            self.release()

        LOGGER.info(
            "Opening camera %s (%dx%d @ %d FPS)",
            self._source,
            self._width,
            self._height,
            self._fps,
        )

        if self._can_use_ffmpeg_rtsp():
            self._open_ffmpeg_rtsp()
            return

        # Tạo đối tượng VideoCapture — thực chất là mở kết nối đến camera
        if isinstance(self._source, str) and self._source.lower().startswith("rtsp://"):
            os.environ.setdefault(
                "OPENCV_FFMPEG_CAPTURE_OPTIONS",
                "rtsp_transport;tcp|stimeout;10000000|max_delay;500000",
            )
            cap = cv2.VideoCapture(self._source, cv2.CAP_FFMPEG)
        else:
            cap = cv2.VideoCapture(self._source)

        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except cv2.error:
            LOGGER.debug("CAP_PROP_BUFFERSIZE is not supported by this backend")

        # Kiểm tra xem camera có mở được không
        if not cap.isOpened():
            cap.release()
            raise RuntimeError(f"Failed to open camera source {self._source!r}")

        # Set độ phân giải và FPS (camera có thể không hỗ trợ chính xác)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._height)
        cap.set(cv2.CAP_PROP_FPS, self._fps)

        # Đọc lại giá trị thực tế (camera có thể chọn resolution khác)
        actual_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        actual_fps = cap.get(cv2.CAP_PROP_FPS)

        LOGGER.debug("Camera opened: %dx%d @ %.1f FPS", actual_width, actual_height, actual_fps)

        # Lưu lại
        self._cap = cap
        self._sequence = 0
        self._actual_width = actual_width
        self._actual_height = actual_height
        self._actual_fps = actual_fps

    def _can_use_ffmpeg_rtsp(self) -> bool:
        """Use the system FFmpeg for RTSP when it is available."""
        return (
            isinstance(self._source, str)
            and self._source.lower().startswith("rtsp://")
            and shutil.which("ffmpeg") is not None
        )

    def _open_ffmpeg_rtsp(self) -> None:
        """Open RTSP through FFmpeg and receive scaled BGR frames on stdout."""
        assert isinstance(self._source, str)
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-rtsp_transport",
            "tcp",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-i",
            self._source,
            "-an",
            "-vf",
            f"scale={self._width}:{self._height}",
            # Do not duplicate frames to reach the configured processing rate.
            # CameraWorker applies that rate as a ceiling after capture, so the
            # dashboard FPS always represents distinct frames it processed.
            "-vsync",
            "0",
            "-pix_fmt",
            "bgr24",
            "-f",
            "rawvideo",
            "-",
        ]
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=self._ffmpeg_frame_size * 2,
            )
        except OSError as exc:
            raise RuntimeError("Failed to start FFmpeg for RTSP capture") from exc

        if process.stdout is None:
            process.kill()
            raise RuntimeError("FFmpeg did not provide a video output pipe")

        self._ffmpeg_process = process
        self._sequence = 0
        self._actual_width = self._width
        self._actual_height = self._height
        # FFmpeg's rawvideo pipe does not expose the RTSP stream's negotiated
        # frame rate. Keep this unknown rather than presenting the configured
        # processing limit as a camera measurement.
        self._actual_fps = None
        LOGGER.info("Using system FFmpeg RTSP backend at %dx%d", self._width, self._height)

    def read(self) -> tuple[np.ndarray, float] | tuple[None, None]:
        """Đọc một frame từ camera.

        Returns
        -------
        (frame, timestamp) nếu thành công
        (None, None) nếu thất bại

        Lưu ý quan trọng:
        - Timestamp được lấy NGAY SAU KHI đọc frame, trước mọi xử lý khác
        - Dùng time.monotonic() — đồng hồ không bị ảnh hưởng bởi chỉnh giờ hệ thống
        """
        # Kiểm tra camera đã được mở chưa
        if self._cap is None and self._ffmpeg_process is None:
            raise RuntimeError("Camera not opened — call open() first")

        if self._ffmpeg_process is not None:
            if self._ffmpeg_process.stdout is None:
                return None, None
            raw_frame = self._ffmpeg_process.stdout.read(self._ffmpeg_frame_size)
            if len(raw_frame) != self._ffmpeg_frame_size:
                return None, None
            frame = np.frombuffer(raw_frame, dtype=np.uint8).reshape(
                self._height, self._width, 3,
            ).copy()
            ret = True
        else:
            assert self._cap is not None
            ret, frame = self._cap.read()

        # Thất bại → trả về None
        if not ret or frame is None:
            return None, None

        # Ghi timestamp NGAY LẬP TỨC (trước khi xử lý)
        captured_at_s = time.monotonic()
        self._sequence += 1

        return frame, captured_at_s

    def __iter__(self) -> Iterator[tuple[np.ndarray, float]]:
        """Đọc frame liên tục, retry khi camera lỗi đọc tạm thời.

        Một lần ``read()`` thất bại chưa đủ để kết thúc chương trình vì webcam USB
        có thể rớt frame ngắn hạn. Iterator chỉ dừng khi số lỗi liên tiếp vượt ngưỡng.
        """
        consecutive_failures = 0
        while True:
            frame, ts = self.read()
            if frame is None:
                consecutive_failures += 1
                LOGGER.warning(
                    "Camera read failed (%d/%d)",
                    consecutive_failures,
                    self._max_read_failures,
                )
                if consecutive_failures >= self._max_read_failures:
                    if not (
                        isinstance(self._source, str)
                        and self._source.lower().startswith("rtsp://")
                    ):
                        LOGGER.error("Camera read failed too many times; stopping capture")
                        break

                    LOGGER.warning(
                        "RTSP stream failed too many times; reconnecting in %.1f seconds",
                        self._reconnect_delay_s,
                    )
                    self.release()
                    if self._reconnect_delay_s > 0.0:
                        time.sleep(self._reconnect_delay_s)
                    try:
                        self.open()
                    except RuntimeError as exc:
                        LOGGER.warning("RTSP reconnect failed: %s", exc)
                        if self._reconnect_delay_s > 0.0:
                            time.sleep(self._reconnect_delay_s)
                        continue
                    consecutive_failures = 0
                    continue
                if self._read_retry_delay_s > 0.0:
                    time.sleep(self._read_retry_delay_s)
                continue

            consecutive_failures = 0
            yield frame, ts

    def release(self) -> None:
        """Giải phóng camera.

        An toàn khi gọi nhiều lần — kiểm tra _cap trước khi release.
        """
        if self._ffmpeg_process is not None:
            process = self._ffmpeg_process
            self._ffmpeg_process = None
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            LOGGER.debug("FFmpeg RTSP process released")

        if self._cap is not None:
            self._cap.release()   # Giải phóng tài nguyên OpenCV
            self._cap = None      # Đánh dấu đã đóng
            LOGGER.debug("Camera %s released", self._source)

    @property
    def actual_width(self) -> int | None:
        """Chiều rộng thực tế camera chấp nhận sau khi open()."""
        return self._actual_width

    @property
    def actual_height(self) -> int | None:
        """Chiều cao thực tế camera chấp nhận sau khi open()."""
        return self._actual_height

    @property
    def actual_fps(self) -> float | None:
        """FPS thực tế camera báo lại sau khi open()."""
        return self._actual_fps

    @property
    def actual_resolution(self) -> tuple[int, int] | None:
        """Resolution thực tế sau khi open(), hoặc None nếu chưa mở camera."""
        if self._actual_width is None or self._actual_height is None:
            return None
        return self._actual_width, self._actual_height
