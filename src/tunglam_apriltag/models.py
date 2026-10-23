"""models.py — Định nghĩa cấu trúc dữ liệu chuẩn cho toàn bộ pipeline.

Tại sao cần file này?
- Mỗi module trong pipeline (camera, detector, pose estimator, ...) cần trao đổi dữ liệu
  với nhau. Nếu mỗi module tự định nghĩa kiểu dữ liệu riêng (dictionary, tuple, ...) thì
  sẽ dễ gây lỗi và khó bảo trì.
- File này định nghĩa các "data contract" (hợp đồng dữ liệu) — là các class chuẩn hoá
  mà tất cả module PHẢI tuân theo.

Ý nghĩa từng thư viện:
- `dataclasses`: Tạo class tự động sinh __init__, __repr__, __eq__ — viết nhanh, dễ đọc
- `numpy`: Thư viện số học Python. Dùng mảng np.ndarray thay vì list vì nhanh hơn,
  tiện cho OpenCV và các phép biến đổi ma trận
"""

from __future__ import annotations  # Cho phép dùng cú pháp type hint hiện đại (Python 3.7+)

import dataclasses  # Decorator @dataclass tự động tạo constructor, __repr__, ...

import numpy as np  # Thư viện tính toán ma trận / mảng số học


@dataclasses.dataclass(frozen=True)
# frozen=True: không cho sửa đổi sau khi tạo (immutable) — tránh lỗi do vô tình thay đổi dữ liệu
class FramePacket:
    """FramePacket — Gói tin chứa một khung hình từ camera.

    Đây là kiểu dữ liệu đầu vào cho detector. Mỗi lần camera đọc được một frame,
    nó được đóng gói thành FramePacket kèm timestamp để tính latency.

    Attributes:
        frame_bgr: Ảnh màu dạng BGR (OpenCV mặc định), shape (H, W, 3).
                   H = chiều cao, W = chiều rộng, 3 = kênh màu Blue-Green-Red.
                   Kiểu numpy.ndarray (mảng số) để OpenCV có thể xử lý trực tiếp.
        captured_at_s: Thời điểm chụp frame, tính bằng giây.
                       Dùng time.monotonic() — loại đồng hồ không bị điều chỉnh
                       (không sợ sai nếu chỉnh giờ hệ thống).
                       Dùng để tính độ trễ (latency) và timeout.
        sequence: Số thứ tự frame (1, 2, 3, ...). Tăng dần, không bao giờ lặp lại.
                  Dùng để log và debug.
    """
    frame_bgr: np.ndarray          # Ảnh màu BGR, shape (H, W, 3), kiểu uint8 (0-255)
    captured_at_s: float            # Timestamp từ đồng hồ monotonic, đơn vị giây
    sequence: int                   # Số thứ tự frame


@dataclasses.dataclass(frozen=True)
class TagDetection:
    """TagDetection — Kết quả phát hiện một AprilTag trong ảnh.

    Sau khi detector xử lý frame, mỗi tag tìm thấy được biểu diễn bởi một TagDetection.
    Chứa thông tin: ID của tag, 4 góc trong ảnh, chất lượng phát hiện,...

    Attributes:
        family: Họ AprilTag, ví dụ 'tag36h11'. Mỗi họ có cấu trúc mã khác nhau.
        tag_id: Số ID của tag (0, 1, 2, ...). Mỗi tag in ra có một ID riêng.
        corners_px: Toạ độ 4 góc của tag TRONG ẢNH (pixel).
                   shape (4, 2) — 4 điểm, mỗi điểm (x, y).
                   Thứ tự: góc dưới-trái, dưới-phải, trên-phải, trên-trái.
        center_px: Toạ độ tâm tag trong ảnh, shape (2,) = (x, y).
        hamming: Khoảng cách Hamming — số bit lỗi được phát hiện và sửa.
                 0 = hoàn hảo. Càng cao càng nhiều lỗi.
        decision_margin: Điểm chất lượng detection. Càng lớn càng chắc chắn.
                        pupil-apriltags trả về giá trị từ 0 đến 255.
                        Thường lọc bỏ các detection có margin < 35.
        captured_at_s: Timestamp lúc chụp frame gốc (giống FramePacket).
                      Dùng để đồng bộ detection với frame.
    """
    family: str                    # Tên họ tag, vd: "tag36h11"
    tag_id: int                    # ID của tag
    corners_px: np.ndarray         # 4 góc tag trong ảnh, shape (4, 2), đơn vị pixel
    center_px: np.ndarray          # Tâm tag trong ảnh, shape (2,), đơn vị pixel
    hamming: int                   # Khoảng cách Hamming (lỗi bit)
    decision_margin: float         # Điểm tin cậy (càng cao càng tốt)
    captured_at_s: float           # Thời điểm frame gốc


