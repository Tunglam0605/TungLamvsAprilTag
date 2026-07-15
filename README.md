# TungLamvsAprilTag

> **Project Contract — tài liệu này là luật triển khai chính thức của repository.**  
> Mọi người và mọi AI agent làm việc trong repo này **PHẢI đọc toàn bộ README trước khi sửa code**.

## 1. Mục tiêu dự án

`TungLamvsAprilTag` là ứng dụng **Python độc lập, không dùng ROS2**, phục vụ nhận diện AprilTag và ước lượng pose để tích hợp vào hệ robot thực tế.

Pipeline mục tiêu:

```text
Camera
  -> Capture frame
  -> Grayscale / preprocessing tối thiểu
  -> AprilTag detection
  -> Detection quality validation
  -> Pose estimation (khi có calibration hợp lệ)
  -> Pose filtering và lost-tag handling
  -> Visualization / logging
  -> Optional UART output ở giai đoạn sau
```

Kết quả tối thiểu cần cung cấp:

- Tag family và Tag ID.
- Tọa độ bốn góc và tâm tag trên ảnh.
- Chất lượng detection.
- Pose 3D của tag trong camera frame khi camera đã được calibration.
- Trạng thái `SEARCHING`, `TRACKING` hoặc `LOST`.
- Timestamp theo monotonic clock.

---

## 2. Trạng thái hiện tại

**Repository đang ở giai đoạn đặc tả kiến trúc. Chưa có implementation production-ready.**

Agent đầu tiên phải bắt đầu từ **Phase 0 — Project Foundation**, sau đó mới được triển khai **Phase 1 — 2D Detection**.

Không được tuyên bố dự án đã hỗ trợ pose, calibration, filtering hoặc UART nếu chưa có code, test và acceptance evidence tương ứng.

---

## 3. Thứ tự ưu tiên của luật

Khi có xung đột, áp dụng thứ tự sau:

1. README này.
2. Test tự động và acceptance criteria đã được phê duyệt.
3. File cấu hình và tài liệu trong `docs/`.
4. Implementation hiện tại.
5. Suy đoán của agent.

Implementation cũ **không được xem là đúng** nếu trái với README.

Các từ khóa được hiểu theo nghĩa bắt buộc:

- **PHẢI / MUST**: bắt buộc thực hiện.
- **KHÔNG ĐƯỢC / MUST NOT**: nghiêm cấm.
- **NÊN / SHOULD**: chỉ được bỏ qua khi có lý do kỹ thuật rõ ràng.
- **CÓ THỂ / MAY**: tùy chọn.

---

## 4. Phạm vi được phép

### 4.1 Trong phạm vi

- Python application chạy trực tiếp trên laptop hoặc SBC.
- Webcam laptop, USB camera; RealSense có thể bổ sung qua adapter riêng sau này.
- AprilTag family mặc định: `tag36h11`.
- Detection 2D.
- Camera calibration input.
- Pose estimation 3D.
- Filtering, timeout và reject outlier.
- Hiển thị debug overlay.
- Ghi log và benchmark latency/FPS.
- UART publisher ở phase riêng.

### 4.2 Ngoài phạm vi hiện tại

- ROS, ROS2, topic, node hoặc launch file.
- SLAM, AMCL, Nav2 hoặc localization toàn bản đồ.
- Điều khiển trực tiếp PWM, motor driver hoặc cơ cấu chấp hành.
- Deep learning detector.
- Auto-calibration không có quy trình kiểm chứng.
- Hard realtime.
- Network service, web dashboard hoặc cloud integration.

Agent **KHÔNG ĐƯỢC** tự ý mở rộng sang các mục ngoài phạm vi.

---

## 5. Baseline kỹ thuật

Baseline ban đầu:

| Hạng mục | Quy định |
|---|---|
| Ngôn ngữ | Python 3.11 |
| Camera API | OpenCV `VideoCapture` qua adapter riêng |
| Detector | `pupil-apriltags` |
| Xử lý số | NumPy |
| Tag family | `tag36h11` |
| Nền tảng chính | Windows 10/11 |
| Nền tảng phụ | Linux, nếu không làm phức tạp kiến trúc |
| Cấu hình | TOML, không hard-code tham số thiết bị |
| Test | `pytest` |
| Lint/format | `ruff` |
| Packaging | `pyproject.toml`, source layout |

Agent có thể thay dependency chỉ khi:

1. Chứng minh dependency hiện tại không đáp ứng yêu cầu.
2. Nêu rõ trade-off.
3. Không phá data contract.
4. Được người sở hữu repo chấp thuận.

---

