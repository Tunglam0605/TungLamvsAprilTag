# Changelog

Mọi thay đổi đáng chú ý của TungLamvsAprilTag được ghi trong file này. Dự án sử
dụng Semantic Versioning; bản `0.x` vẫn là pilot và có thể thay đổi contract nếu
được ghi rõ trong release note.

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
