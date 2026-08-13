# TungLamvsAprilTag — hệ thống giám sát ô kho bằng nhiều camera

TungLamvsAprilTag chạy trên một PC trung tâm, đọc đồng thời nhiều camera IP qua
RTSP, nhận diện AprilTag 2D và tổng hợp thành một trạng thái duy nhất cho từng ô
kho. WebUI dùng để kỹ sư thiết lập và chẩn đoán; đầu ra tích hợp chính thức cho
FMS/server công ty là MQTT một chiều.

> WebUI production không dùng pose 3D, TF hay bộ bám một mục tiêu để quyết định
> trạng thái kho. Các chức năng đó nằm riêng trong `diagnostics/` để hiệu chuẩn
> và thử nghiệm kỹ thuật.

## Mục lục

- [Bắt đầu nhanh](#bắt-đầu-nhanh)
- [Nguyên lý và trạng thái kho](#nguyên-lý-và-trạng-thái-kho)
- [Kiến trúc xử lý](#kiến-trúc-xử-lý)
- [Camera, ROI và hiệu năng](#camera-roi-và-hiệu-năng)
- [Thiết lập kho và AprilTag](#thiết-lập-kho-và-apriltag)
- [WebUI và phân quyền](#webui-và-phân-quyền)
- [Cấu hình](#cấu-hình)
- [MQTT contract cho FMS](#mqtt-contract-cho-fms)
- [API nội bộ](#api-nội-bộ)
- [Kiểm thử và đóng gói](#kiểm-thử-và-đóng-gói)
- [Xử lý sự cố](#xử-lý-sự-cố)
- [Cấu trúc mã nguồn](#cấu-trúc-mã-nguồn)
- [Checklist triển khai](#checklist-triển-khai)

## Bắt đầu nhanh

### Yêu cầu

- Windows x64 và Python 3.9 trở lên khi chạy từ source.
- `ffmpeg.exe` và `ffprobe.exe` trong `PATH`. `ffprobe` cần thiết khi camera dùng
  `resolution_mode = "auto"` và hệ thống chưa biết độ phân giải native.
- Camera/PC có tuyến mạng đến cổng RTSP, thông thường là TCP 554.

### Cài và chạy từ source bằng PowerShell

```powershell
cd "C:\Users\Admin\Documents\STM32\TungLamvsAprilTag"
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item config\monitoring.example.toml config\monitoring.toml
```

Chạy chỉ trên chính PC:

```powershell
$env:APRILTAG_WEBUI_TOKEN = "<mat-khau-webui>"
$env:APRILTAG_CAMERA_ADMIN_TOKEN = "<mat-khau-quan-tri-camera>"
& .\.venv\Scripts\python.exe -m tunglam_apriltag.webui `
  --config config\monitoring.toml `
  --bind 127.0.0.1 `
  --port 8080 `
  --log-level INFO
```

Mở <http://127.0.0.1:8080>.

Chạy để điện thoại hoặc máy khác trong LAN truy cập:

```powershell
$env:APRILTAG_WEBUI_TOKEN = "<mat-khau-webui>"
$env:APRILTAG_CAMERA_ADMIN_TOKEN = "<mat-khau-quan-tri-camera>"
& .\.venv\Scripts\python.exe -m tunglam_apriltag.webui `
  --config config\monitoring.toml `
  --bind 0.0.0.0 `
  --port 8080 `
  --log-level INFO
```

Trên điện thoại mở `http://<IPv4-của-PC>:8080`. Không nhập `0.0.0.0` hoặc
`127.0.0.1` trên điện thoại. Hai thiết bị phải có đường mạng tới nhau và Windows
Firewall phải cho phép TCP 8080 trên profile mạng đang dùng.

### Chạy bản portable Windows

Sao chép toàn bộ thư mục phát hành sang PC đích rồi chạy `Chay-WebUI.cmd`. File
CMD tự dùng PowerShell với `ExecutionPolicy Bypass`, hỏi hai mật khẩu và mặc định
bind LAN. Muốn chỉ cho PC hiện tại truy cập:

```powershell
.\Chay-WebUI.ps1 -NoLan
```

## Nguyên lý và trạng thái kho

Mỗi ô vật lý gắn với đúng một ID AprilTag. Thấy tag nghĩa là mặt ô đang lộ ra
(`EMPTY`); khi hàng che tag đủ lâu, ô chuyển `OCCUPIED`.

| Trạng thái | Điều kiện nghiệp vụ |
| --- | --- |
| `EMPTY` | Thấy đúng tag trong vùng quan sát và đủ bằng chứng xác nhận. |
| `OCCUPIED` | Ô từng được xác nhận trống; sau đó mọi camera khỏe liên quan đều có frame mới nhưng không thấy tag liên tục đủ thời gian xác nhận. |
| `UNKNOWN` | Khởi động chưa đủ bằng chứng, ô chưa gán camera hoặc đang chờ xác nhận. |
| `FAULT` | Không còn camera khỏe nào được gán để xác nhận ô. |

Policy mặc định trong `OccupancyPolicy`:

- Xác nhận `EMPTY`: 3 frame hợp lệ.
- Xác nhận `OCCUPIED`: mất tag liên tục 2 giây.
- Cửa sổ nhìn thấy: 5 frame, cần tối thiểu 3 phiếu.
- Khôi phục sau `FAULT` hoặc `OCCUPIED`: 2 frame.
- Decision margin tối thiểu: 35.
- Bằng chứng camera chỉ có hiệu lực trong 1 giây.

Hai trạng thái candidate (`EMPTY_CANDIDATE`, `OCCUPIED_CANDIDATE`) chỉ dùng nội
bộ. WebUI tiếp tục hiển thị trạng thái ổn định trước đó trong lúc chờ; MQTT mã
hóa candidate thành `UNKNOWN` để FMS không hành động quá sớm.

Quy tắc an toàn đa camera:

- Một camera khỏe thấy tag là bằng chứng dương và có thể xác nhận `EMPTY` dù
  camera khác không thấy.
- Chỉ suy ra `OCCUPIED` sau khi tất cả camera khỏe liên quan đều đã gửi frame mới
  và đều không thấy tag.
- Camera mất kết nối không bao giờ bị hiểu nhầm thành có hàng.
- Khi camera reconnect, bằng chứng thuộc kết nối cũ không được dùng cho sequence
  mới.
- Mọi camera detect mọi ID. Slot registry và ROI của view quyết định detection
  nào được phép cập nhật từng ô; `tag_ids` camera không phải bộ lọc nghiệp vụ.

`presence_timeout_s` hiện thuộc bộ chỉ mục hiện diện tương thích cũ; trạng thái
kho và MQTT production sử dụng `SlotStateEngine` cùng policy ở trên.

## Kiến trúc xử lý

```text
RTSP/webcam
  -> FFmpeg hoặc OpenCV camera source
  -> capture thread riêng từng camera
  -> bộ đệm latest-frame (không tích backlog)
  -> processing thread
  -> crop một hoặc nhiều ROI + grayscale
  -> detector C++ native nếu có, fallback pupil-apriltags
  -> đổi tọa độ ROI về tọa độ frame nguồn
  -> slot registry + camera view
  -> hợp nhất bằng chứng đa camera
  -> FSM EMPTY/OCCUPIED/UNKNOWN/FAULT
  -> trạng thái trực tiếp trên WebUI/API nội bộ + MQTT
```

Mỗi camera có ba thread độc lập:

1. `capture`: liên tục lấy frame và tự reconnect.
2. `processing`: chỉ lấy frame mới nhất để giữ latency thấp.
3. `preview`: chỉ JPEG-encode khi có browser đang xem.

`CameraMonitorManager` có supervisor riêng để đo tải toàn máy, lập kế hoạch
detector và restart worker lỗi/stale, không phụ thuộc vào việc browser có mở hay
không. Detection luôn chạy nền; preview không bật/tắt detector.

Native C++ chỉ tối ưu hot path AprilTag và giải phóng GIL trong lúc detect; phần
quản lý camera, FSM, WebUI và MQTT vẫn là Python. Có thể ép dùng backend Python
để so sánh bằng:

```powershell
$env:APRILTAG_NATIVE_DETECTOR = "0"
```

Telemetry `detector_backend` cho biết đang dùng `cpp` hay `python-ctypes`.

## Camera, ROI và hiệu năng

### Nguồn và reconnect

- RTSP ưu tiên FFmpeg; nguồn webcam/file hoặc khi thiếu FFmpeg dùng OpenCV.
- Trên Windows FFmpeg thử hardware decode phù hợp (`d3d11va`, `dxva2`, `qsv`,
  `cuda`) rồi tự fallback software.
- GPU chỉ hỗ trợ giải mã video. AprilTag detector vẫn dùng CPU.
- Mỗi camera reconnect độc lập nên một luồng lỗi không dừng các camera còn lại.

### Độ phân giải và FPS hợp lệ

Độ phân giải: `960×540`, `1280×720`, `1920×1080`, `2304×1296`, `2688×1520`,
`3840×2160`. FPS cấu hình hiện hỗ trợ `5`, `10`, `15`.

`resolution_mode = "auto"` lấy độ phân giải cao nhất/native của stream bằng
`ffprobe`. Chế độ thủ công không phóng to một stream vốn có độ phân giải thấp hơn.

### ROI

- ROI lưu theo tỷ lệ chuẩn hóa `0..1`, không phải pixel.
- Detector thực sự chạy trên ảnh sau crop.
- Có thể cấu hình nhiều ROI qua `[[cameras.rois]]`.
- Tọa độ tag được dịch về frame nguồn trước khi ghép slot và vẽ overlay.
- Một ROI có thể preview patch crop; nhiều ROI dùng full frame để overlay không
  bị lệch.
- Nút scan thực hiện một lần quét full frame để đề xuất ROI.
- ROI chồng nhau được xử lý độc lập, vì vậy phần chồng làm tăng tải detector.

### Tối ưu tự động

`performance_mode = "auto"` giữ capture/preview ở chất lượng camera và chỉ điều
chỉnh workload detector. Bộ điều khiển dựa trên tải pixel × diện tích ROI × FPS,
latency thực đo, hysteresis và cạnh tag nhỏ nhất.

- `detector_max_width`: giới hạn chiều rộng ảnh đưa vào detector, không giảm độ
  phân giải video nguồn/preview.
- `minimum_working_tag_edge_px`: ngăn tự giảm ảnh đến mức tag quá nhỏ.
- `quad_decimate`: `1.0`, `1.5`, `2.0`, `3.0`, `4.0`.
- Auto mode dành khoảng 25% logical CPU cho OS, FFmpeg và WebUI; tối đa 32 thread
  detector toàn máy và mặc định tối đa 4 thread/camera.
- `performance_mode = "manual"` dùng đúng `threads` và `quad_decimate` đã đặt.

Frozen detection mặc định tắt vì cảnh kho tĩnh là bình thường. Chỉ bật sau khi
đã đo hình ảnh thật và chọn ngưỡng phù hợp.

## Thiết lập kho và AprilTag

Mặc định hệ thống dùng `tagStandard41h12`. Một kho dùng một family; khi lưu kho,
WebUI áp family đó cho mọi camera. ID được xếp từ trái sang phải rồi từ trên
xuống dưới, phải duy nhất và nằm trong phạm vi family.

| Family | Số ID | Phạm vi ID |
| --- | ---: | ---: |
| `tag16h5` | 30 | 0–29 |
| `tag25h9` | 35 | 0–34 |
| `tag36h11` | 587 | 0–586 |
| `tagCircle21h7` | 38 | 0–37 |
| `tagCircle49h12` | 65.535 | 0–65.534 |
| `tagCustom48h12` | 42.211 | 0–42.210 |
| `tagStandard41h12` | 2.115 | 0–2.114 |
| `tagStandard52h13` | 48.714 | 0–48.713 |

WebUI giới hạn số ô chỉnh sửa ở `min(số ID family, 1000)` để trình duyệt vẫn
ổn định. Ảnh mẫu đi kèm lấy từ
[AprilRobotics/apriltag-imgs](https://github.com/AprilRobotics/apriltag-imgs),
giấy phép BSD-2-Clause.

Hai schema cấu hình kho:

- Schema v1: grid legacy; mọi camera bật được gán full-frame.
- Schema v2: `[[slots]]` và `[[slots.views]]` mô tả rõ quan hệ
  slot–camera–ROI. Registry kiểm tra trùng slot ID, vị trí, tag ID và camera view.

## WebUI và phân quyền

| Trang | Chức năng |
| --- | --- |
| `#/overview` | Tổng quan trạng thái kho, carousel/lưới camera và chế độ rộng. |
| `#/cameras` | Danh sách, trạng thái và truy cập cấu hình camera. |
| `#/camera/<id>` | RTSP, ROI, overlay, debug pixel/margin/Hamming/backend. |
| `#/warehouse` | Tên kho, family, grid và ID. |
| `#/integration` | Thiết lập MQTT. |

WebUI có tiếng Việt/Anh; theme và chế độ xem camera lưu trong browser.

### Hai lớp xác thực

- `APRILTAG_WEBUI_TOKEN`: đăng nhập WebUI và đọc trạng thái.
- `APRILTAG_CAMERA_ADMIN_TOKEN`: xem/sửa camera, debug và MQTT. Nếu không đặt,
  chương trình dùng chung token WebUI.

Session mặc định 1.800 giây, tối thiểu 60 giây, sliding expiration và chỉ lưu
trong RAM. Cookie dùng `HttpOnly`, `SameSite=Strict`; login giới hạn 5 lần sai/IP
trong 5 phút. Server tích hợp là HTTP, không có TLS và cookie không thể đặt
`Secure`; không mở trực tiếp ra Internet. Qua mạng không tin cậy phải đặt sau
VPN, SSH tunnel hoặc HTTPS reverse proxy.

`config/monitoring.toml` có thể chứa mật khẩu RTSP/MQTT nên không commit hoặc gửi
công khai. API chỉ trả nguồn camera cho camera-admin; log redaction credential.

## Cấu hình

File thật: `config/monitoring.toml`; schema đầy đủ tham khảo tại
`config/monitoring.example.toml`.

```toml
schema_version = 1

[webui]
bind = "127.0.0.1"
port = 8080
camera_stale_after_s = 5.0
camera_startup_grace_s = 10.0
camera_processing_stale_after_s = 3.0
camera_read_timeout_s = 5.0
camera_frozen_after_s = 0.0

[warehouse]
name = "Kho chinh"
family = "tagStandard41h12"
rows = 4
columns = 6
start_tag_id = 1

[[cameras]]
id = "gate-a"
label = "Cong A"
zone = "Nhap hang"
source = "rtsp://user:password@camera-ip:554/stream1"
resolution_mode = "auto"
width = 3840
height = 2160
fps = 15
enabled = true
family = "tagStandard41h12"
performance_mode = "auto"
detector_max_width = 1280
minimum_working_tag_edge_px = 14.0
minimum_decision_margin = 35.0
roi_x = 0.0
roi_y = 0.0
roi_width = 1.0
roi_height = 1.0
```

Các trạng thái camera có thể xuất hiện: `disabled`, `starting`, `online`,
`error`, `reconnecting`, `stale`, `processing_stale`, `frozen`, `stopped`.

## MQTT contract cho FMS

MQTT là đầu ra chính thức, một chiều; chương trình không nhận lệnh điều khiển từ
broker. Mỗi chu kỳ tạo một snapshot rồi publish đồng thời hai topic:

```text
warehouse/vision/{company_id}/{site_id}/{warehouse_id}/status/json
warehouse/vision/{company_id}/{site_id}/{warehouse_id}/status/bits
```

Ví dụ:

```text
warehouse/vision/aubot/ha-noi/kho-vp/status/json
warehouse/vision/aubot/ha-noi/kho-vp/status/bits
```

Subscribe mọi kho và cả hai payload:

```text
warehouse/vision/+/+/+/status/+
```

`company_id`, `site_id`, `warehouse_id` chỉ dùng chữ thường, số, `_`, `-`, tối
đa 64 ký tự. `warehouse_id` là định danh tích hợp ổn định, khác tên hiển thị kho.
Hỗ trợ MQTT 3.1.1, TLS, QoS 0/1, retain, username/password và client ID. Mật khẩu
là write-only; API chỉ trả `password_set`.

Payload JSON `WAREHOUSE_STATUS_V1`:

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
  "state_bits": "00011011",
  "states": ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"],
  "occupied_count": 1,
  "empty_count": 1,
  "unknown_count": 1,
  "fault_count": 1,
  "sequence": 125,
  "layout_version": "87b865b9cd93",
  "generated_at": "2026-08-12T10:20:30Z"
}
```

Mỗi ô chiếm đúng 2 bit theo thứ tự row-major:

| Bit | Trạng thái |
| --- | --- |
| `00` | `EMPTY` |
| `01` | `OCCUPIED` |
| `10` | `UNKNOWN` |
| `11` | `FAULT` |

Topic `/bits` chỉ chứa chuỗi `state_bits`, không separator/newline, độ dài bằng
`slot_count × 2`. Không dùng contract `occupied_bits`/`valid_bits` cũ vì dễ hiểu
nhầm `UNKNOWN` hoặc `FAULT` thành ô trống. Khuyến nghị QoS 1 và retain bật.

## API nội bộ

Các endpoint dưới đây phục vụ WebUI, đều cần session WebUI trừ login. Đây không
phải public contract cho FMS; FMS phải dùng MQTT.

GET:

- `/api/config`
- `/api/integration` — cần camera-admin
- `/api/auth/camera/status`
- `/api/status`
- `/api/v1/cameras/health`
- `/api/v1/metrics`
- `/api/v1/slots` và `/api/v1/slots/{id}`
- `/api/cameras/{id}/stream.mjpg`
- `/api/cameras/{id}/snapshot.jpg`
- `/api/cameras/{id}/debug` — cần camera-admin

POST:

- `/api/auth/login`, `/api/auth/camera/login`, `/api/auth/logout`
- `/api/config`
- `/api/integration` — cần camera-admin
- `/api/cameras/{id}/scan` — cần camera-admin

HTTP áp `no-store`, `nosniff`, `X-Frame-Options: DENY`; JSON request tối đa 1 MB.

## Kiểm thử và đóng gói

### Kiểm thử phần mềm

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
& .\.venv\Scripts\python.exe -m ruff check .
& .\.venv\Scripts\python.exe -m compileall src
& .\.venv\Scripts\python.exe -c "import tunglam_apriltag.webui"
```

Sau khi sửa JavaScript:

```powershell
Get-ChildItem src\tunglam_apriltag\web_assets\*.js | ForEach-Object {
  node --check $_.FullName
}
```

### Soak test

Server phải đang chạy:

```powershell
& .\.venv\Scripts\python.exe scripts\soak_test.py `
  --url http://127.0.0.1:8080/api/status `
  --token "<mat-khau-webui>" `
  --duration-hours 8 `
  --interval-s 30 `
  --output logs\soak.jsonl
```

Test thật phải dùng đúng camera, độ phân giải và topology mạng production.

### Build detector C++

```powershell
.\scripts\build_native_detector.ps1
```

Script cần Zig (mặc định `.tools\zig-0.16.0-clean\zig.exe`) hoặc truyền `-Zig`.

### Đóng gói portable không ZIP

```powershell
& .\.venv\Scripts\python.exe -m pip install -e ".[build]"
.\scripts\build_portable.ps1 -NoZip
```

Thư mục kết quả:

```text
dist\TungLamAprilTag-windows-x64-YYYYMMDD-HHMMSS
```

Đưa cả cấu hình local (có thể chứa credential) vào bản chuyển máy:

```powershell
.\scripts\build_portable.ps1 -IncludeLocalConfig -NoZip
```

Tùy chọn `-IncludeTagLibrary` thêm toàn bộ ảnh tag để in (hơn 159.000 file);
`-FfmpegPath` chỉ định FFmpeg. Không cần thư viện ảnh đầy đủ để WebUI vận hành.

## Xử lý sự cố

### `APRILTAG_WEBUI_TOKEN must not be empty`

Đặt biến trong đúng PowerShell đang chạy server. Trong CMD dùng `set`, không dùng
cú pháp `$env:` của PowerShell.

### Port 8080 bị chiếm hoặc có hai server

```powershell
Get-NetTCPConnection -LocalPort 8080 -State Listen |
  Select-Object LocalAddress,LocalPort,OwningProcess
Get-Process -Id <PID>
```

### Điện thoại không vào được

Kiểm tra server bind `0.0.0.0`, lấy `IPv4 Address` bằng `ipconfig`, dùng đúng
`http://IP-PC:8080`, kiểm tra cùng mạng/route và Windows Firewall.

### Ping camera được nhưng RTSP không mở

```powershell
Test-NetConnection <IP-camera> -Port 554
ffplay -rtsp_transport tcp "rtsp://user:password@IP:554/path"
```

Ping chỉ chứng minh ICMP; không chứng minh RTSP, credential, codec hoặc path đúng.

### Auto resolution không mở camera

```powershell
ffmpeg -version
ffprobe -version
```

Với camera qua VPN/WireGuard chậm, tăng `camera_read_timeout_s` sau khi đo thời
gian probe thực tế.

### FPS thấp hoặc Python dùng CPU cao

Xem `/api/v1/metrics` hoặc debug camera: `capture_fps`, `processing_fps`,
`detector_latency_ms`, `skipped_frames`, `decode_backend`, detector resolution và
cạnh tag. Ưu tiên auto mode, ROI chính xác và hardware decode. Không giảm ảnh đến
mức cạnh tag dưới `minimum_working_tag_edge_px`.

### Không thấy cột GPU tăng

AprilTag vẫn chạy CPU; GPU chỉ có thể decode video. Kiểm tra `decode_backend`,
không suy luận chỉ từ Task Manager khi tải decode nhỏ.

### Video đứng nhưng camera vẫn online

Frozen detection mặc định tắt. Chỉ bật sau khi thu mẫu cảnh kho tĩnh để tránh
báo giả.

### MQTT không gửi

Kiểm tra `enabled`, broker/port/TLS/auth, ba ID topic, firewall và thông báo lỗi
trong trang MQTT. Subscribe trực tiếp topic `/json` và `/bits` để đối chiếu.

### Portable vẫn hiện giao diện cũ

Build lại và sao chép đúng thư mục có timestamp mới; dừng process EXE cũ trước
khi thay folder.

## Cấu trúc mã nguồn

```text
src/tunglam_apriltag/
├── camera/          source, worker, reconnect, health, adaptive performance
├── detection/       family catalog và detector AprilTag
├── warehouse/       registry, hợp nhất bằng chứng và FSM trạng thái kho
├── web/             application service, HTTP, security, asset loader
├── web_assets/      HTML/CSS/JavaScript của WebUI
├── diagnostics/     pose, calibration, tracking và debug độc lập
├── app.py           CLI diagnostic
├── output.py        MQTT publisher và output contract
└── webui.py         composition root/CLI WebUI

native/              extension C++ cho detector hot path
config/              cấu hình mẫu; monitoring.toml thật bị ignore
tests/               unit, integration và architecture contract
scripts/             build native, portable, soak và công cụ tài liệu
packaging/           launcher/hướng dẫn portable
docs/                kiến trúc, hardware validation và chuẩn Word
data/, logs/         dữ liệu runtime cục bộ
build/, dist/        sản phẩm build
img/apriltag-imgs/   thư viện ảnh in tùy chọn, không commit
```

Các file lớn như `camera/manager.py`, `camera-detail.js` và `app.css` nên tiếp tục
được tách module khi mở rộng chức năng; comment không thay thế thiết kế module.

## Checklist triển khai

- [ ] Chốt IP, subnet, gateway/VPN và tuyến từ PC đến từng camera/broker.
- [ ] Test từng RTSP bằng `ffplay` qua TCP trước khi thêm vào WebUI.
- [ ] Đồng bộ thời gian Windows.
- [ ] Đặt hai token mạnh, không ghi vào repo hoặc bản phát hành công khai.
- [ ] Chỉ bind LAN khi cần và giới hạn Windows Firewall.
- [ ] Dùng VPN/HTTPS reverse proxy nếu đi qua mạng không tin cậy.
- [ ] Chọn đúng family, in đúng ID và xác minh không trùng.
- [ ] Cấu hình grid, slot view và ROI đúng vị trí vật lý.
- [ ] Đo cạnh tag, margin và Hamming ở vị trí xa/xấu nhất.
- [ ] Thử mất mạng, reboot, sai credential, frozen stream và reconnect.
- [ ] Xác nhận FMS không hiểu `UNKNOWN`/`FAULT` là `EMPTY`.
- [ ] Đối chiếu đồng thời topic `/json` và `/bits`.
- [ ] Chạy soak với đúng độ phân giải và topology production.
- [ ] Ghi baseline CPU, RAM, FPS cho số camera mục tiêu.
- [ ] Nếu chạy service, dùng Task Scheduler/NSSM và tài khoản quyền tối thiểu.
- [ ] Sao lưu cấu hình và giữ một release ổn định để rollback.

Checklist phần cứng chi tiết nằm tại [docs/hardware-validation.md](docs/hardware-validation.md),
sơ đồ ranh giới module tại [docs/architecture.md](docs/architecture.md).

## Giấy phép

Mã nguồn dự án theo [MIT License](LICENSE). Ảnh AprilTag mẫu đi kèm có nguồn và
giấy phép riêng như mô tả ở phần thiết lập kho.