## 6. Các nguyên tắc kiến trúc bất biến

### 6.1 Kiến trúc trước code

Trước khi triển khai một phase, agent PHẢI xác định:

- Input và output.
- Tần số xử lý mục tiêu.
- Latency chấp nhận được.
- Tài nguyên phần cứng giả định.
- Failure modes.
- Acceptance criteria.

Không được bắt đầu bằng một script lớn chứa toàn bộ camera, detector, pose, UI và UART.

### 6.2 Single Responsibility

Mỗi module chỉ chịu một nhóm trách nhiệm rõ ràng.

Kiến trúc mục tiêu:

```text
src/tunglam_apriltag/
├── __init__.py
├── __main__.py
├── app.py                  # orchestration, không chứa thuật toán chi tiết
├── config.py               # load và validate cấu hình
├── models.py               # immutable data contracts
├── camera/
│   ├── __init__.py
│   ├── base.py             # camera interface / protocol
│   └── opencv_camera.py    # OpenCV implementation
├── detection/
│   ├── __init__.py
│   └── apriltag_detector.py
├── geometry/
│   ├── __init__.py
│   ├── pose_estimator.py
│   └── transforms.py
├── filtering/
│   ├── __init__.py
│   └── pose_filter.py
├── tracking/
│   ├── __init__.py
│   └── tag_tracker.py
├── visualization/
│   ├── __init__.py
│   └── overlay.py
└── communication/
    ├── __init__.py
    └── serial_publisher.py # chỉ tạo ở phase UART
```

Cấu trúc hỗ trợ:

```text
config/
├── default.toml
└── camera.example.toml

tests/
├── unit/
├── integration/
└── fixtures/

docs/
├── calibration.md
├── coordinate_frames.md
└── validation.md
```

### 6.3 Dependency direction

```text
CLI / app
   -> camera, detector, tracker, visualization
   -> pure models

Detector
   -> models
   X visualization
   X UART
   X application-specific control

Geometry
   -> models, NumPy
   X camera capture
   X GUI

Communication
   -> serialized data contract
   X detector internals
```

Dấu `X` nghĩa là dependency bị cấm.

### 6.4 Không over-engineering

Agent KHÔNG ĐƯỢC tạo framework plugin, dependency injection container hoặc abstraction nhiều tầng khi repo chưa có từ hai implementation thực tế trở lên.

Chỉ tạo interface tại boundary có khả năng thay đổi rõ ràng, ví dụ:

- Camera source.
- Detector backend.
- Output publisher.

---

## 7. Data flow chuẩn

```mermaid
flowchart LR
    A[CameraSource] -->|Frame + monotonic timestamp| B[AprilTagDetector]
    B -->|0..N TagDetection| C[DetectionValidator]
    C -->|Valid detections| D[PoseEstimator]
    D -->|Optional TagPose| E[TagTracker / PoseFilter]
    E -->|TrackingResult| F[Application]
    F --> G[Overlay]
    F --> H[Logger]
    F -. Phase UART .-> I[SerialPublisher]
```

Quy tắc:

- Frame phải có timestamp ngay khi capture thành công.
- Timestamp PHẢI lấy từ `time.monotonic()` hoặc `time.monotonic_ns()`.
- Không dùng wall-clock để tính timeout hoặc latency.
- Không giữ frame cũ rồi phát lại như dữ liệu mới.
- Nếu mất camera hoặc mất tag, output phải chuyển trạng thái rõ ràng.

---

## 8. Data contract bắt buộc

Các model nên là `dataclass(frozen=True, slots=True)` hoặc cấu trúc immutable tương đương.

### 8.1 Frame packet

```python
FramePacket:
    frame_bgr: np.ndarray
    captured_at_s: float
    sequence: int
```

### 8.2 Detection 2D

```python
TagDetection:
    family: str
    tag_id: int
    corners_px: np.ndarray      # shape (4, 2)
    center_px: np.ndarray       # shape (2,)
    hamming: int
    decision_margin: float
    captured_at_s: float
```

### 8.3 Pose 3D

```python
TagPose:
    family: str
    tag_id: int
    translation_m: np.ndarray   # [x, y, z], shape (3,)
    rotation_matrix: np.ndarray # shape (3, 3)
    pose_error: float | None
    captured_at_s: float
```

### 8.4 Tracking result

```python
TrackingResult:
    state: SEARCHING | TRACKING | LOST
    detection: TagDetection | None
    pose: TagPose | None
    age_s: float
```

Agent KHÔNG ĐƯỢC để các module trao đổi dictionary tùy ý thay cho data contract chính thức.

---

## 9. Quy ước hệ tọa độ

