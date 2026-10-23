"""config.py — Nạp và kiểm tra cấu hình từ file TOML.

Tại sao cần file này?
- Mọi thông số thay đổi theo máy (camera index, độ phân giải, kích thước tag, ...)
  KHÔNG được hard-code trong code Python.
- File TOML chứa tất cả thông số đó. File này có nhiệm vụ đọc TOML và tạo ra
  một đối tượng AppConfig để các module khác dùng.

Luật bất di bất dịch:
- Không hard-code camera index, COM port, tag size, intrinsic camera
- Tất cả PHẢI qua config loader này
"""

from __future__ import annotations

import dataclasses  # Tạo class cấu hình với default values
import logging  # Ghi log — không dùng print()
import pathlib  # Xử lý đường dẫn kiểu Pythonic (pathlib.Path thay vì string)
from typing import Any  # Kiểu dữ liệu "bất kỳ" cho dict TOML

from tunglam_apriltag.compat.toml import load as load_toml

LOGGER = logging.getLogger(__name__)  # Logger riêng cho module này

# ---------------------------------------------------------------------------
# Đường dẫn mặc định đến thư mục config/
# __file__ là đường dẫn file config.py đang chạy
# resolve() -> absolute path
# parent -> thư mục chứa file (src/tunglam_apriltag/)
# parent.parent -> src/
# parent.parent.parent -> thư mục gốc dự án
# / "config" -> thêm config/ vào cuối
# ---------------------------------------------------------------------------

_CONFIG_DIR = pathlib.Path(__file__).resolve().parent.parent.parent / "config"


# ---------------------------------------------------------------------------
# AppConfig — Class chứa toàn bộ cấu hình runtime
# ---------------------------------------------------------------------------
# frozen=True: không cho sửa config sau khi tạo (tránh bug)
# Mỗi field có giá trị mặc định — nếu file TOML không có section nào,
# config vẫn hoạt động với default values


@dataclasses.dataclass(frozen=True)
class AppConfig:
    """Cấu hình runtime — load từ file TOML, mọi field đều có default.

    Cách dùng:
        config = load_config("config/default.toml")
        print(config.camera_index)    # Camera số mấy
        print(config.apriltag_family) # Họ AprilTag
    """

    # -- Camera -----------------------------------------------------------------
    # Các thông số camera: index, resolution, FPS
    camera_index: int = 0            # Camera số mấy (0 = webcam đầu tiên)
    camera_width: int = 640          # Chiều rộng ảnh (pixel)
    camera_height: int = 480         # Chiều cao ảnh (pixel)
    camera_fps: int = 30             # Số khung hình/giây mong muốn
    camera_source: str = ""          # Nguồn camera tùy chọn: để trống = dùng index, hoặc RTSP URL

    # -- AprilTag ----------------------------------------------------------------
    # Thông số cho detector
    apriltag_family: str = "tagStandard41h12"  # Family mặc định, có 2.115 ID hợp lệ
    apriltag_threads: int = 4             # Số luồng xử lý song song khi detect
    apriltag_quad_decimate: float = 1.0   # Giảm độ phân giải ảnh trước khi detect
                                           # 1.0 = giữ nguyên, 2.0 = 1/2, càng cao càng nhanh
    apriltag_refine_edges: bool = True    # Tinh chỉnh cạnh tag (chậm hơn nhưng chính xác hơn)
    apriltag_minimum_decision_margin: float = 35.0  # Lọc bỏ detection yếu (margin < 35)

    # -- Pose --------------------------------------------------------------------
    # Thông số cho pose estimation 3D
    pose_enabled: bool = False        # Mặc định TẮT pose (cần calibration mới bật)
    pose_tag_size_m: float = 0.100    # Kích thước tag (mét). QUAN TRỌNG: phải đo thực tế
    pose_calibration_path: str = ""   # Đường dẫn đến file calibration .toml

    # -- Tracking ----------------------------------------------------------------
    # State machine cho theo dõi tag
    tracking_lost_timeout_s: float = 0.25      # Bao lâu (giây) không thấy tag thì báo LOST
    tracking_maximum_pose_jump_m: float = 0.30 # Nhảy vị trí tối đa (mét) giữa 2 frame
                                                # Lớn hơn → coi là outlier, reject

    # -- Display ----------------------------------------------------------------
    # Hiển thị
    display_enabled: bool = True      # Bật/tắt cửa sổ hiển thị
    display_show_fps: bool = True     # Hiện FPS trên màn hình
    display_show_latency: bool = True # Hiện độ trễ trên màn hình
    display_show_steps: bool = True   # Hiện 4 bước xử lý: raw, grayscale, detection, final
    display_show_decision_margin: bool = True

    # -- Console ----------------------------------------------------------------
    console_report_ids: bool = False  # In ID tag thay đổi ra terminal


# ---------------------------------------------------------------------------
# Public API — 2 hàm chính
# ---------------------------------------------------------------------------


def load_config(path: pathlib.Path | str | None = None) -> AppConfig:
    """load_config — Đọc file TOML và trả về AppConfig.

    Cách dùng:
        config = load_config("config/default.toml")
        config = load_config()  # Tự động tìm config/default.toml

    Nguyên lý hoạt động:
        1. Xác định đường dẫn file TOML (từ tham số hoặc mặc định)
        2. Mở file và parse bằng tomli
        3. Gộp dữ liệu từ TOML với default values
        4. Trả về AppConfig sẵn sàng dùng

    Raises:
        FileNotFoundError: Không tìm thấy file config
        tomli.TOMLDecodeError: File TOML sai cú pháp
        ValueError: Giá trị không hợp lệ
    """
    # Bước 1: Xác định đường dẫn file
    resolved = _resolve_path(path)

    # Bước 2: Đọc file TOML (ở chế độ binary vì tomli yêu cầu)
    with open(resolved, "rb") as fh:
        raw: dict[str, Any] = load_toml(fh)

    # Bước 3: Gộp dữ liệu và trả về AppConfig
    return _merge(raw)


