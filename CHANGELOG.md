# Changelog

Mọi thay đổi đáng chú ý của TungLamvsAprilTag được ghi trong file này. Dự án sử
dụng Semantic Versioning; bản `0.x` vẫn là pilot và có thể thay đổi contract nếu
được ghi rõ trong release note.

## [Unreleased]

### Added

- Dual-sided 2.0s confirmation debounce filter in `SlotOccupancyFsm`:
  `occupied_confirm_s = 2.0s` for `EMPTY` $\to$ `OCCUPIED` and `empty_confirm_s = 2.0s`
  for `OCCUPIED` $\to$ `EMPTY`. If tag detection flickers or disappears during empty confirmation,
  the debounce timer resets immediately to prevent false empty alarms.
- Synchronized slot history evidence capture tied directly to MQTT-qualified state transitions.
- Multi-camera evidence fallback in `WebUiApplication._capture_slot_evidence`: falls back from
  the completing camera to other slot cameras, then to any online camera in the system.
- Unconditional `_latest_color_frame` retention in `CameraPreviewMixin` on all incoming camera frames
  with automatic grayscale-to-BGR fallback, guaranteeing fresh snapshots without active MJPEG viewers.
- Startup state hydration in `SlotStateEngine.hydrate_initial_states()` recovering confirmed slot
  states from SQLite database to prevent redundant duplicate events on restart.
- Durable monitoring-config writes with file/directory `fsync`, five rotating
  backups and a validated `last-known-good` recovery copy.
- Fail-closed startup recovery with redacted recovery state in administrator
  metrics and preservation of the most recent corrupt input for diagnostics.
- SQLite full auto-vacuum and bounded WAL files so deleted evidence releases
  disk space after the seven-day/1 GB retention cleanup.
- Rate-limited systemd journal output and an optional 512 MB/14-day journald
  policy for dedicated Ubuntu appliances.
- Reproducible image-pipeline benchmark covering raw BGR/GRAY transport,
  copy/conversion latency, full AprilTag and commissioned bit matching.
- Optional demand-driven independent BGR color capture for explicit Linux
  GRAY8 headless/benchmark deployments.
- Native-rate RTSP capture policy: automatic mode accepts the camera's real
  frame rate up to 60 FPS without duplicating slower camera frames.

### Changed

- Split demand-driven preview/JPEG work, pure recognition diagnostics and the
  periodic ROI reference scanner out of `camera/manager.py`. The manager keeps
  compatibility exports and orchestration boundaries, while recognition, FSM,
  API and MQTT contracts remain unchanged.
- Extracted the pure `WAREHOUSE_STATUS_V1` and `WAREHOUSE_ALERTS_V1` projection
  from `web/application.py`; sequence locking, publisher lifecycle and all
  public application methods remain at the existing boundary.
- Extracted normalized ROI and four-corner quadrilateral math from the camera
  detail controller into a reusable side-effect-free frontend module.
- Linux RTSP now defaults to one shared BGR24 capture for recognition and WebUI,
  avoiding a second camera session and keyframe wait. Explicit GRAY8 remains
  available for controlled headless/transport benchmarks.
- Manual mode continues to honor the configured FPS, while automatic mode uses
  measured capture FPS when planning detector workload and reports the
  effective capture ceiling in administrator metrics.
- WebUI camera FPS now uses an EWMA across completed one-second windows instead
  of exposing bursty RTSP window samples directly. Administrator metrics retain
  the raw `capture_fps_sample` and `processing_fps_sample` for diagnostics.
- WebUI preview is bounded at 15 FPS for both high and original profiles while
  recognition may continue at the camera's native 20/25 FPS. Demand color
  capture in explicit GRAY8 mode still scales to the active profile, and the MJPEG
  socket queue so multi-camera viewing drops stale frames instead of building
  visible latency. Recognition resolution/FPS and MQTT/FSM remain independent.
- WebUI preview startup reuses the native resolution already cached by the
  continuously running recognition source, avoiding a redundant RTSP `ffprobe`
  and its multi-second/tunnel timeout whenever an operator presses View.
- Explicit Linux GRAY8 recognition supplies an immediate live bootstrap image while the
  independent color decoder waits for an HEVC keyframe; supported cameras also
  use aggressive FFmpeg probe settings with automatic standard-start fallback.

### Validation

- Phase-6 camera-module checkpoint: 390 tests passed, Ruff passed and all
  Python sources compiled successfully on the Windows development baseline.
- Stage-7 checkpoint: 403 tests passed; Ubuntu VAAPI GRAY8, on-demand BGR
  preview, 30-frame/10-ROI matcher validation and the initial production soak
  completed without reconnects, MQTT errors or false occupied states.
- Native-rate capture checkpoint: 406 tests passed, Ruff passed and all Python
  sources compiled successfully on the Windows development baseline.

## [0.9.0] - 2026-08-21

### Added

- Pipeline nhận diện nhiều camera với latest-frame buffering, ROI nhiều vùng,
  so khớp bit một phần và FSM trạng thái kho an toàn.
- Native C++ AprilTag bridge cho Linux và Windows; backend Linux dùng
  `dlopen(libapriltag.so)` và giải phóng GIL trong hot path.
- WebUI phân quyền Operator/Administrator, SSE cập nhật trạng thái, preview theo
  nhu cầu, lịch sử từng ô và bằng chứng ảnh.
- MQTT contract `WAREHOUSE_STATUS_V1` và `WAREHOUSE_ALERTS_V1` với topic JSON,
  bit và cảnh báo theo sự kiện.
- Dịch vụ systemd tự khởi động sau reboot và tự restart trên Ubuntu.
- Lịch sử tự hiệu chỉnh vị trí ROI và lịch sử trạng thái ô có chính sách dọn dữ
  liệu theo thời gian/dung lượng.

### Changed

- Preview chất lượng cao chạy theo toàn bộ FPS nguồn; JPEG dùng TurboJPEG khi
  có và tự fallback về OpenCV.
- Linux là nền tảng production chính; Windows giữ vai trò phát triển và bản
  portable.
- Dependency production được khóa trong `requirements-production.lock`.

### Safety

- Camera mất kết nối không được diễn giải thành `OCCUPIED`.
- ROI tham chiếu thủ công ở `PENDING_VERIFICATION` không được bỏ phiếu trạng
  thái cho đến khi camera xác nhận đúng mã thật.
- MQTT mã hóa riêng `EMPTY`, `OCCUPIED`, `UNKNOWN` và `FAULT`, tránh coi trạng
  thái chưa xác định là ô trống.

### Validation

- Baseline Windows: 380 kiểm thử đạt, coverage 83%, Ruff đạt.
- Baseline Ubuntu và điều kiện đo được lưu tại
  [`docs/performance-baseline.md`](docs/performance-baseline.md).

## [0.1.0] - Baseline ban đầu

- Mốc mã nguồn ban đầu được giữ bằng Git tag `v0.1.0-baseline`.