Camera frame sử dụng quy ước OpenCV:

```text
+x: sang phải ảnh
+y: xuống dưới ảnh
+z: hướng từ camera ra phía trước
```

`T_camera_tag` được định nghĩa là transform biến một điểm biểu diễn trong tag frame sang camera frame:

```text
p_camera = T_camera_tag @ p_tag
```

Khi bổ sung transform camera-to-robot:

```text
T_robot_tag = T_robot_camera @ T_camera_tag
```

Quy tắc bắt buộc:

- Rotation matrix là biểu diễn chuẩn nội bộ.
- Euler angle chỉ dùng để hiển thị hoặc giao tiếp khi giao thức yêu cầu.
- Phải ghi rõ thứ tự Euler và đơn vị nếu có sử dụng.
- Không được trộn độ và radian.
- Translation nội bộ dùng mét.
- Pixel dùng đơn vị pixel.
- UART có thể dùng millimeter nhưng phải chuyển đổi tại communication boundary.

---

## 10. Cấu hình và calibration

Mọi tham số thay đổi theo máy hoặc camera PHẢI nằm trong file cấu hình.

Ví dụ cấu hình dự kiến:

```toml
[camera]
index = 0
width = 640
height = 480
fps = 30

[apriltag]
family = "tag36h11"
threads = 4
quad_decimate = 1.0
refine_edges = true
minimum_decision_margin = 35.0

[pose]
enabled = false
tag_size_m = 0.100
fx = 0.0
fy = 0.0
cx = 0.0
cy = 0.0

[tracking]
lost_timeout_s = 0.25
maximum_pose_jump_m = 0.30

[display]
enabled = true
show_fps = true
show_latency = true
```

Luật calibration:

- Pose estimation PHẢI bị vô hiệu nếu intrinsic chưa hợp lệ.
- Không được dùng giá trị `fx`, `fy`, `cx`, `cy` giả để tạo cảm giác pose hoạt động.
- Không được lấy chiều rộng/chiều cao ảnh thay trực tiếp cho focal length.
- `tag_size_m` phải thể hiện đúng kích thước được detector yêu cầu và phải được đo thực tế.
- Calibration file của người dùng không được ghi đè tự động.
- Distortion phải được xử lý nhất quán: undistort frame hoặc dùng pipeline pose có xét distortion; không được xử lý hai lần.

---

## 11. State machine bắt buộc

Tracking phải có state rõ ràng:

```text
SEARCHING
   | valid detection
   v
TRACKING
   | tag absent longer than lost_timeout_s
   v
LOST
   | valid detection
   v
TRACKING
```

Quy tắc:

- `SEARCHING`: chưa từng có target hợp lệ trong phiên hiện tại.
- `TRACKING`: detection hiện tại hợp lệ và chưa stale.
- `LOST`: đã từng tracking nhưng target vượt timeout.
- Khi `LOST`, không được tiếp tục phát pose cũ như pose mới.
- Giá trị cuối có thể được giữ để debug, nhưng phải đánh dấu stale và không được dùng làm command điều khiển.

---

## 12. Failure handling

Hệ thống phải fail rõ ràng và giải phóng tài nguyên đúng cách.

### 12.1 Camera

- Không mở được camera: dừng với lỗi có ý nghĩa.
- Đọc frame lỗi liên tiếp: chuyển degraded/fail theo ngưỡng cấu hình.
- Khi thoát: luôn gọi `release()`.

### 12.2 Detector

- Không có tag không phải exception.
- Detection malformed phải bị reject và log warning.
- Không được catch `Exception` rồi im lặng tiếp tục.

### 12.3 Pose

- Calibration không hợp lệ: pose disabled hoặc startup failure tùy cấu hình strict mode.
- `z <= 0`, NaN, Inf hoặc rotation không hợp lệ: reject pose.
- Pose jump vượt ngưỡng: đánh dấu outlier, không đưa thẳng vào output filtered.

### 12.4 UI

- Phím `q` hoặc `Esc` phải thoát sạch.
- Đóng cửa sổ không được để camera bị lock.

---

## 13. Hiệu năng mục tiêu

Mục tiêu ban đầu trên laptop phổ thông:

- Input mặc định: `640x480 @ 30 FPS`.
- Processing throughput mục tiêu: tối thiểu 20 FPS.
- Median end-to-end processing latency mục tiêu: dưới 100 ms.
- Không để queue frame tăng không giới hạn.
- Ưu tiên xử lý frame mới nhất hơn xử lý đầy đủ backlog cũ.

Các con số trên là acceptance target, không phải lời cam kết cho mọi phần cứng. Agent phải cung cấp benchmark thực tế và ghi rõ cấu hình máy khi đánh giá.