@dataclasses.dataclass(frozen=True)
class TagPose:
    """TagPose — Vị trí 3D của tag so với camera.

    Đây là kết quả của pose estimator. Từ 4 góc 2D của tag trong ảnh và thông số
    camera (tiêu cự, tâm ảnh), solvePnP tính ra vị trí 3D của tag trong không gian.

    Công thức biến đổi:
        p_camera = R @ p_tag + t
    Trong đó:
        - p_tag: toạ độ 1 điểm trong hệ toạ độ của tag (tag frame)
        - R: ma trận xoay 3×3 — tag đang xoay bao nhiêu so với camera
        - t: vector tịnh tiến 3×1 — tag đang ở đâu so với camera
        - p_camera: toạ độ điểm đó trong hệ toạ độ của camera

    Attributes:
        family: Họ AprilTag.
        tag_id: ID của tag.
        translation_m: Vector tịnh tiến [x, y, z] tính bằng MÉT.
                      - x: sang phải ảnh (camera trái-phải)
                      - y: xuống dưới ảnh (camera trên-dưới)
                      - z: hướng ra xa camera (camera trước-sau)
        rotation_matrix: Ma trận xoay 3×3 — biểu diễn hướng của tag.
                        Là biểu diễn chuẩn nội bộ (không dùng Euler góc).
        pose_error: Sai số tái chiếu (reprojection error) — càng nhỏ càng chính xác.
                   None nếu không tính được.
        captured_at_s: Timestamp đồng bộ với detection.
    """
    family: str                    # Họ tag
    tag_id: int                    # ID tag
    translation_m: np.ndarray      # [x, y, z] mét, shape (3,)
    rotation_matrix: np.ndarray    # Ma trận xoay 3×3
    pose_error: float | None       # Sai số tái chiếu (None = không có)
    captured_at_s: float           # Timestamp


@dataclasses.dataclass(frozen=True)
class TagObservation:
    """TagObservation — Một tag đã detect kèm pose đúng của chính detection đó.

    Đây là data contract sau khi pipeline ghép detection → solvePnP → filter.
    Mỗi observation giữ dữ liệu của một tag trong cùng một object để không bị lệch
    khi có nhiều tag hoặc nhiều bản in trùng ID.
    """

    detection: TagDetection        # Detection gốc từ AprilTag detector
    raw_pose: TagPose | None       # Pose thô từ solvePnP, chưa lọc
    pose: TagPose | None           # Pose đã lọc, dùng cho tracking/render

    @property
    def tag_id(self) -> int:
        """ID tag lấy trực tiếp từ detection."""
        return self.detection.tag_id


@dataclasses.dataclass(frozen=True)
class TrackingResult:
    """TrackingResult — Kết quả theo dõi tag theo thời gian.

    State machine quản lý trạng thái:
        SEARCHING: chưa thấy tag bao giờ
        TRACKING: đang bám tag
        LOST: đã thấy tag nhưng bị mất tín hiệu quá lâu

    Attributes:
        state: Trạng thái hiện tại: 'SEARCHING' | 'TRACKING' | 'LOST'
        detection: Detection mới nhất (None nếu LOST hoặc SEARCHING)
        pose: Pose mới nhất (None nếu không có calibration, LOST, hoặc SEARCHING)
        age_s: Thời gian (giây) kể từ lần cuối thấy tag hợp lệ.
              Dùng để quyết định khi nào chuyển TRACKING → LOST.
    """
    state: str                     # 'SEARCHING' | 'TRACKING' | 'LOST'
    detection: TagDetection | None # Detection gần nhất (hoặc None)
    pose: TagPose | None           # Pose gần nhất (hoặc None)
    age_s: float                   # Thời gian mất tag (giây)

