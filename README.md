# TungLamvsAprilTag 🎯

> **Hệ thống nhận diện AprilTag và ước lượng pose 3D — Python độc lập, real-time, không ROS2.**

[![Python](https://img.shields.io/badge/Python-3.9%2B-blue)](https://python.org)
[![OpenCV](https://img.shields.io/badge/OpenCV-4.8%2B-green)](https://opencv.org)
[![Tests](https://img.shields.io/badge/tests-pytest%20%2B%20ruff-brightgreen)]()
[![License](https://img.shields.io/badge/license-MIT-orange)](LICENSE)

---

## 📋 Mục lục

- [Tổng quan dự án](#-tổng-quan-dự-án)
- [AprilTag là gì?](#-apriltag-là-gì)
- [Cấu trúc toàn bộ dự án](#-cấu-trúc-toàn-bộ-dự-án)
- [Sơ đồ khối từng module](#-sơ-đồ-khối-từng-module)
- [Sơ đồ ghép nối module](#-sơ-đồ-ghép-nối-module)
- [Giải thích từng module](#-giải-thích-từng-module)
- [Pipeline xử lý](#-pipeline-xử-lý)
- [Camera IP, RTSP và FFmpeg trên Raspberry Pi](#-camera-ip-rtsp-và-ffmpeg-trên-raspberry-pi)
- [Cài đặt & Sử dụng](#-cài-đặt--sử-dụng)
- [Cấu hình](#-cấu-hình)
- [Thuật ngữ](#-thuật-ngữ)
- [Phát triển](#-phát-triển)
- [License](#-license)

---

## 📖 Tổng quan dự án

**TungLamvsAprilTag** là ứng dụng Python cho phép **máy tính nhìn thấy và hiểu được vị trí của các mã AprilTag trong không gian 3D** thông qua webcam thông thường.

### Bài toán đặt ra

Làm thế nào để robot biết được **nó đang ở đâu** và **vật thể ở vị trí nào** trong không gian? Câu trả lời: dùng camera + AprilTag — dán mã AprilTag lên vật thể, camera đọc mã và tính toán vị trí.

### Giải pháp

Pipeline hoàn chỉnh từ **ảnh thô từ camera** → **phát hiện tag** → **tính vị trí 3D** → **hiển thị kết quả**:

```text
Camera ──► Ảnh thô (BGR)
  └──► Chuyển ảnh xám (Grayscale)
       └──► AprilTag Detector → 4 góc tag + ID
            └──► solvePnP → x, y, z (mét) + Roll, Pitch, Yaw (độ)
                 └──► Lọc nhiễu (EMA)
                      └──► State machine (SEARCHING / TRACKING / LOST)
                           └──► Vẽ 3D axes + bảng thông số lên ảnh
                                └──► Hiển thị qua cửa sổ OpenCV
```

### Tính năng chính

| Tính năng | Mô tả | Module | Trạng thái |
|---|---|---|---|
| 🔍 **Detect AprilTag** | Phát hiện tag, đọc ID, 4 góc, chất lượng | `detection/` | ✅ |
| 📐 **Pose 3D** | Tính x, y, z (mét) và roll, pitch, yaw (độ) | `geometry/pose_estimator.py` | ✅ |
| 🎯 **3D Axes** | Vẽ 3 trục toạ độ X(đỏ), Y(xanh), Z(xanh dương) | `visualization/overlay.py` | ✅ |
| 📊 **Bảng HUD** | Hiển thị FPS, latency, bảng toạ độ 6 thông số màu | `visualization/overlay.py` | ✅ |
| 🔄 **Tracking** | State machine SEARCHING → TRACKING → LOST | `tracking/tag_tracker.py` | ✅ |
| 📏 **Calibration** | Tìm tiêu cự camera tự động chỉ với 1 tag + thước | `calibration/find_focal.py` | ✅ |
| 🌐 **TF Manager** | World-frame transform — biết camera ở đâu trong phòng | `tracking/tf_manager.py` | ✅ |
| 🧹 **Lọc nhiễu** | EMA filter làm mượt pose, loại bỏ jump | `filtering/pose_filter.py` | ✅ |

### Trạng thái kỹ thuật hiện tại

Các điểm đã được gia cố để dùng ổn hơn trong pipeline robot/desktop:

- TOML được đọc qua `compat/toml.py`: Python 3.11+ dùng `tomllib`, Python 3.9/3.10 dùng `tomli`.
- Calibration được chọn sau khi camera đã `open()` và biết resolution thực tế, tránh dùng nhầm intrinsic khi webcam không trả đúng kích thước config.
- Rotation filter dùng quaternion SLERP rồi chuyển lại rotation matrix, không còn cộng trực tiếp ma trận xoay.
- Pipeline dùng `TagObservation` để ghép detection + raw pose + filtered pose trong cùng một object, giảm rủi ro lệch dữ liệu khi có nhiều tag.
- Tracker có target lock: khi đã bám một tag, state machine không tự nhảy sang tag khác chỉ vì margin cao hơn.
- `PoseFilterBank` quản lý filter riêng theo `(tag_id, occurrence)`, tránh pose của nhiều tag kéo nhiễu lẫn nhau.
- Camera iterator có retry cho lỗi đọc frame tạm thời trước khi dừng capture.
- Phần render/debug view đã tách sang `visualization/debug_view.py`; `app.py` giữ vai trò điều phối chính.

Giới hạn hiện tại: các kiểm tra trong repository là unit/integration test phần mềm. Chưa có hardware validation trong lần cập nhật này, nên không khẳng định kết quả với camera thật, ánh sáng thật hoặc robot thật nếu chưa chạy thực nghiệm.

---

## 📡 Camera IP, RTSP và FFmpeg trên Raspberry Pi

Phần này mô tả cấu hình đang dùng khi Raspberry Pi nhận hình từ camera IP thay vì webcam USB.

### Luồng video hiện tại

Camera đang phát luồng sau qua mạng:

```text
rtsp://user:password@camera-ip:554/stream1
```

`stream1` không phải ảnh gốc từ cảm biến. Bên trong camera, ảnh được nén thành video **H.265/HEVC** rồi mới truyền bằng giao thức RTSP qua TCP:

```text
Cảm biến camera
  -> Camera nén video H.265/HEVC
  -> RTSP stream1 qua TCP
  -> Raspberry Pi
  -> FFmpeg giải mã thành frame BGR
  -> AprilTag detector đọc ID
  -> Terminal báo ID và FPS
```

H.265 (còn có tên kỹ thuật là **HEVC**) là codec do camera/NVR đặt trong mục như `Video Settings`, `Encoding`, `Compression` hoặc `Codec`. Có thể đổi sang H.264 nếu thiết bị hỗ trợ; H.264 thường nhẹ và tương thích hơn, còn H.265 tiết kiệm băng thông hơn nhưng giải mã nặng hơn.

### Vì sao phải dùng FFmpeg?

AprilTag chỉ xử lý ma trận pixel ảnh, ví dụ BGR `2560 x 1440 x 3`. Nó không hiểu URL RTSP, gói TCP hay video H.265 đã nén. Vì vậy luôn cần một thành phần tách luồng RTSP và giải mã video trước khi detector chạy.

```text
RTSP/TCP -> tách gói RTSP -> giải mã H.265 -> frame BGR -> AprilTag
```

`cv2.VideoCapture("rtsp://...")` cũng dùng một backend video như FFmpeg ở bên trong OpenCV. Với camera này, backend FFmpeg được đóng gói trong OpenCV gặp lỗi/đứng với luồng HEVC. Vì `ffplay` chạy ổn định hơn, dự án sử dụng **FFmpeg hệ thống trên Pi** làm tiến trình con để nhận RTSP, giải mã, giới hạn FPS và gửi frame BGR cho Python qua pipe.

FFmpeg không phải là một bước trung gian dư thừa; nó là bộ chuyển đổi bắt buộc giữa video nén qua mạng và ảnh pixel mà OpenCV/AprilTag có thể xử lý.

### So sánh với webcam USB

| Khâu | Camera IP hiện tại | Webcam USB |
|---|---|---|
| Kết nối | Mạng, RTSP/TCP | Cắm trực tiếp USB |
| Dữ liệu đầu vào | Video H.265 đã nén | Frame từ driver V4L2, thường YUYV hoặc MJPEG |
| Thành phần đọc | FFmpeg hệ thống -> BGR | OpenCV `VideoCapture(index)` -> BGR |
| Tải xử lý | Giải mã video 2K, chịu thêm mạng và buffer | Thường nhẹ hơn ở cùng độ phân giải |
| Độ trễ/rủi ro | Có thể lỗi RTSP, timeout hoặc camera đóng phiên | Thường thấp hơn; rủi ro chính là cáp/driver USB |

Hai hướng giống nhau từ thời điểm đã có frame BGR: cả hai cùng đi qua ảnh xám, AprilTag detector, lọc detection và báo ID. Khác biệt nằm hoàn toàn ở đoạn lấy và giải mã video đầu vào.

### Có thể đọc thẳng mà không giải mã không?

Có, nhưng chỉ khi camera cung cấp frame chưa nén. Một số webcam USB xuất dữ liệu `YUYV`/`YUV422` qua driver V4L2:

```text
Webcam USB -> USB -> frame YUYV chưa nén -> OpenCV -> đổi màu sang BGR
```

Trong trường hợp này không có bước giải mã codec H.264/H.265; OpenCV chỉ đổi định dạng màu YUYV sang BGR để detector sử dụng. Tuy nhiên cảm biến camera vẫn có xử lý nội bộ như demosaic và cân bằng trắng.

Với camera IP đang dùng, không thể bỏ decoder vì `stream1` đã là H.265 trước khi rời camera:

```text
Camera IP -> H.265 đã nén -> RTSP/TCP -> Pi
```

Muốn AprilTag đọc được, H.265 bắt buộc phải được giải mã thành pixel bằng FFmpeg hoặc một decoder tương đương. Gọi `cv2.VideoCapture("rtsp://...")` không loại bỏ bước đó; OpenCV chỉ dùng decoder nằm bên trong nó.

Một số camera công nghiệp GigE Vision hoặc USB3 Vision có thể xuất raw image qua mạng/USB. Đổi lại, băng thông rất lớn: ảnh `2560x1440`, YUYV, `15 FPS` cần khoảng `110 MB/s` (gần 1 Gbps). Vì vậy camera IP RTSP thông thường gần như luôn nén H.264/H.265 trước khi truyền.

### Cấu hình chạy headless trên Pi

`config/pi_rtsp_display.toml` được dùng cho camera IP. Cấu hình vận hành hiện tại ưu tiên độ chi tiết cho tag ở xa và giảm tải Pi:

```toml
[camera]
source = "rtsp://user:password@camera-ip:554/stream1"
width = 2560
height = 1440
fps = 2

[display]
enabled = false

[console]
report_ids = true
```

FFmpeg giữ frame `2560x1440`, nhưng chỉ chuyển tối đa 2 frame mỗi giây vào pipeline. Không mở cửa sổ OpenCV; terminal chỉ báo khi danh sách ID thay đổi, ví dụ:

```text
AprilTag IDs: 4 | FPS 2.0
AprilTag IDs: none | FPS 2.0
```

Chạy trên Pi:

```bash
cd ~/TLAT_run2
source .venv/bin/activate
python -m tunglam_apriltag --config config/pi_rtsp_display.toml
```

### Lưu ý khi đọc tag ở xa

Tag `50 x 50 cm` ở khoảng cách 10 m chỉ chiếm một phần nhỏ ảnh. Độ phân giải đầu vào và góc nhìn/lens quan trọng hơn FPS. Dùng ảnh 2K giúp tag có nhiều pixel hơn; giảm FPS xuống 2 Hz giúp Pi có thời gian giải mã và nhận diện. `quad_decimate = 2.0` vẫn giảm ảnh nội bộ trước khi detect để giữ tải xử lý ở mức phù hợp.

---

## 🖥️ WebUI giám sát nhiều camera

Ngoài cửa sổ OpenCV trên desktop, dự án có WebUI để vận hành hệ thống nhiều
camera trên Raspberry Pi hoặc máy chủ nội bộ. Mỗi camera chạy pipeline độc lập,
áp dụng chính sách ID tag riêng và ghi audit event vào SQLite: camera nào, khu
vực nào, thấy ID nào, lúc nào và với decision margin bao nhiêu. Có thể thêm,
sửa, xóa camera và gán danh sách ID trực tiếp trên giao diện.

Tạo cấu hình riêng (không commit nếu URL RTSP chứa mật khẩu):

```bash
cp config/monitoring.example.toml config/monitoring.toml
export APRILTAG_WEBUI_TOKEN="mot-ma-truy-cap-dai-va-rieng"
export APRILTAG_CAMERA_ADMIN_TOKEN="ma-quan-tri-camera-rieng"
tunglam-apriltag-webui --config config/monitoring.toml --database data/warehouse.db
```

Trên Windows PowerShell, thay hai lệnh đầu bằng:

```powershell
Copy-Item config/monitoring.example.toml config/monitoring.toml
$env:APRILTAG_WEBUI_TOKEN = "mot-ma-truy-cap-dai-va-rieng"
$env:APRILTAG_CAMERA_ADMIN_TOKEN = "ma-quan-tri-camera-rieng"
tunglam-apriltag-webui --config config/monitoring.toml --database data/warehouse.db
```

Mặc định WebUI chỉ nghe tại `127.0.0.1:8080`; mở `http://127.0.0.1:8080`
và đăng nhập bằng token. Khi cần truy cập từ LAN, đặt `bind = "0.0.0.0"`
trong `[webui]` và chỉ dùng mạng tin cậy hoặc reverse proxy HTTPS.
Mục Quản lý camera yêu cầu đăng nhập quản trị riêng bằng
`APRILTAG_CAMERA_ADMIN_TOKEN`. Nếu biến này chưa được đặt, hệ thống dùng lại
`APRILTAG_WEBUI_TOKEN` để tương thích với cấu hình cũ.

Trong từng `[[cameras]]`, `tag_ids = [0, 4, 12]` nghĩa là camera đó chỉ quan
sát các mã 0, 4 và 12. `tag_ids = []` hiển thị mọi mã phát hiện được.

---

## 🤖 AprilTag là gì?

### Khái niệm

AprilTag là mã ma trận 2D (giống QR code) do Đại học Michigan phát triển, chuyên cho robot và thị giác máy tính.

**So sánh với QR Code:**

```
┌─────────────────────┬──────────────────────┬──────────────────────┐
│   Tiêu chí          │   AprilTag           │   QR Code            │
├─────────────────────┼──────────────────────┼──────────────────────┤
│ Dữ liệu             │ ID số (0-2047)       │ URL, text, ...       │
│ Khoảng cách đọc     │ Xa hơn (tối ưu)      │ Gần hơn              │
│ Tốc độ detect       │ Nhanh (20-30 FPS)    │ Chậm hơn             │
│ Pose 3D             │ Có sẵn               │ Không                │
│ Sửa lỗi             │ Reed-Solomon         │ Reed-Solomon         │
│ Ứng dụng chính      │ Robot, drone         │ Người dùng, payment  │
└─────────────────────┴──────────────────────┴──────────────────────┘
```

### Cấu tạo mã

```
┌────────────────────────────────┐
│  ████████████████████████████  │  ← Viền đen ngoài (giúp detect)
│  ██                        ██  │  ← Viền trắng
│  ██   ┌───┬───┬───┬───┐    ██  │
│  ██   │ 0 │ 1 │ 2 │ 3 │    ██  │  ← Mã 10×10 module
│  ██   ├───┼───┼───┼───┤    ██  │    chứa ID + mã sửa lỗi
│  ██   │ 4 │ 5 │ 6 │ 7 │    ██  │    (Reed-Solomon)
│  ██   ├───┼───┼───┼───┤    ██  │
│  ██   │...│   │   │   │    ██  │
│  ██   └───┴───┴───┴───┘    ██  │
│  ██                        ██  │
│  ████████████████████████████  │
└────────────────────────────────┘
```

### Họ tag (family)

Dự án dùng **tag36h11** — phổ biến nhất:
- `tag36`: 36 bit dữ liệu → 2048 ID khác nhau
- `h11`: Sửa được 11 lỗi bit → chịu nhiễu tốt
- Kích thước module: 10×10

### Ứng dụng thực tế

```text
Ví dụ: Robot tự hành trong nhà máy

1. Dán tag ID 1 lên bàn máy (x=0.5m, y=0.3m, z=0m)
2. Dán tag ID 2 lên giá đỡ (x=1.2m, y=0m, z=0.5m)
3. Camera trên robot thấy tag ID 1 → pose (x=0.1m, y=0.05m, z=0.8m, roll=2°, pitch=-1°, yaw=45°)
4. TF manager: T_world_camera = T_world_tag1 @ inv(T_camera_tag1)
5. Robot biết nó đang ở đâu trong nhà máy!
```

---

## 🏗️ Cấu trúc toàn bộ dự án

```
TungLamvsAprilTag/                          # ⬅ THƯ MỤC GỐC
│
├── pyproject.toml                          # Cấu hình Python package
│   - Tên, version, dependencies
│   - Cấu hình ruff (linter) + pytest
│   - Entry point CLI (tunglam-apriltag)
│
├── .gitignore                              # File git bỏ qua
│
├── config/                                 # ⬅ THƯ MỤC CẤU HÌNH
│   ├── default.toml                        # Config mặc định cho app
│   ├── config.local.toml                   # Config cá nhân (bạn sửa)
│   ├── camera.example.toml                 # Mẫu cấu hình camera
│   ├── tags.demo.toml                      # Demo TF cho tag ID 0-3
│   └── tags.local.example.toml              # Mẫu TF để bạn tự tạo
│
├── calibration/                            # ⬅ THƯ MỤC CALIBRATION
│   └── my_camera.toml                      # Thông số camera của bạn (fx=752, fy=752)
│
├── src/tunglam_apriltag/                   # ⬅ THƯ MỤC SOURCE CODE CHÍNH
│   ├── __init__.py                         # Khai báo package + version
│   ├── __main__.py                         # Entry point (python -m)
│   ├── app.py                              # Pipeline chính (orchestrator)
│   ├── config.py                           # Load/parse file TOML
│   ├── models.py                           # Data contracts (kiểu dữ liệu)
│   │
│   ├── camera/                             # 📷 MODULE CAMERA
│   │   ├── __init__.py
│   │   ├── base.py                         # Giao diện abstract (interface)
│   │   └── opencv_camera.py                # Implementation OpenCV
│   │
│   ├── detection/                          # 🔍 MODULE PHÁT HIỆN
│   │   ├── __init__.py
│   │   └── apriltag_detector.py            # wrapper pupil-apriltags
│   │
│   ├── geometry/                           # 📐 MODULE TÍNH TOÁN 3D
│   │   ├── __init__.py
│   │   ├── calibration.py                  # Load/validate intrinsic camera
│   │   ├── pose_estimator.py               # solvePnP → xyz + rpy
│   │   └── transforms.py                   # Rotation matrix, Euler, Rodrigues
│   │
│   ├── filtering/                          # 🧹 MODULE LỌC NHIỄU
│   │   ├── __init__.py
│   │   └── pose_filter.py                  # EMA filter
│   │
│   ├── tracking/                           # 🔄 MODULE THEO DÕI
│   │   ├── __init__.py
│   │   ├── tag_tracker.py                  # State machine
│   │   └── tf_manager.py                   # World-frame transform
│   │
│   ├── visualization/                      # 🎨 MODULE HIỂN THỊ
│   │   ├── __init__.py
│   │   └── overlay.py                      # Vẽ HUD + 3D axes
│   │
│   ├── calibration/                        # 📏 CÔNG CỤ CALIBRATION
│   │   ├── __init__.py
│   │   ├── calibrate.py                    # Chessboard calibration
│   │   └── find_focal.py                   # Focal finder (1 tag)
│   │
│   └── communication/                      # 📡 (Dành cho Phase 5)
│       └── __init__.py
│
└── tests/                                  # ⬅ THƯ MỤC TEST
    ├── test_smoke.py                       # CLI + config (11 tests)
    ├── test_detection.py                   # Detector + FPS (8 tests)
    ├── test_fixture_detection.py           # Ảnh thật (4 tests)
    ├── test_overlay.py                     # Overlay (4 tests)
    ├── test_pose.py                        # Transforms + pose (10 tests)
    ├── test_tracking.py                    # State machine + filter (10 tests)
    ├── test_calibration.py                 # Calibration profile (14 tests)
    └── fixtures/                           # Ảnh test
        ├── .gitkeep
        └── 33369213973_9d9bb4cc96_c.jpg    # Chứa 9 tag ID 0
```

---

## 📐 Sơ đồ khối từng module

### Module Camera (`camera/`)

```text
┌────────────────────────────────────────────┐
│              CameraSource                  │ ← Interface (abstract class)
│  ┌─────────────────────────────────────┐   │
│  │         open()                      │   │ ← Mở camera
│  │         read() → (frame, timestamp) │   │ ← Đọc frame
│  │         release()                   │   │ ← Đóng camera
│  └─────────────────────────────────────┘   │
│             ▲                              │
│             │ kế thừa (implements)         │
│  ┌─────────────────────────────────────┐   │
│  │          OpencvCamera               │   │ ← Implementation thật
│  │  - cv2.VideoCapture(index)          │   │
│  │  - set resolution, FPS              │   │
│  │  - time.monotonic() timestamp       │   │
│  │  - context manager (with)           │   │
│  └─────────────────────────────────────┘   │
└────────────────────────────────────────────┘
```

**Tại sao có interface?** Để dễ dàng thay đổi loại camera (webcam, RealSense, camera IP) mà không sửa code ở module khác.

---

### Module Detection (`detection/`)

```text
┌──────────────────────────────────────────────┐
│           AprilTagDetector                   │
│                                              │
│  FramePacket (BGR ảnh + timestamp)           │
│         │                                    │
│         ▼                                    │
│  _to_grayscale(): BGR → Grayscale            │
│         │                                    │
│         ▼                                    │
│  pupil_apriltags.Detector.detect()           │
│         │                                    │
│         ▼                                    │
│  Duyệt kết quả, lọc margin < threshold       │
│         │                                    │
│         ▼                                    │
│  list[TagDetection]                          │
│  (ID, 4 góc, tâm, margin, timestamp)         │
└──────────────────────────────────────────────┘
```

**Tại sao tách riêng?** AprilTag detection là module độc lập — có thể thay thế bằng thư viện khác mà không ảnh hưởng phần còn lại.

---

### Module Geometry (`geometry/`) — Trái tim tính toán 3D

```text
┌──────────────────────────────────────────────┐
│   calibration.py                             │
│  ┌────────────────────────────────────────┐  │
│  │  IntrinsicProfile                      │  │
│  │  - width, height                       │  │
│  │  - camera_matrix (3×3): fx, fy, cx, cy │  │
│  │  - dist_coeffs (1×5): k1,k2,p1,p2,k3   │  │
│  │  - reprojection_error                  │  │
│  └────────────────────────────────────────┘  │
│                                              │
│   pose_estimator.py                          │
│  ┌───────────────────────────────────────┐   │
│  │  solvePnP(                            │   │
│  │    object_points,   ← 4 điểm 3D biết trước│
│  │    image_points,    ← 4 góc trong ảnh │   │
│  │    camera_matrix,   ← từ calibration  │   │
│  │    dist_coeffs      ← từ calibration  │   │
│  │  ) → rvec, tvec                       │   │
│  │    → rvec_to_rotation_matrix(rvec) → R│   │
│  │    → TagPose(R, t)                    │   │
│  └───────────────────────────────────────┘   │
│                                              │
│   transforms.py                              │
│  ┌───────────────────────────────────────┐   │
│  │  is_valid_rotation_matrix(): SO(3)?   │   │
│  │  rvec_to_rotation_matrix(): Rodrigues │   │
│  │  rotation_matrix_to_euler(): → r,p,y  │   │
│  │  compose_transform(): → 4×4 matrix    │   │
│  └───────────────────────────────────────┘   │
└──────────────────────────────────────────────┘
```

**Tại sao tách geometry/ thành 3 file?**
- `calibration.py`: Quản lý intrinsic — dữ liệu đầu vào
- `pose_estimator.py`: Thuật toán solvePnP — xử lý chính
- `transforms.py`: Các phép biến đổi — dùng chung

---

### Module Filtering (`filtering/`)

```text
┌─────────────────────────────────────┐
│           PoseFilter                │
│                                     │
│  TagPose (nhiễu)                    │
│         │                           │
│         ▼                           │
│  Công thức EMA:                     │
│  filtered = α × cũ + (1-α) × mới    │
│  α = 0.5 (mặc định)                 │
│         │                           │
│         ▼                           │
│  TagPose (đã lọc, mượt hơn)         │
└─────────────────────────────────────┘
```

**Tại sao cần filter?** solvePnP bị nhiễo ±1-3cm mỗi frame. EMA làm mượt, giảm jitter.

---

### Module Tracking (`tracking/`)

```text
┌──────────────────────────────────────────────┐
│   tag_tracker.py                             │
│  ┌───────────────────────────────────────┐   │
│  │  State machine:                       │   │
│  │                                       │   │
│  │  SEARCHING ──(thấy tag)──→ TRACKING   │   │
│  │      ↑                                │   │
│  │      │        (mất tag > timeout)     │   │
│  │      └─────────────── LOST            │   │
│  │                                       │   │
│  │  - Pose jump outlier rejection        │   │
│  │  - age_s: thời gian mất tag           │   │
│  └───────────────────────────────────────┘   │
│                                              │
│   tf_manager.py                              │
│  ┌───────────────────────────────────────┐   │
│  │  T_world_camera =                     │   │
│  │    T_world_tag @ inv(T_camera_tag)    │   │
│  │                                       │   │
│  │  - register_tag(id, x, y, z, rpy)     │   │
│  │  - compute_camera_in_world(pose)      │   │
│  └───────────────────────────────────────┘   │
└──────────────────────────────────────────────┘
```

**Tại sao tách tracker và TF riêng?** Tracker quản lý trạng thái tức thời. TF quản lý vị trí cố định — 2 vấn đề khác nhau.

---

### Module Visualization (`visualization/`)

```text
┌──────────────────────────────────────────────┐
│             draw_detections()                │
│                                              │
│  Foreach detection:                          │
│  ├── _draw_tag_outline() → khung xanh + góc  │
│  ├── _draw_tag_center() → dấu cộng           │
│  ├── _draw_tag_label() → ID + margin         │
│  └── _draw_3d_axes() → 3 mũi tên X(đỏ)       │
│                         Y(xanh) Z(xanh dương)│
│                                              │
│  _draw_hud():                                │
│  ├── FPS                                     │
│  ├── Latency (ms)                            │
│  └── Bảng ID | X | Y | Z | Roll | Pitch | Yaw│
│      (mỗi cột một màu)                       │
└──────────────────────────────────────────────┘
```

**Tại sao không dùng thư viện GUI khác?** OpenCV drawing đủ nhanh và đơn giản. Không cần thêm dependency.

---

## 🔗 Sơ đồ ghép nối module

### Dependency graph

```text
                     ┌──────────┐
                     │  models  │ ← Data contracts (dùng chung)
                     └────┬─────┘
                          │
        ┌─────────────────┼──────────────────┐
        │                 │                  │
        ▼                 ▼                  ▼
   ┌────────┐      ┌──────────┐      ┌──────────────┐
   │ config │      │  camera  │      │  detection   │
   │ (TOML) │      │ (base)   │      │ (apriltag_)  │
   └───┬────┘      └────┬─────┘      └───────┬──────┘
       │                │                    │
       └──────┐         │                    │
              ▼         ▼                    │
         ┌──────────────────────┐            │
         │       app.py         │────────────┘
         │ (capture loop)       │
         └──┬──────┬──────┬─────┘
            │      │      │
     ┌──────┘      │      └──────────┐
     ▼             ▼                 ▼
┌──────────┐ ┌──────────┐ ┌────────────────┐
│ geometry │ │filtering │ │   tracking     │
│(calib +  │ │ (EMA)    │ │(state machine  │
│ pose +   │ │          │ │ + TF manager)  │
│transforms)││          │ │                │
└─────┬────┘ └──────────┘ └────────┬───────┘
      │                            │
      └──────────────┬─────────────┘
                     ▼
              ┌──────────────┐
              │visualization │
              │  (overlay)   │
              └──────────────┘
```

### Luồng dữ liệu

```text
Camera(OpencvCamera)
  │ frame (H×W×3 BGR) + timestamp
  ▼
AprilTagDetector
  │ list[TagDetection] (ID, 4 góc, margin)
  ▼
PoseEstimator (solvePnP)
  │ list[TagPose] (x, y, z, R)
  ▼
PoseFilter (EMA)
  │ list[TagPose] (đã lọc)
  ▼
TagTracker (state machine)
  │ TrackingResult (state, detection, pose, age)
  ▼
Overlay.draw_detections()
  │ frame + axes + HUD
  ▼
cv2.imshow()
```

### Quy tắc ghép nối (quan trọng)

```text
Module        Được gọi bởi    Gọi module nào
─────────────────────────────────────────────────────
config        app              (không gọi module nào)
models        (tất cả)         (không gọi module nào)
camera        app              (không gọi module nào)
detection     app              models
geometry      app              models
filtering     app              models
tracking      app              models, geometry
visualization app              models, geometry
```

**Cấm:** ❌ Detector gọi visualization. ❌ Camera gọi detector. ❌ UI gọi logic robot.

---

## 🧠 Giải thích từng module

### `models.py` — Data contracts

**Lý do tồn tại:** Toàn bộ dữ liệu trong pipeline cần một khuôn mẫu chuẩn. Nếu mỗi module tự định nghĩa kiểu riêng, sẽ có lỗi giao tiếp giữa các module.

```python
FramePacket   # Gói frame từ camera (ảnh + timestamp)
TagDetection  # Một tag phát hiện được (ID, 4 góc, margin)
TagPose       # Vị trí 3D (x,y,z + rotation matrix + timestamp)
TrackingResult# Kết quả state machine (SEARCHING/TRACKING/LOST)
```

**Công nghệ:** `@dataclass(frozen=True)` — không cho sửa sau khi tạo → tránh lỗi.

---

### `config.py` — Config loader

**Lý do tồn tại:** Cấm hard-code bất kỳ thông số nào. Tất cả thông số (camera index, tag size, calibration path) phải qua file TOML.

```python
load_config("config/config.local.toml") → AppConfig
make_default_config() → string TOML mặc định
```

---

### `camera/base.py` — Camera interface

**Lý do tồn tại:** Định nghĩa "hợp đồng" cho mọi loại camera — phải có `open()`, `read()`, `release()`. Nhờ đó, `app.py` không cần biết camera là webcam hay IP camera.

```python
class CameraSource(abc.ABC):
    @abc.abstractmethod
    def open(self) -> None: ...
    @abc.abstractmethod
    def read(self) -> tuple: ...
    @abc.abstractmethod
    def release(self) -> None: ...
```

---

### `camera/opencv_camera.py` — Webcam thật

**Lý do tồn tại:** Implementation cụ thể cho webcam qua OpenCV. Kế thừa `CameraSource`.

```python
class OpencvCamera(CameraSource):
    # cv2.VideoCapture(index)
    # cap.set(cv2.CAP_PROP_FRAME_WIDTH, ...)
    # time.monotonic() → timestamp
    # with camera: → tự động open/release
```

---

### `detection/apriltag_detector.py` — Phát hiện AprilTag

**Lý do tồn tại:** Cầu nối giữa app và thư viện C `pupil-apriltags`. Chuyển BGR→grayscale, gọi detect, lọc margin.

**Tham số quan trọng:**
- `quad_decimate`: Giảm ảnh trước detect (2.0 = nhanh gấp 2×)
- `minimum_decision_margin`: Ngưỡng chất lượng (35 = khuyến cáo)
- `refine_edges`: Tinh chỉnh cạnh (false = nhanh hơn)

---

### `geometry/calibration.py` — Intrinsic camera

**Lý do tồn tại:** Camera cần được "hiệu chỉnh" trước khi dùng cho pose 3D. File này quản lý thông số intrinsic.

```yaml
IntrinsicProfile:
  - camera_matrix: [[fx, 0, cx], [0, fy, cy], [0, 0, 1]]
  - dist_coeffs: [k1, k2, p1, p2, k3]
  - reprojection_error: RMS (pixel)
```

---

### `geometry/pose_estimator.py` — solvePnP

**Lý do tồn tại:** Đây là module chuyển từ **hình ảnh 2D** sang **tọa độ 3D thật**. AprilTag detector chỉ nói được tag nằm ở đâu trên ảnh pixel; `PoseEstimator` mới là nơi tính được tag đang cách camera bao nhiêu mét và đang xoay như thế nào.

Nói ngắn gọn:

```text
AprilTag detector:
  "Tôi thấy 4 góc tag ở pixel này"

PoseEstimator + solvePnP:
  "Từ 4 góc pixel đó, tag đang ở x/y/z mét so với camera"
```

#### Bài toán hình học

```text
Tag ngoài đời là một hình vuông có kích thước biết trước.
Camera nhìn thấy hình vuông đó bị biến dạng phối cảnh trên ảnh.
Từ biến dạng phối cảnh đó, ta suy ra vị trí và hướng của tag trong không gian.
```

Ví dụ tag thật rộng `s = 0.05 m`. Vì gốc tọa độ tag đặt ở tâm tag, 4 góc thật của tag là:

```text
Góc 0: (-s/2, -s/2, 0) = (-0.025, -0.025, 0)
Góc 1: ( s/2, -s/2, 0) = ( 0.025, -0.025, 0)
Góc 2: ( s/2,  s/2, 0) = ( 0.025,  0.025, 0)
Góc 3: (-s/2,  s/2, 0) = (-0.025,  0.025, 0)
```

Đây là `object_points`: 4 điểm 3D đã biết trước trong hệ tọa độ của tag.

AprilTag detector trả về 4 góc trên ảnh:

```text
Góc 0: (u0, v0) pixel
Góc 1: (u1, v1) pixel
Góc 2: (u2, v2) pixel
Góc 3: (u3, v3) pixel
```

Đây là `image_points`: 4 điểm 2D đo được trên ảnh.

`solvePnP` nhận hai nhóm điểm này và tìm phép biến đổi 3D sao cho:

```text
điểm 3D của tag → chiếu qua camera → khớp với điểm 2D trên ảnh
```

#### Công thức chiếu camera

Mô hình camera pinhole:

```text
s * [u, v, 1]^T = K * [R | t] * [X, Y, Z, 1]^T
```

Trong đó:

```text
[X, Y, Z]  = điểm 3D trong hệ tọa độ tag
[u, v]     = điểm 2D trên ảnh, đơn vị pixel
K          = camera matrix, chứa fx, fy, cx, cy
R          = rotation matrix, hướng xoay của tag so với camera
t          = translation vector, vị trí tag so với camera
s          = hệ số tỉ lệ phối cảnh
```

`solvePnP` làm nhiệm vụ tìm `R` và `t`.

#### Đầu vào của `PoseEstimator`

```text
1. detection.corners_px
   4 góc tag trong ảnh, đơn vị pixel.

2. tag_size_m
   Kích thước thật của cạnh tag, đơn vị mét.
   Sai tag_size_m thì x/y/z cũng sai theo cùng tỉ lệ.

3. camera_matrix
   Ma trận intrinsic:
     [[fx, 0,  cx],
      [0,  fy, cy],
      [0,  0,  1 ]]

4. dist_coeffs
   Hệ số méo lens:
     [k1, k2, p1, p2, k3]
```

#### Đầu ra của OpenCV `solvePnP`

OpenCV trả về:

```text
rvec = rotation vector
tvec = translation vector
```

`tvec` dễ hiểu nhất:

```text
tvec = [x, y, z]
```

Ý nghĩa trong hệ tọa độ camera:

```text
x > 0  → tag nằm lệch sang phải camera
y > 0  → tag nằm xuống dưới ảnh
z > 0  → tag nằm phía trước camera
```

Ví dụ:

```text
tvec = [0.04, -0.02, 0.65]
```

Nghĩa là:

```text
tag lệch phải 4 cm
tag cao hơn tâm ảnh 2 cm
tag cách camera 65 cm
```

`rvec` khó đọc trực tiếp hơn. Nó là Rodrigues vector:

```text
hướng vector  = trục xoay
độ dài vector = góc xoay, đơn vị radian
```

Project không dùng `rvec` trực tiếp để hiển thị, mà chuyển:

```text
rvec → rotation_matrix → roll/pitch/yaw
```

#### Vì sao phải kiểm tra pose?

Không phải kết quả nào từ `solvePnP` cũng đáng tin. Project kiểm tra:

```text
z > 0
  Tag phải nằm trước camera.
  Nếu z <= 0 thì nghiệm hình học không hợp lý.

t không chứa NaN/Inf
  Nếu có NaN/Inf thì phép tính đã lỗi.

R thuộc SO(3)
  Rotation matrix phải là ma trận xoay hợp lệ.
```

Nếu không hợp lệ, `estimate()` trả `None` để các bước sau không dùng dữ liệu sai.

#### Những lỗi thường gặp ở bước solvePnP

```text
1. Sai tag_size_m
   Nếu tag thật 5 cm nhưng config để 10 cm, khoảng cách z sẽ sai khoảng 2 lần.

2. Sai calibration
   fx/fy/cx/cy sai làm x/y/z và góc xoay lệch.

3. Thứ tự 4 góc không khớp
   object_points và corners_px phải cùng thứ tự góc.

4. Tag quá nghiêng hoặc quá nhỏ
   4 góc pixel bị nhiễu, solvePnP sẽ rung.

5. Tag in bị cong, phản chiếu, mờ
   Detector vẫn thấy ID nhưng góc không chính xác, pose sẽ sai.
```

---

### `geometry/transforms.py` — Biến đổi hình học

**Lý do tồn tại:** `solvePnP` trả về `rvec` và `tvec`, nhưng các phần khác của project cần nhiều dạng biểu diễn khác nhau:

```text
rvec              → dạng OpenCV trả về
rotation matrix   → dạng chuẩn để tính toán hình học
roll/pitch/yaw    → dạng dễ đọc cho người dùng
4x4 transform     → dạng dùng cho TF/world frame
```

`transforms.py` là module chuyển đổi giữa các dạng này.

#### 1. Kiểm tra rotation matrix có hợp lệ không

Một rotation matrix hợp lệ thuộc nhóm toán học gọi là `SO(3)`.

Một ma trận `R` thuộc `SO(3)` nếu:

```text
R có shape 3x3
R.T @ R ≈ I
det(R) ≈ +1
không chứa NaN/Inf
```

Ý nghĩa:

```text
R.T @ R ≈ I
  Các trục sau khi xoay vẫn vuông góc với nhau.

det(R) ≈ +1
  Phép biến đổi là xoay thật, không bị lật gương hoặc co giãn.
```

Ví dụ rotation matrix hợp lệ:

```text
[[1, 0, 0],
 [0, 1, 0],
 [0, 0, 1]]
```

Đây là ma trận đơn vị, nghĩa là không xoay.

Ví dụ không hợp lệ:

```text
[[1, 0.2, 0],
 [0, 1.0, 0],
 [0, 0.0, 1]]
```

Vì các trục không còn vuông góc hoàn toàn.

#### 2. Rodrigues vector → rotation matrix

OpenCV `solvePnP` trả về `rvec` vì Rodrigues vector gọn hơn rotation matrix.

```text
rvec = [rx, ry, rz]
```

Ý nghĩa:

```text
theta = ||rvec||        # góc xoay, radian
axis  = rvec / theta    # trục xoay
```

Nhưng để tính toán tiếp, project chuyển sang ma trận 3x3:

```python
R, _ = cv2.Rodrigues(rvec)
```

Sau khi chuyển:

```text
rvec shape: (3, 1)
R shape:    (3, 3)
```

Rotation matrix dễ dùng hơn cho:

```text
kiểm tra SO(3)
đổi sang Euler angles
tạo transform 4x4
chiếu trục XYZ lên ảnh
```

#### 3. Rotation matrix → Roll, Pitch, Yaw

Người dùng không muốn đọc ma trận 3x3. Người dùng thường muốn biết:

```text
Roll  = nghiêng quanh trục X
Pitch = cúi/ngửa quanh trục Y
Yaw   = quay trái/phải quanh trục Z
```

Project dùng quy ước:

```text
R = Rz(yaw) @ Ry(pitch) @ Rx(roll)
```

Hàm:

```python
rotation_matrix_to_euler(R)
```

trả về:

```text
(roll, pitch, yaw)
```

Lưu ý quan trọng:

```text
Hàm trả về radian.
Khi hiển thị lên HUD thì đổi sang độ bằng np.degrees().
```

Ví dụ:

```text
yaw = 1.5708 rad ≈ 90 độ
```

#### 4. Gimbal lock

Euler angles dễ đọc nhưng có nhược điểm: gimbal lock.

Trong code:

```python
sy = sqrt(R[0,0]^2 + R[1,0]^2)
singular = sy < 1e-6
```

Khi `singular = True`, nghĩa là pitch gần ±90°. Lúc đó roll và yaw bị phụ thuộc nhau, không tách rõ được nữa.

Project xử lý bằng cách:

```text
yaw = 0
roll tính theo công thức riêng
pitch vẫn tính được
```

Điều này không làm mất rotation matrix gốc. Nó chỉ ảnh hưởng cách diễn giải bằng Euler angles.

#### 5. Rotation + translation → homogeneous transform 4x4

Khi cần ghép nhiều hệ tọa độ, dùng ma trận 4x4:

```text
T = [[R00, R01, R02, x],
     [R10, R11, R12, y],
     [R20, R21, R22, z],
     [0,   0,   0,   1]]
```

Trong đó:

```text
R = rotation matrix 3x3
t = [x, y, z]
```

Hàm:

```python
compose_transform(R, t)
```

tạo ra ma trận này.

Ma trận 4x4 dùng để:

```text
biểu diễn T_camera_tag
biểu diễn T_world_tag
tính T_world_camera
ghép nhiều phép xoay/tịnh tiến bằng phép nhân ma trận
```

Ví dụ trong TF manager:

```text
T_world_camera = T_world_tag @ inv(T_camera_tag)
```

#### Tóm tắt vai trò của từng dạng

| Dạng | Kích thước | Ai dùng | Dễ đọc không | Dùng để làm gì |
|---|---:|---|---|---|
| `rvec` | 3 | OpenCV | Khó | Kết quả gọn từ `solvePnP` |
| `tvec` | 3 | OpenCV/project | Dễ | Vị trí x/y/z |
| `rotation_matrix` | 3x3 | Project | Trung bình | Tính toán hình học chuẩn |
| Euler `roll/pitch/yaw` | 3 | Người dùng/HUD | Dễ | Hiển thị hướng xoay |
| Homogeneous `T` | 4x4 | TF/world frame | Khó | Ghép nhiều hệ tọa độ |

---

### `filtering/pose_filter.py` — EMA filter

**Lý do tồn tại:** solvePnP bị nhiễu ±1-3cm. Lọc EMA làm mượt.

```text
Công thức:  filtered = 0.5 × cũ + 0.5 × mới
Ý nghĩa:   Giá trị mới = trung bình cộng của cũ và mới
Hệ quả:    Mượt hơn, nhưng phản ứng chậm hơn một chút
```

---

### `tracking/tag_tracker.py` — State machine

**Lý do tồn tại:** Detection có thể bị gián đoạn (tag bị che, ra khỏi hình). Không thể kết luận "mất tag" ngay lập tức.

```text
SEARCHING:  Chưa thấy tag
TRACKING:   Đang bám tag — có detection + pose
LOST:       Mất tag quá timeout — báo "không có dữ liệu"

Chuyển tiếp:
  SEARCHING + detection → TRACKING
  TRACKING + không detection + quá timeout → LOST
  LOST + detection → TRACKING
```

---

### `tracking/tf_manager.py` — Transform manager

**Lý do tồn tại:** Biết vị trí tag so với camera là chưa đủ. Cần biết camera đang ở đâu trong phòng.

```text
Công thức:
  T_world_camera = T_world_tag × inv(T_camera_tag)

Ví dụ:
  Tag ID 1 ở (x=0.5m, y=0, z=0) trong world frame
  Robot thấy tag ID 1 ở (x=0.1m, y=0.05m, z=0.8m)
  → Robot đang ở (0.4m, -0.05m, -0.8m) so với tag
```

---

### `visualization/overlay.py` — Hiển thị

**Lý do tồn tại:** Cần hiển thị kết quả trực quan để debug và vận hành.

```text
Vẽ:
  1. Khung xanh + số góc + tâm
  2. ID + decision margin
  3. 3 mũi tên: X(đỏ) Y(xanh lá) Z(xanh dương)
  4. Bảng HUD: FPS, latency, xyz, rpy

Màu sắc:
  Trục          Thông số      Màu
  X (Red)       Roll          Đỏ
  Y (Green)     Pitch         Xanh lá
  Z (Blue)      Yaw           Xanh dương
```

---

## 🔄 Pipeline xử lý chi tiết

```text
START
  │
  ▼
┌─────────────────────────────────────┐
│  Load config: config/config.local.toml│
│  - camera, apriltag, pose, tracking │
└──────────────┬──────────────────────┘
               ▼
┌─────────────────────────────────────┐
│  Mở camera (context manager)        │
│  OpencvCamera(index, width, height) │
└──────────────┬──────────────────────┘
               ▼
┌─────────────────────────────────────┐
│  Load calibration                   │
│  IntrinsicProfile(fx, fy, cx, cy)   │
└──────────────┬──────────────────────┘
               ▼
┌─────────────────────────────────────┐
│  Khởi tạo:                          │
│  - AprilTagDetector                 │
│  - PoseEstimator                    │
│  - PoseFilter                       │
│  - TagTracker                       │
│  - TfManager (nếu có --tf-config)   │
└──────────────┬──────────────────────┘
               ▼
        ┌──────┴──────┐
        │  while loop  │◄──────────┐
        │  q/Esc→thoát │           │
        └──────┬──────┘            │
               ▼                   │
┌─────────────────────────────┐    │
│  Camera.read()              │    │
│  → frame (H,W,3)            │    │
│  → captured_at_s (timestamp)│    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  FramePacket = gói frame    │    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  AprilTagDetector.detect()  │    │
│  1. BGR → Grayscale         │    │
│  2. pupil-apriltags detect  │    │
│  3. Lọc margin < 35         │    │
│  → list[TagDetection]       │    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  For each detection:        │    │
│  PoseEstimator.estimate()   │    │
│  1. solvePnP                │    │
│  2. rvec → rotation matrix  │    │
│  3. Kiểm tra z > 0          │    │
│  → TagPose (x,y,z,R)        │    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  PoseFilter.filter(pose)    │    │
│  EMA: α×cũ + (1-α)×mới      │    │
│  → TagPose đã lọc           │    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  TagTracker.update()        │    │
│  1. State machine           │    │
│  2. Outlier rejection       │    │
│  → TrackingResult           │    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  Tính FPS + Latency         │    │
│  _FpsCounter.tick(now)      │    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  Overlay.draw_detections()  │    │
│  - Khung xanh + ID          │    │
│  - 3 trục X(đỏ)Y(xanh)Z(xanh)│   │
│  - Bảng FPS, xyz, rpy       │    │
└──────────┬──────────────────┘    │
           ▼                       │
┌─────────────────────────────┐    │
│  cv2.imshow() → cửa sổ      │    │
│  cv2.waitKey(1) → phím      │────┘
└─────────────────────────────┘
```

---

## 🧭 Màn hình debug 8 bước

Khi bật cấu hình:

```toml
[display]
enabled = true
show_steps = true
```

ứng dụng không chỉ hiển thị khung kết quả cuối, mà chia cửa sổ OpenCV thành **8 ô debug**. Mỗi ô tương ứng với một khâu trong pipeline xử lý ảnh:

```text
1 Ảnh gốc từ camera        2 Ảnh xám cho detector       3 Nhận diện AprilTag       4 solvePnP
5 Lọc nhiễu EMA            6 Trạng thái tracking        7 Vẽ trục XYZ              8 Kết quả cuối + HUD
```

Do `cv2.putText()` của OpenCV không hỗ trợ tốt tiếng Việt có dấu, nhãn hiển thị trực tiếp trên cửa sổ dùng tiếng Việt không dấu như `Anh goc tu camera`, `Anh xam cho detector`, `Nhan dien AprilTag`.

### 1. Ảnh gốc từ camera

**Màn hình:** `1 Anh goc tu camera`

Đây là frame gốc đọc trực tiếp từ webcam bằng OpenCV.

```text
Camera → frame_bgr
```

**File xử lý:** `camera/opencv_camera.py`

**Hàm chính:** `OpencvCamera.read()`

**Dữ liệu tạo ra:**

```python
frame_bgr: np.ndarray  # shape = (height, width, 3), màu BGR
captured_at_s: float   # timestamp lúc chụp frame
```

OpenCV dùng thứ tự màu **BGR** chứ không phải RGB:

```text
B = Blue
G = Green
R = Red
```

Frame này chưa detect, chưa vẽ gì, chưa xử lý pose. Nó giúp kiểm tra camera có đang nhìn đúng vùng chứa AprilTag hay không.

---

### 2. Chuyển ảnh xám

**Màn hình:** `2 Anh xam cho detector`

AprilTag không cần ảnh màu. Detector chỉ cần độ sáng/tối để tìm các vùng vuông đen trắng, nên ảnh BGR được chuyển sang grayscale.

```text
frame_bgr → grayscale
```

**File xử lý:** `detection/apriltag_detector.py`

**Hàm chính:** `_to_grayscale()`

**Thư viện xử lý:** OpenCV

```python
gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
```

**Dữ liệu tạo ra:**

```python
grayscale: np.ndarray  # shape = (height, width), 1 kênh, uint8
```

Màn hình này giúp kiểm tra ánh sáng. Nếu ảnh quá tối, quá chói, hoặc tag bị mờ, AprilTag Detector sẽ khó nhận diện.

---

### 3. Nhận diện AprilTag

**Màn hình:** `3 Nhan dien AprilTag`

Đây là bước tìm tag trong ảnh xám.

```text
grayscale → AprilTag Detector → tag_id + 4 góc + tâm + chất lượng
```

**File xử lý:** `detection/apriltag_detector.py`

**Class chính:** `AprilTagDetector`

**Thư viện xử lý chính:** `pupil-apriltags`

```python
raw = self._detector.detect(grayscale)
```

Thư viện `pupil-apriltags` làm các việc nặng:

```text
1. Tìm các vùng vuông đen trắng trong ảnh
2. Kiểm tra vùng đó có đúng cấu trúc AprilTag không
3. Giải mã ID của tag
4. Trả về 4 góc tag trong ảnh
5. Trả về điểm chất lượng detection
```

Project bọc kết quả đó thành `TagDetection`:

```python
TagDetection(
    family="tag36h11",
    tag_id=...,
    corners_px=...,       # 4 góc tag, đơn vị pixel
    center_px=...,        # tâm tag, đơn vị pixel
    hamming=...,
    decision_margin=...,  # độ tin cậy
    captured_at_s=...,
)
```

**Đầu ra quan trọng nhất của bước này:**

```text
tag_id      → ID của tag
corners_px  → 4 góc tag trong ảnh 2D
center_px   → tâm tag
```

Lưu ý: bước này mới biết tag nằm ở đâu **trên ảnh 2D**, chưa biết nó cách camera bao nhiêu mét.

---

### 4. Tính pose bằng solvePnP

**Màn hình:** `4 solvePnP: x y z rpy`

Đây là bước chuyển từ 2D sang 3D.

```text
4 góc 2D trong ảnh + kích thước tag thật + camera calibration
→ solvePnP
→ x, y, z + hướng xoay
```

**File xử lý:** `geometry/pose_estimator.py`

**Class chính:** `PoseEstimator`

**Thư viện xử lý chính:** OpenCV

```python
success, rvec, tvec = cv2.solvePnP(
    object_points,
    image_points,
    camera_matrix,
    dist_coeffs,
)
```

Trong đó:

```text
image_points  = 4 góc tag trên ảnh, lấy từ AprilTag detector
object_points = 4 góc tag ngoài đời thật, tính từ tag_size_m
camera_matrix = fx, fy, cx, cy của camera
dist_coeffs   = hệ số méo lens
```

Ví dụ nếu tag rộng `0.05 m`, project tạo 4 điểm 3D như sau:

```text
(-0.025, -0.025, 0)
( 0.025, -0.025, 0)
( 0.025,  0.025, 0)
(-0.025,  0.025, 0)
```

OpenCV trả về:

```text
tvec = [x, y, z]       # vị trí tag so với camera, đơn vị mét
rvec = rotation vector # hướng xoay của tag
```

Project chuyển tiếp:

```text
rvec → rotation_matrix → roll, pitch, yaw
```

**Dữ liệu tạo ra:** `TagPose`

```python
TagPose(
    tag_id=...,
    translation_m=np.array([x, y, z]),
    rotation_matrix=...,
    pose_error=None,
    captured_at_s=...,
)
```

Ý nghĩa hệ tọa độ camera:

```text
x > 0  → tag nằm lệch sang phải camera
y > 0  → tag nằm thấp xuống dưới ảnh
z > 0  → tag nằm phía trước camera, càng lớn càng xa
```

Màn hình số 4 hiển thị pose **thô**, tức là kết quả trực tiếp từ `solvePnP`, chưa qua lọc nhiễu.

---

### 5. Lọc nhiễu EMA

**Màn hình:** `5 Loc nhieu EMA`

Pose từ `solvePnP` có thể bị rung nhẹ giữa các frame, nhất là khi:

```text
camera rung
ánh sáng thay đổi
tag hơi mờ
góc tag phát hiện dao động vài pixel
```

Để làm mượt, project dùng EMA:

```text
filtered = alpha × giá_trị_cũ + (1 - alpha) × giá_trị_mới
```

**File xử lý:** `filtering/pose_filter.py`

**Class chính:** `PoseFilter`

Trong app hiện tại:

```python
PoseFilter(alpha=0.5)
```

Nghĩa là:

```text
pose sau lọc = 50% pose cũ + 50% pose mới
```

Mỗi tag/detection có **filter riêng**. Điều này quan trọng khi nhìn nhiều tag cùng lúc:

```text
Sai:  dùng chung 1 filter → pose tag A kéo lệch pose tag B
Đúng: mỗi tag/detection có 1 filter riêng
```

Màn hình số 5 hiển thị pose sau lọc EMA. Nếu so với ô số 4, giá trị ở ô số 5 thường mượt hơn nhưng phản ứng chậm hơn một chút.

---

### 6. State machine tracking

**Màn hình:** `6 Trang thai tracking`

Detection có thể mất trong vài frame do che tag, mờ ảnh hoặc camera rung. Vì vậy project không kết luận ngay lập tức rằng tag đã mất, mà dùng state machine.

**File xử lý:** `tracking/tag_tracker.py`

**Class chính:** `TagTracker`

Các trạng thái:

```text
SEARCHING  → chưa thấy tag
TRACKING   → đang bám tag
LOST       → đã mất tag quá thời gian cho phép
```

Luồng chuyển trạng thái:

```text
SEARCHING + thấy tag       → TRACKING
TRACKING  + vẫn thấy tag   → TRACKING
TRACKING  + mất tag lâu    → LOST
LOST      + thấy lại tag   → TRACKING
```

Thông số quan trọng trong config:

```toml
[tracking]
lost_timeout_s = 0.25
maximum_pose_jump_m = 0.30
```

Ý nghĩa:

```text
lost_timeout_s:
  Không thấy tag quá số giây này thì chuyển sang LOST.

maximum_pose_jump_m:
  Nếu pose nhảy quá xa giữa 2 frame thì coi là outlier.
```

Đầu ra của bước này là `TrackingResult`:

```python
TrackingResult(
    state="TRACKING",
    detection=...,
    pose=...,
    age_s=...,
)
```

Khi state là `LOST`, project trả `pose=None` để tránh dùng nhầm pose cũ cho điều khiển robot.

---

### 7. Vẽ trục XYZ

**Màn hình:** `7 Ve truc XYZ`

Mục đích của bước này là kiểm tra trực quan hướng của tag.

**File xử lý:** `visualization/overlay.py`

**Hàm chính:** `_draw_3d_axes()`

Project tạo 3 trục 3D trong hệ tọa độ tag:

```text
O = (0, 0, 0)
X = (axis_len, 0, 0)
Y = (0, axis_len, 0)
Z = (0, 0, axis_len)
```

Sau đó dùng OpenCV chiếu 3D về 2D:

```python
cv2.projectPoints(axis_3d, rvec, tvec, camera_matrix, dist_coeffs)
```

Màu trục:

```text
X = đỏ
Y = xanh lá
Z = xanh dương
```

Màn hình số 7 chỉ tập trung vào trục XYZ, nên đã tắt bớt chữ ID/margin để dễ nhìn hơn. Nếu trục bị lệch hoặc nhảy mạnh, thường cần kiểm tra:

```text
tag_size_m có đúng kích thước thật không
calibration camera có đúng không
ánh sáng/cạnh tag có rõ không
tag có bị cong, nghiêng, phản chiếu không
```

---

### 8. Kết quả cuối + HUD

**Màn hình:** `8 Ket qua cuoi + HUD`

Đây là kết quả cuối cùng để quan sát khi chạy thật.

**File xử lý:** `visualization/overlay.py`

Nội dung hiển thị:

```text
khung tag
ID tag
trục XYZ
FPS
latency
bảng x, y, z, roll, pitch, yaw
```

Ô này gom các bước trước lại:

```text
Camera
→ Grayscale
→ AprilTag detection
→ solvePnP
→ EMA
→ Tracking
→ Overlay
```

Nếu chỉ muốn xem kết quả cuối và không cần 8 ô debug, tắt:

```toml
[display]
show_steps = false
```

---

### Tóm tắt ai xử lý bước nào

| Bước | Việc xử lý | Ai xử lý chính | File trong project |
|---|---|---|---|
| 1 | Đọc camera BGR | OpenCV `VideoCapture` | `camera/opencv_camera.py` |
| 2 | BGR → Grayscale | OpenCV `cvtColor` | `detection/apriltag_detector.py` |
| 3 | Tìm tag, ID, 4 góc | `pupil-apriltags` | `detection/apriltag_detector.py` |
| 4 | Tính x,y,z và hướng | OpenCV `solvePnP` | `geometry/pose_estimator.py` |
| 5 | Lọc nhiễu pose | Code project, EMA | `filtering/pose_filter.py` |
| 6 | SEARCHING/TRACKING/LOST | Code project | `tracking/tag_tracker.py` |
| 7 | Vẽ trục XYZ | OpenCV `projectPoints` + drawing | `visualization/overlay.py` |
| 8 | Vẽ HUD/kết quả cuối | Code project + OpenCV | `visualization/overlay.py` |

---

## 🚀 Cài đặt & Sử dụng

### Yêu cầu

- Windows 10/11, Python 3.9+
- Webcam + Máy in + Thước

### Cài đặt

```powershell
# 1. Clone
git clone https://github.com/Tunglam0605/TungLamvsAprilTag.git
cd TungLamvsAprilTag

# 2. Môi trường ảo
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Cài package
pip install -e ".[dev]"

# 4. Kiểm tra
ruff check .
pytest -v
```

### Sử dụng nhanh

```powershell
# 1. Detect cơ bản
python -m tunglam_apriltag

# 2. Tìm tiêu cự camera (cần tag + thước)
tunglam-apriltag --config config/config.local.toml --find-focal

# 3. Chạy full pose 3D
tunglam-apriltag --config config/config.local.toml
```

### CLI options

```powershell
tunglam-apriltag --help

Options:
  --config PATH      File cấu hình (default: config/default.toml)
  --tf-config PATH   File tag world-frame transform
  --log-level LEVEL  DEBUG | INFO | WARNING | ERROR
  --version          Xem version
  --find-focal       Tìm tiêu cự camera
```

---

## ⚙️ Cấu hình

### `config/config.local.toml`

```toml
# [camera] — Thông số camera
index = 1               # Camera số mấy (0 = laptop, 1 = USB)
width = 640             # Độ phân giải ngang
height = 480            # Độ phân giải dọc
fps = 30                # FPS mong muốn

# [apriltag] — Thông số phát hiện
family = "tag36h11"     # Họ AprilTag
quad_decimate = 2.0     # ⚡ Giảm ảnh trước detect (cao = nhanh)
refine_edges = false    # ⚡ Tắt tinh chỉnh cạnh
minimum_decision_margin = 35.0  # Ngưỡng chất lượng

# [pose] — Thông số pose 3D
enabled = true
tag_size_m = 0.050      # 🔴 Kích thước tag (mét) — đo thước
calibration_path = "calibration/my_camera.toml"  # File calibration

# [tracking] — Thông số theo dõi
lost_timeout_s = 0.25          # Timeout mất tag
maximum_pose_jump_m = 0.30     # Outlier rejection

# [display] — Hiển thị
enabled = true
```

---

## 📐 Thuật ngữ

| Thuật ngữ | Giải thích đơn giản |
|---|---|
| **AprilTag** | Mã ma trận 2D như QR code nhưng dùng cho robot |
| **tag36h11** | Họ AprilTag phổ biến — 36 bit dữ liệu, sửa 11 lỗi |
| **Pose** | Vị trí (x,y,z) + hướng (roll,pitch,yaw) trong 3D |
| **solvePnP** | Thuật toán tính vị trí 3D từ 4 góc 2D |
| **Camera matrix** | Ma trận chứa tiêu cự (fx,fy) và tâm ảnh (cx,cy) |
| **Intrinsic** | Thông số bên trong camera — fx, fy, cx, cy, méo ảnh |
| **Rotation matrix** | Ma trận 3×3 biểu diễn xoay. Gọi là SO(3) |
| **Euler angles** | 3 góc Roll/Pitch/Yaw, đơn vị độ hoặc radian |
| **Rodrigues** | Cách biểu diễn xoay bằng 3 số (vector + góc) |
| **fx, fy** | Tiêu cự theo pixel — camera càng "zoom" càng lớn |
| **cx, cy** | Tâm ảnh — thường = width/2, height/2 |
| **Distortion** | Méo ảnh do lens — k1,k2 (hình thùng), p1,p2 (tiếp tuyến) |
| **EMA** | Exponential Moving Average — lọc nhiễu theo thời gian |
| **SEARCHING** | Chưa thấy tag |
| **TRACKING** | Đang bám tag ổn định |
| **LOST** | Mất tag quá thời gian cho phép |
| **TF** | Phép biến đổi giữa 2 hệ toạ độ (4×4 ma trận) |
| **Decision margin** | Điểm chất lượng detection (≥ 35 là tốt) |
| **Quad decimate** | Giảm độ phân giải ảnh trước detect — tăng tốc |
| **HUD** | Heads-Up Display — bảng thông tin trên màn hình |

---

## 🧪 Phát triển

### Chạy test

```powershell
pytest -v                    # Chạy toàn bộ test
pytest -v -k "fixture"       # Chỉ test ảnh thật
pytest -v -k "pose"          # Chỉ test pose
pytest -v -k "tracking"      # Chỉ test state machine
```

### Lint

```powershell
ruff check .
```

### Calibration chuẩn (chessboard)

```powershell
python -m tunglam_apriltag.calibration.calibrate \
    --rows 9 --cols 6 \
    --square-mm 25.0 \
    --output calibration/my_chessboard.toml
```

### Push lên GitHub

```powershell
git add -A
git commit -m "message"
git push
```

---

## 📜 License

MIT License — Tùng Lâm Automation, 2026.