Tối ưu chỉ được thực hiện sau khi có measurement. Không tối ưu theo cảm tính.

---

## 14. Coding rules

### 14.1 Bắt buộc

- Type hint cho public API.
- Docstring cho module/class/function public có logic không hiển nhiên.
- Dùng `logging`, không rải `print()` trong core modules.
- Không global mutable state.
- Không magic number trong thuật toán.
- Không hard-code camera index, COM port, tag size hoặc intrinsic.
- Resource cleanup phải nằm trong context manager hoặc `try/finally` phù hợp.
- Dùng absolute import trong package.
- Dùng path tương đối qua `pathlib`, không hard-code đường dẫn Windows cá nhân.
- Mọi phép tính timeout dùng monotonic clock.

### 14.2 Bị cấm

- Một file Python lớn chứa toàn bộ hệ thống.
- Copy-paste cùng một phép biến đổi tọa độ ở nhiều nơi.
- Trả về tuple không đặt tên cho dữ liệu domain quan trọng.
- Silent fallback sang calibration giả.
- Gửi UART ngay trong detector.
- UI gọi trực tiếp logic điều khiển robot.
- `except Exception: pass`.
- Commit file môi trường, cache, video test dung lượng lớn hoặc secret.

---

## 15. Test strategy

### 15.1 Unit tests

Bắt buộc test các phần không phụ thuộc camera thật:

- Config validation.
- Data contract validation.
- Coordinate transform composition.
- Rotation validity.
- State transition `SEARCHING -> TRACKING -> LOST`.
- Timeout bằng fake clock hoặc timestamp kiểm soát được.
- Pose outlier rejection.
- Serialization protocol khi đến phase UART.

### 15.2 Detection fixture tests

- Dùng ảnh fixture có license rõ ràng.
- Có ít nhất một ảnh có tag, một ảnh không tag, một ảnh tag nghiêng.
- Test không được phụ thuộc webcam thật.
- Không yêu cầu exact floating-point equality cho corner/pose; dùng tolerance hợp lý.

### 15.3 Hardware/manual acceptance

Mỗi phase liên quan camera phải có checklist manual:

- Camera mở đúng thiết bị.
- Thoát không giữ camera.
- ID nhận đúng.
- Overlay không đảo corner.
- FPS và latency được hiển thị hoặc ghi log.
- Mất tag chuyển state đúng.
- Pose được so sánh với thước đo thật sau calibration.

---

## 16. Quy trình triển khai theo phase

Agent chỉ được triển khai **một phase chính trong một PR**, trừ khi người sở hữu repo yêu cầu khác.

### Phase 0 — Project Foundation

Deliverables:

- `pyproject.toml`.
- Source layout dưới `src/`.
- `config/default.toml`.
- CLI entry point.
- Logging setup.
- `ruff` và `pytest` configuration.
- `.gitignore`.
- Test smoke tối thiểu.

Acceptance:

```bash
python -m tunglam_apriltag --help
ruff check .
pytest
```

Tất cả phải chạy thành công trong environment sạch.

### Phase 1 — 2D AprilTag Detection

Deliverables:

- OpenCV camera adapter.
- AprilTag detector adapter.
- `TagDetection` model.
- Overlay ID, corners, center, FPS và latency.
- Config detector.
- Clean shutdown.

Acceptance:

- Nhận đúng ID của tag `tag36h11` trong fixture và webcam test.
- Không tag thì chương trình tiếp tục chạy bình thường.
- Không có pose estimation giả.
- Camera được release sau khi thoát.

### Phase 2 — Camera Calibration Support

Deliverables:

- Hướng dẫn calibration trong `docs/calibration.md`.
- Loader và validator intrinsic.
- Calibration profile riêng theo resolution.
- Công cụ hoặc script calibration tách khỏi runtime chính.

Acceptance:

- Reject intrinsic thiếu hoặc không hợp lệ.
- Không dùng calibration của resolution khác mà không cảnh báo/lỗi.
- Có reprojection error report.

### Phase 3 — Pose Estimation

Deliverables:

- `TagPose` model.
- Pose estimator.
- Coordinate-frame documentation.
- Axis overlay.
- Validation theo khoảng cách/góc thực.

Acceptance:

- Translation dùng mét.
- Rotation matrix hợp lệ.
- Không trả pose nếu calibration không hợp lệ.
- Có bảng sai số ở nhiều khoảng cách.

### Phase 4 — Tracking and Filtering

Deliverables:

- Tracking state machine.
- EMA/median hoặc filter được giải thích rõ.
- Lost-tag timeout.
- Outlier rejection.

