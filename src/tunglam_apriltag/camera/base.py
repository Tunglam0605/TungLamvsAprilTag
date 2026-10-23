"""camera/base.py — Định nghĩa giao diện chuẩn cho các loại camera.

Tại sao cần file này?
- Dự án có thể dùng nhiều loại camera khác nhau: webcam, RealSense, camera IP, ...
- File này định nghĩa "hợp đồng" (protocol) mà mọi loại camera PHẢI tuân theo:
    open() → đọc frame → read() → release()
- Nhờ đó, các module khác (app.py, detector) không cần biết camera là loại gì,
  chỉ cần biết nó có open(), read(), release().

Ý nghĩa từng thư viện:
- abc: Abstract Base Classes — cho phép tạo class "trừu tượng" không thể khởi tạo trực tiếp
  mà phải có lớp con kế thừa. Như một bản thiết kế bắt buộc.
- collections.abc.Iterator: Interface cho vòng lặp for...in. CameraSource implement nó
  để app.py có thể dùng for frame in camera.
"""

from __future__ import annotations

import abc  # Abstract Base Class — tạo interface bắt buộc
from collections.abc import Iterator  # Kiểu Iterator cho vòng lặp for...in

import numpy as np  # Mảng số — frame là np.ndarray


class CameraSource(abc.ABC):
    """CameraSource — Giao diện (interface) cho mọi loại camera.

    Bất kỳ class camera nào cũng PHẢI kế thừa class này và implement 3 phương thức:
    - open(): Mở camera
    - read(): Đọc một frame
    - release(): Đóng camera

    Ngoài ra, class này cung cấp sẵn:
    - Context manager (with statement) — tự động open/release
    - Iterator (for...in) — vòng lặp đọc frame liên tục

    Ví dụ sử dụng:
        with camera:                    # Tự động open()
            for frame, ts in camera:    # Tự động read() liên tục
                process(frame)          # Xử lý frame
                                        # Khi thoát vòng lặp → tự động release()
    """

    @abc.abstractmethod
    def open(self) -> None:
        """open() — Mở kết nối đến camera.

        Gọi các cấu hình cần thiết (độ phân giải, FPS, ...).
        Phải báo lỗi (raise) nếu không mở được camera.
        """

    @abc.abstractmethod
    def read(self) -> tuple[np.ndarray, float] | tuple[None, None]:
        """read() — Đọc một frame từ camera.

        Returns
        -------
        (frame, captured_at_s) nếu thành công:
            frame: Ảnh uint8 BGR shape (H, W, 3), hoặc grayscale shape (H, W)
                khi source công bố ``output_pixel_format == "gray8"``.
            captured_at_s: Thời gian monotonic lúc chụp (giây)
        (None, None) nếu thất bại (mất kết nối, hết frame, ...)
        """

    @abc.abstractmethod
    def release(self) -> None:
        """release() — Giải phóng camera.

        PHẢI luôn gọi khi thoát. Giải phóng tài nguyên để camera không bị lock.
        Có thể gọi nhiều lần (phải an toàn).
        """

    @property
    def output_fps_capped(self) -> bool:
        """Whether this source guarantees output at or below its configured FPS.

        Sources default to ``False`` because camera/backend FPS requests are often
        advisory. Existing and test sources therefore remain compatible without
        having to implement this optional capability.
        """
        return False

    @property
    def output_pixel_format(self) -> str:
        """Return the source frame contract; legacy sources remain BGR24."""
        return "bgr24"

    # -- Context manager ------------------------------------------------
    # "with camera:" sẽ tự động gọi open() và release()
    # __enter__: chạy khi vào khối with
    # __exit__: chạy khi thoát khối with (kể cả khi có exception)

    def __enter__(self) -> CameraSource:
        """Open the source when entering a ``with`` block."""
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        """Always release the source when leaving a ``with`` block."""
        self.release()

    # -- Iterator support ------------------------------------------------
    # "for frame_bgr, captured_at_s in camera:" sẽ tự động gọi read()
    # cho đến khi read() trả về None.
    # __iter__: trả về iterator chính nó
    # __next__: được định nghĩa bởi hàm generator bên dưới (yield)

    def __iter__(self) -> Iterator[tuple[np.ndarray, float]]:
        """Yield frames until the source reports end-of-stream."""
        while True:
            frame, ts = self.read()
            if frame is None:
                break
            yield frame, ts

