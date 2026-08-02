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

`tag_ids = []` có nghĩa camera chưa được gán slot nào; nó không phải wildcard.
Đặt `discovery_mode = true` chỉ để xem tag khi commissioning. Detection từ
discovery mode không cập nhật trạng thái kho hoặc audit event.

## Production path

```text
RTSP camera
  -> CameraWorker (per camera, latest-frame processing, reconnect)
  -> AprilTagDetector (2D)
  -> explicit camera-to-slot association
  -> in-memory occupancy state + SQLite audit store
  -> authenticated API / WebUI
```

`web/` chỉ là HTTP, security, assets và application service. Camera lifecycle
nằm trong `camera/`; slot state và event persistence nằm trong `warehouse/`.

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

`APRILTAG_OUTPUT_TOKEN` có thể đặt riêng cho endpoint output
`/api/v1/warehouse/status`. API output chỉ trả ma trận trạng thái, không trả
ID tag, URL camera hoặc credential.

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
rows = 4
columns = 6
start_tag_id = 1

[[cameras]]
id = "gate-a"
source = "rtsp://user:password@camera-ip:554/stream1"
tag_ids = [1, 2, 3]
discovery_mode = false
```

Gán mỗi slot cần giám sát vào ít nhất một `tag_ids` camera. Khi chỉnh grid kho,
ID tag trong grid là nguồn chân lý; các observation ngoài grid không thể thay
đổi matrix kho.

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
