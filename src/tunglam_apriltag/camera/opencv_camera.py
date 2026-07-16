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
import time  # Đo thời gian monotonic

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
        width: int = 640,
        height: int = 480,
        fps: int = 30,
    ) -> None:
        # Lưu tham số
        self._index = index
        self._width = width
        self._height = height
        self._fps = fps

        # Trạng thái internal
        self._cap: cv2.VideoCapture | None = None  # None = chưa mở
        self._sequence: int = 0                     # Số thứ tự frame

    # ------------------------------------------------------------------
    # CameraSource interface — bắt buộc implement
    # ------------------------------------------------------------------

    def open(self) -> None:
        """Mở camera. Tự động gọi bởi context manager (__enter__)."""
        # Nếu camera đã mở, đóng lại trước khi mở mới
        if self._cap is not None:
            LOGGER.warning("Camera %d already open, closing first", self._index)
            self.release()

        LOGGER.info(
            "Opening camera %d (%dx%d @ %d FPS)",
            self._index,
            self._width,
            self._height,
            self._fps,
        )

        # Tạo đối tượng VideoCapture — thực chất là mở kết nối đến camera
        cap = cv2.VideoCapture(self._index)

        # Kiểm tra xem camera có mở được không
        if not cap.isOpened():
            raise RuntimeError(f"Failed to open camera index {self._index}")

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
        if self._cap is None:
            raise RuntimeError("Camera not opened — call open() first")

        # Đọc frame — ret = True nếu thành công
        ret, frame = self._cap.read()

        # Thất bại → trả về None
        if not ret or frame is None:
            return None, None

        # Ghi timestamp NGAY LẬP TỨC (trước khi xử lý)
        captured_at_s = time.monotonic()
        self._sequence += 1

        return frame, captured_at_s

    def release(self) -> None:
        """Giải phóng camera.

        An toàn khi gọi nhiều lần — kiểm tra _cap trước khi release.
        """
        if self._cap is not None:
            self._cap.release()   # Giải phóng tài nguyên OpenCV
            self._cap = None      # Đánh dấu đã đóng
            LOGGER.debug("Camera %d released", self._index)