def make_default_config() -> str:
    """make_default_config — Tạo nội dung TOML mặc định (dạng string).

    Dùng để tạo file config mẫu cho người dùng mới.
    """
    # Cấu trúc sections: mỗi section là một dict con
    sections: dict[str, dict[str, Any]] = {
        "camera": {
            "source": "",
            "index": 0,
            "width": 640,
            "height": 480,
            "fps": 30,
        },
        "apriltag": {
            "family": "tagStandard41h12",
            "threads": 4,
            "quad_decimate": 1.0,
            "refine_edges": True,
            "minimum_decision_margin": 35.0,
        },
        "pose": {
            "enabled": False,
            "tag_size_m": 0.100,
        },
        "tracking": {
            "lost_timeout_s": 0.25,
            "maximum_pose_jump_m": 0.30,
        },
        "display": {
            "enabled": True,
            "show_fps": True,
            "show_latency": True,
            "show_steps": True,
            "show_decision_margin": True,
        },
        "console": {
            "report_ids": False,
        },
    }

    # Xây dựng string TOML từ dict
    lines: list[str] = []
    for section, values in sections.items():
        lines.append(f"[{section}]")        # Tên section, vd: [camera]
        for key, val in values.items():
            lines.append(f"{key} = {_toml_repr(val)}")  # key = value
        lines.append("")                     # Dòng trống giữa các section

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Hàm nội bộ (private, bắt đầu bằng _)
# ---------------------------------------------------------------------------


def _resolve_path(path: pathlib.Path | str | None) -> pathlib.Path:
    """_resolve_path — Xác định đường dẫn file TOML.

    Nếu path = None: tìm trong thư mục config/ mặc định
    Nếu path có: dùng path đó
    """
    if path is not None:
        return pathlib.Path(path).resolve()  # resolve = chuyển sang đường dẫn tuyệt đối
    default = _CONFIG_DIR / "default.toml"   # Mặc định: config/default.toml
    if default.is_file():
        return default.resolve()
    raise FileNotFoundError(                 # Không tìm thấy → báo lỗi rõ ràng
        "No config path given and config/default.toml not found. "
        "Create config/default.toml or pass --config <path>."
    )


def _merge(raw: dict[str, Any]) -> AppConfig:
    """_merge — Gộp dữ liệu từ TOML vào AppConfig.

    Nguyên lý:
    - File TOML có cấu trúc nested (section.key)
    - AppConfig có cấu trúc flat (section_key)
    - Hàm này lấy raw['section']['key'] và chuyển thành section_key=value

    Nếu key nào không có trong TOML, giữ nguyên default từ AppConfig.
    """
    kwargs: dict[str, Any] = {}

    # Hàm nội bộ: lấy giá trị từ TOML, nếu không có thì bỏ qua (dùng default)
    def _get(
        section: str,
        key: str,
        field_name: str | None = None,
    ) -> None:
        # field_name = tên field trong AppConfig
        # Nếu không chỉ định, mặc định = {section}_{key} (vd: camera_index)
        name = field_name or f"{section}_{key}"
        kwargs[name] = raw.get(section, {}).get(key, dataclasses.MISSING)

    # -- Parse từng section --
    _get("camera", "source", "camera_source")
    _get("camera", "index")
    _get("camera", "width", "camera_width")
    _get("camera", "height", "camera_height")
    _get("camera", "fps", "camera_fps")

    _get("apriltag", "family", "apriltag_family")
    _get("apriltag", "threads", "apriltag_threads")
    _get("apriltag", "quad_decimate", "apriltag_quad_decimate")
    _get("apriltag", "refine_edges", "apriltag_refine_edges")
    _get("apriltag", "minimum_decision_margin", "apriltag_minimum_decision_margin")

    _get("pose", "enabled", "pose_enabled")
    _get("pose", "tag_size_m", "pose_tag_size_m")
    _get("pose", "calibration_path", "pose_calibration_path")

    _get("tracking", "lost_timeout_s", "tracking_lost_timeout_s")
    _get("tracking", "maximum_pose_jump_m", "tracking_maximum_pose_jump_m")

    _get("display", "enabled", "display_enabled")
    _get("display", "show_fps", "display_show_fps")
    _get("display", "show_latency", "display_show_latency")
    _get("display", "show_steps", "display_show_steps")
    _get("display", "show_decision_margin", "display_show_decision_margin")
    _get("console", "report_ids", "console_report_ids")

    # Loại bỏ các giá trị MISSING (không có trong TOML) — giữ default từ AppConfig
    present = {k: v for k, v in kwargs.items() if v is not dataclasses.MISSING}

    # Tạo AppConfig với các giá trị đã parse (phần còn lại dùng default)
    return AppConfig(**present)


def _toml_repr(val: Any) -> str:
    """_toml_repr — Chuyển giá trị Python thành biểu diễn TOML.

    TOML khác Python ở chỗ:
    - Boolean: Python=True, TOML=true
    - String: Python có thể dùng ', TOML phải "
    - Số: giống nhau
    """
    if isinstance(val, bool):
        return "true" if val else "false"    # Python True/False → TOML true/false
    if isinstance(val, str):
        return f'"{val}"'                    # String phải có ngoặc kép trong TOML
    return str(val)                          # Số giữ nguyên

