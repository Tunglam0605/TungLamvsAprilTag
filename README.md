# TungLamvsAprilTag

Hệ thống quản lý kho chạy trên PC trung tâm. Hệ thống đọc đồng thời nhiều
camera IP qua RTSP, nhận diện AprilTag 2D và xuất trạng thái cho từng vị trí
kho. Nó không cần Raspberry Pi và không dùng pose 3D để quyết định trạng thái
kho.

## Quy ước nghiệp vụ

- Nhìn thấy AprilTag ổn định: `EMPTY`.
- Tag đã từng được nhìn thấy nhưng không còn thấy quá `presence_timeout_s`,
  trong khi một camera được gán slot vẫn khỏe: `OCCUPIED`.
- Chưa có dữ liệu hoặc không có camera nào được gán slot: `UNKNOWN`.
- Mọi camera được gán slot đều lỗi, mất kết nối, stale hoặc frozen: `FAULT`.

Mọi camera nhận mọi AprilTag. Slot registry và ROI camera mới quyết định tag
nào được dùng để cập nhật từng vị trí kho.

## Production path

```text
RTSP camera
  -> CameraWorker (per camera, latest-frame processing, reconnect)
  -> AprilTagDetector (2D)
  -> explicit camera-to-slot association
  -> in-memory occupancy state + optional SQLite audit store
  -> authenticated API / WebUI
```

`web/` chỉ là HTTP, security, assets và application service. Camera lifecycle
nằm trong `camera/`; slot state và phần lưu lịch sử tùy chọn nằm trong `warehouse/`.
Lưu lịch sử cục bộ mặc định tắt để thiết bị có thể chỉ đóng vai trò cảm biến
và gửi MQTT. Có thể bật tạm trên trang **Nhật ký quan sát** khi chạy thử hoặc
đánh giá độ ổn định; tắt lại không xóa các bản ghi đã có.

## Cài đặt

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

## Chạy WebUI production

Tạo cấu hình riêng (không commit vì có thể chứa credential RTSP):

```powershell
Copy-Item config/monitoring.example.toml config/monitoring.toml
$env:APRILTAG_WEBUI_TOKEN = "a-long-random-token"
# Khuyến nghị đặt token admin camera riêng:
$env:APRILTAG_CAMERA_ADMIN_TOKEN = "another-long-random-token"
tunglam-apriltag-webui --config config/monitoring.toml
```

## Xuất dữ liệu MQTT (FMS/server công ty)

WebUI có trang `Xuất dữ liệu MQTT` được bảo vệ bằng quyền camera-admin. Trang này
gửi snapshot trạng thái kho một chiều qua MQTT. Bộ gửi
chạy ở daemon thread riêng nên server đích chậm không chặn luồng camera và
AprilTag; bỏ chọn bật MQTT để dừng toàn bộ lưu lượng đi ra.

MQTT có broker/port, mã công ty (`company_id`), mã địa điểm (`site_id`), ID kho
cố định (`warehouse_id`), username/password, TLS, QoS 0/1, retain và client ID.
`warehouse_id` là định danh tích hợp, không tự thay đổi khi kỹ sư đổi tên hiển
thị kho trong trang `Quản lý kho`. Mật khẩu là write-only: API nội bộ của WebUI
chỉ trả `password_set`; để trống ô mật khẩu khi lưu sẽ giữ nguyên giá trị cũ.

Mỗi snapshot luôn được publish đồng thời lên hai topic do hệ thống tạo:

```text
warehouse/vision/<company_id>/<site_id>/<warehouse_id>/status/json
warehouse/vision/<company_id>/<site_id>/<warehouse_id>/status/bits

warehouse/vision/aubot/ha-noi/kho-vp/status/json
warehouse/vision/aubot/ha-noi/kho-vp/status/bits
```

FMS có thể subscribe `warehouse/vision/+/+/+/status/+` để nhận cả hai dạng của
mọi kho, hoặc chọn riêng hậu tố `/json` hay `/bits`. Topic `/status/json` mang
JSON contract có `schema = "WAREHOUSE_STATUS_V1"`, `source_type = "vision"`,
`company_id`, `site_id`, `warehouse_id`, `warehouse_name`, `states`,
`state_bits`, các bộ đếm, `sequence`, `layout_version` và thời điểm tạo snapshot.
Các ô được xếp từ trái sang phải, rồi từ trên xuống dưới. `states` là danh sách
trạng thái có tên và `state_bits` là biểu diễn nhị phân tương ứng; đây là hai
trường authoritative mà bên nhận phải sử dụng.

Ví dụ JSON rút gọn:

```json
{
  "schema": "WAREHOUSE_STATUS_V1",
  "source_type": "vision",
  "company_id": "aubot",
  "site_id": "ha-noi",
  "warehouse_id": "kho-vp",
  "warehouse_name": "Kho VP",
  "slot_count": 4,
  "order": "left_to_right_top_to_bottom",
  "states": ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"],
  "state_bits": "00011011"
}
```

Mỗi ô luôn chiếm đúng 2 bit liên tiếp trong `state_bits`:

| Bit | Trạng thái | Ý nghĩa |
| --- | --- | --- |
| `00` | `EMPTY` | Ô trống |
| `01` | `OCCUPIED` | Ô có hàng |
| `10` | `UNKNOWN` | Chưa đủ dữ liệu để xác định |
| `11` | `FAULT` | Lỗi camera hoặc không còn camera khỏe quan sát ô |

Ví dụ ba ô lần lượt `EMPTY`, `OCCUPIED`, `FAULT` tạo `state_bits = "000111"`.
Topic `/status/bits` gửi trực tiếp chính chuỗi `state_bits`, có độ dài bằng
`slot_count * 2`, không có dấu phân cách hoặc ký tự xuống dòng.
Schema `WAREHOUSE_STATUS_V1` không gửi `occupied_bits`/`valid_bits`, tránh việc
hệ thống nhận nhầm `UNKNOWN` hoặc `FAULT` thành ô trống. Khuyến nghị QoS 1 và Retain bật để
subscriber mới nhận ngay trạng thái gần nhất.

Thiết lập camera trong WebUI yêu cầu xác thực WebUI lẫn quyền camera-admin.
RTSP credentials được trả về API chỉ cho camera-admin và được redaction trong
log. Mỗi camera có worker và reconnect độc lập; preview MJPEG không điều khiển
việc detection chạy nền.

## Cấu hình warehouse

`config/monitoring.example.toml` là schema tham khảo. Các giá trị quan trọng:

```toml
[webui]
presence_timeout_s = 3.0
camera_stale_after_s = 5.0
# Disabled by default because a static warehouse view can be legitimate.
camera_frozen_after_s = 0.0

[warehouse]
name = "Kho chinh"
family = "tagStandard41h12"
rows = 4
columns = 6
start_tag_id = 1

[[cameras]]
id = "gate-a"
source = "rtsp://user:password@camera-ip:554/stream1"
resolution_mode = "auto"
performance_mode = "auto"
detector_initial_width = 1280
minimum_working_tag_edge_px = 14.0
```

In automatic performance mode, capture and WebUI preview remain at the camera's
native resolution. Only the detector input is resized from measured latency and
tag size. The process reserves CPU for FFmpeg, WebUI, and the operating system;
manual mode continues to use the configured `threads` and `quad_decimate` exactly.

Gán mỗi slot cần giám sát vào ít nhất một camera view. Khi chỉnh grid kho,
ID tag trong grid là nguồn chân lý; các observation ngoài grid không thể thay
đổi matrix kho.

## Warehouse setup

The WebUI stores a warehouse name and one AprilTag family for every camera.
The setup screen shows each supported family, its valid ID range, and local
reference images. IDs must stay within `0..N-1` for the selected family. The
editable WebUI grid remains capped at 1,000 positions so browsers stay
responsive; it never exceeds the selected family's ID capacity.

The bundled family and ID-0 reference images come from
[AprilRobotics/apriltag-imgs](https://github.com/AprilRobotics/apriltag-imgs),
distributed under BSD-2-Clause.

## Windows portable package

Build a folder that runs on another Windows x64 computer without installing
Python, pip packages, or FFmpeg:

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[build]'
.\scripts\build_portable.ps1
```

The ready-to-transfer archive is named
`dist/TungLamAprilTag-windows-x64-YYYYMMDD-HHMMSS.zip`. It
includes the WebUI executable, FFmpeg, local AprilTag reference images, a
sample `config/monitoring.toml`, and `Chay-WebUI.cmd`. On the target machine,
extract it, set up cameras in the WebUI, then double-click `Chay-WebUI.cmd`.
The launcher asks for the WebUI and camera-admin passwords each time instead
of storing them in the archive.

To intentionally transfer the current local RTSP configuration too, use the
following command. Treat the resulting ZIP as sensitive because it can contain
camera credentials:

```powershell
.\scripts\build_portable.ps1 -IncludeLocalConfig
```

To also include the complete printable AprilTag image library, add
`-IncludeTagLibrary`. This is optional because it contains more than 159,000
image files and is not needed to operate the WebUI.

## Diagnostic tools

Pose/calibration/tracking đơn mục tiêu là công cụ diagnostic độc lập trong
`tunglam_apriltag.diagnostics`. CLI `tunglam-apriltag` vẫn hỗ trợ calibration,
pose 3D, TF và desktop debug để setup hoặc điều tra camera; các module này
không được WebUI production khởi tạo hoặc import.

```powershell
tunglam-apriltag --config config/default.toml --help
python -m tunglam_apriltag.calibration.calibrate --help
```

`SingleTargetTagTracker` chỉ phục vụ diagnostic pose. Warehouse không có global
tracker và không dựa vào roll/pitch/yaw, axes hay cube 3D.

## Kiểm tra

```powershell
ruff check .
pytest
python -m compileall src
python -c "import tunglam_apriltag"
python -c "import tunglam_apriltag.webui"
tunglam-apriltag --help
tunglam-apriltag-webui --help
```

Sau khi đổi JavaScript, kiểm tra từng file đã sửa, ví dụ:

```powershell
node --check src/tunglam_apriltag/web_assets/camera-detail.js
```

Hardware/RTSP soak test vẫn phải chạy với camera thật sau mỗi thay đổi mạng,
firmware camera hoặc topology kho.
