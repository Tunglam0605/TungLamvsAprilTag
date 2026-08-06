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

`APRILTAG_OUTPUT_TOKEN` có thể đặt riêng cho các endpoint output
`/api/v1/warehouse/status` và `/api/v1/fms/occupancy-bits`. API output chỉ trả ma trận trạng thái, không trả
ID tag, URL camera hoặc credential.

## Tích hợp đầu ra (FMS/server công ty)

WebUI có trang `Tích hợp đầu ra` được bảo vệ bằng quyền camera-admin. Trang này
cho phép gửi snapshot trạng thái kho một chiều bằng HTTP API hoặc MQTT. Bộ gửi
chạy ở daemon thread riêng nên server đích chậm không chặn luồng camera và
AprilTag; bỏ chọn bật gửi để dừng toàn bộ lưu lượng đi ra.

HTTP API có URL, phương thức POST/PUT, payload JSON hoặc chuỗi bit `0110...`,
timeout và Bearer token tùy chọn. MQTT có host/port broker, topic,
username/password, TLS, QoS 0/1, retain và client ID. Token/mật khẩu là
write-only: API GET chỉ trả `token_set`/`password_set`; để trống ô bí mật khi
lưu sẽ giữ nguyên giá trị cũ.

Hợp đồng FMS chỉ đọc cho server khác truy cập bằng output token:

```text
GET /api/v1/fms/occupancy-bits                 (JSON)
GET /api/v1/fms/occupancy-bits?format=bitstring (raw 0101...)
X-Output-Token: <APRILTAG_OUTPUT_TOKEN>
```

JSON gồm `occupied_bits`, `valid_bits`, các bộ đếm, `sequence` và
`layout_version`. Bit được xếp từ trái sang phải, rồi từ trên xuống dưới; `1`
là OCCUPIED và `0` là không OCCUPIED. Bên nhận nên kiểm tra `valid_bits` trước
khi điều phối vị trí đang UNKNOWN/FAULT.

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