Acceptance:

- Không phát pose stale như dữ liệu mới.
- State transition có unit test.
- Filter không làm tăng latency vượt budget mà không có cảnh báo.

### Phase 5 — UART Output

Deliverables:

- Serial publisher tách module.
- Protocol versioning.
- CRC/checksum nếu dùng binary protocol.
- Heartbeat hoặc freshness field.
- Parser test phía nhận mô phỏng.

Acceptance:

- Detector không phụ thuộc `pyserial`.
- Mất tag gửi trạng thái rõ ràng, không gửi pose cũ.
- Có test encode/decode và corrupted packet.

### Phase 6 — Robot Application

Chỉ được bắt đầu khi các phase trước đã ổn định.

Ứng dụng robot phải nằm trên output contract, không sửa detector để nhét control logic vào trong.

---

## 17. Definition of Done

Một task chỉ được xem là hoàn thành khi:

- Implementation đúng phạm vi phase.
- Không phá dependency direction.
- Có test cho logic mới.
- `ruff check .` thành công.
- `pytest` thành công.
- Tài liệu và config mẫu được cập nhật.
- Không còn TODO che giấu chức năng bắt buộc.
- Error path và resource cleanup đã được kiểm tra.
- PR mô tả assumptions, trade-offs, validation và giới hạn còn lại.
- Không tuyên bố hardware validation nếu chưa chạy trên hardware.

---

## 18. Quy tắc làm việc dành cho AI agent

### Trước khi sửa code

Agent PHẢI:

1. Đọc toàn bộ README và `AGENTS.md`.
2. Kiểm tra repo hiện tại, branch và thay đổi chưa commit.
3. Xác định phase đang làm.
4. Nêu assumptions và constraints trong phần mô tả PR.
5. Chỉ sửa các file cần thiết cho phase.

### Trong khi sửa code

Agent PHẢI:

- Giữ module nhỏ và trách nhiệm rõ ràng.
- Ưu tiên skeleton đúng kiến trúc trước khi bổ sung thuật toán.
- Viết test song song với logic domain.
- Không tự ý đổi data contract.
- Không thêm ROS2.
- Không thêm UART trước Phase 5.
- Không thêm control robot trước Phase 6.
- Không dùng số liệu calibration bịa đặt.

### Sau khi sửa code

Agent PHẢI:

1. Chạy lint và test.
2. Ghi chính xác lệnh đã chạy và kết quả.
3. Nêu rõ phần chưa được hardware-test.
4. Cập nhật trạng thái phase trong README nếu phase đã đạt Definition of Done.
5. Tạo PR nhỏ, review được, không trộn refactor ngoài phạm vi.

### Khi không chắc chắn

Agent phải ưu tiên:

1. Giữ nguyên contract.
2. Chọn giải pháp đơn giản có thể test.
3. Ghi assumption rõ ràng.
4. Không giả vờ đã xác minh.

---

## 19. Nhiệm vụ kế tiếp dành cho agent

**Triển khai Phase 0 — Project Foundation.**

Scope mặc định của task đầu tiên:

- Tạo package `tunglam_apriltag` theo source layout.
- Tạo `pyproject.toml` với runtime và dev dependencies.
- Tạo CLI có `--config`, `--log-level` và `--version`.
- Tạo TOML config loader có validation cơ bản.
- Tạo logging setup.
- Tạo `.gitignore`.
- Tạo smoke tests.
- Chưa mở camera.
- Chưa gọi detector.
- Chưa triển khai pose.

Khi Phase 0 đạt acceptance, agent mới chuyển sang Phase 1.

---

## 20. Cách chạy dự kiến sau Phase 0

```bash
python -m venv .venv

# Windows PowerShell
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -e ".[dev]"

python -m tunglam_apriltag --help
ruff check .
pytest
```

Runtime dự kiến sau Phase 1:

```bash
python -m tunglam_apriltag --config config/default.toml
```

---

## 21. Nguyên tắc commit và PR

Commit nên nhỏ, rõ nghĩa, ví dụ:

```text
chore: bootstrap python project
feat: add apriltag detection pipeline
feat: add calibrated pose estimation
fix: reject stale tracking output
```

PR phải mô tả:

- Phase và scope.
- Kiến trúc/data flow bị ảnh hưởng.
- Assumptions.
- Trade-offs.
- Lệnh validation đã chạy.
- Hardware validation đã hoặc chưa thực hiện.
- Rủi ro còn lại.

---

## 22. License

Dự án sử dụng giấy phép MIT. Xem file [`LICENSE`](LICENSE).
