# ĐẶC TẢ KỸ THUẬT VÀ TÍCH HỢP HỆ THỐNG VISION APRILTAG
*(Tài liệu lưu hành nội bộ)*

**Hệ thống:** Warehouse AprilTag Vision Monitoring System  
**Phiên bản:** v0.9.0  

---

## 1. Thông tin giao tiếp mạng & Cổng dịch vụ (Network & Ports)

| Cổng (Port) | Giao thức | Hướng | Mô tả chức năng |
| :--- | :--- | :--- | :--- |
| **8080** | HTTP / SSE | Inbound | Cung cấp giao diện WebUI và REST API cho Client / Trình duyệt. |
| **554** | RTSP / TCP | Outbound | Kết nối thu nhận luồng video H.264/H.265 từ Camera IP. |
| **1883** | MQTT / TCP | Outbound | Xuất bản dữ liệu ô kho và cảnh báo về máy chủ WCS / FMS trung tâm. |

---

## 2. Đặc tả giao thức tích hợp MQTT

Hệ thống xuất bản dữ liệu định kỳ (mặc định mỗi **0.2 giây** hoặc khi có thay đổi trạng thái) lên MQTT Broker theo 3 Topic chính:

### 2.1. Topic Trạng Thái Chi Tiết (JSON Format)
- **Topic:** `warehouse/vision/<company_id>/<site_id>/<warehouse_id>/status/json`
- **Mẫu dữ liệu:**
```json
{
  "timestamp": 1787725714.062,
  "company_id": "aubot",
  "site_id": "hanoi",
  "warehouse_id": "kho-chinh-1",
  "warehouse_name": "Kho chính 1",
  "rows": 2,
  "columns": 5,
  "summary": {
    "empty": 8,
    "occupied": 2,
    "unknown": 0,
    "fault": 0,
    "misaligned": 0
  },
  "slots": [
    {
      "id": "R01C01",
      "row": 1,
      "col": 1,
      "state": "EMPTY",
      "tag_id": 0,
      "decision_margin": 45.2,
      "confidence": 0.98,
      "last_updated_at": 1787725713.85
    }
  ]
}
```

### 2.2. Topic Trạng Thái Rút Gọn (Binary Bitmask Format)
- **Topic:** `warehouse/vision/<company_id>/<site_id>/<warehouse_id>/status/bits`
- **Định dạng:** Chuỗi byte/bit nhị phân thể hiện trạng thái `0` (EMPTY) hoặc `1` (OCCUPIED) của từng ô kho theo thứ tự index, tối ưu băng thông cho PLC / AGV Controller.

### 2.3. Topic Cảnh Báo Bất Thường (Alerts Format)
- **Topic:** `warehouse/vision/<company_id>/<site_id>/<warehouse_id>/alerts/json`
- **Nội dung:** Phát sinh sự kiện khi phát hiện ô kệ lệch vị trí (`MISALIGNED`), camera mất tín hiệu hoặc lỗi bộ nhớ.

---

## 3. Đặc tả REST API cốt lõi

Tất cả các API yêu cầu Cookie Session hoặc Header xác thực `X-WebUI-Token` / `X-Camera-Admin-Token`.

| Endpoint | Method | Quyền | Chức năng |
| :--- | :--- | :--- | :--- |
| `/api/auth/login` | POST | Public | Xác thực đăng nhập bằng Token (`{"token": "..."}`) |
| `/api/status` | GET | Operator | Lấy toàn bộ trạng thái camera, FPS, độ trễ và ma trận kho |
| `/api/v1/metrics` | GET | Operator | Lấy số liệu giám sát CPU, RAM, Uptime, Event Recorder |
| `/api/config` | GET | Operator | Đọc cấu hình kho và camera hiện tại |
| `/api/config` | POST | Admin | Cập nhật cấu hình camera, ROI và thông số kho |
| `/api/integration` | GET/POST | Admin | Đọc và cấu hình kết nối MQTT / WCS |
| `/api/stream/events` | GET | Operator | Luồng SSE nhận cập nhật trạng thái ô kho thời gian thực |
| `/api/camera/<id>/preview.mjpg` | GET | Operator | Luồng xem trực tiếp Motion JPEG chất lượng tối ưu |
| `/api/warehouse/slots/<id>/history` | GET | Operator | Lấy danh sách lịch sử chuyển trạng thái của ô kho |
| `/api/warehouse/slots/events/<id>/image.jpg` | GET | Operator | Tải ảnh chụp bằng chứng thực tế của sự kiện ô kho |

---

## 4. Kiến trúc lõi C++ Native Detector

File mã nguồn C++: `native/native_detector.cpp`
- **Cơ chế:** Tương tác trực tiếp với bộ thư viện `libapriltag` qua dynamic symbol loading.
- **Tối ưu hóa:**
  - Biên dịch với cờ `-std=c++17 -O3 -fvisibility=hidden -fno-exceptions -fno-rtti`.
  - Quản lý bộ nhớ qua capsule Python, giải phóng `zarray_t` và `apriltag_detection_t` ngay sau mỗi frame, ngăn ngừa rò rỉ bộ nhớ.
  - Hỗ trợ giải mã nhanh `bgr24` và `grayscale` kết hợp tăng tốc giải mã JPEG qua `libturbojpeg`.

---

## 5. Đặc tả bộ lọc trạng thái FSM và Chụp ảnh bằng chứng

### 5.1. Tham số thời gian máy trạng thái (Occupancy FSM Timing)
Hệ thống sử dụng Finite State Machine (FSM) lọc chống nhiễu quang học hai chiều với các ngưỡng thời gian:
- **`occupied_confirm_s = 2.0s`:** Thời gian mất dấu liên tục trên tất cả các camera để xác nhận từ `EMPTY` sang `OCCUPIED`.
- **`empty_confirm_s = 2.0s`:** Thời gian nhận diện liên tục và ổn định của mã tag để xác nhận từ `OCCUPIED` sang `EMPTY`. Nếu tag bị che hoặc mất dấu trong khoảng 2.0s này, bộ đếm tự hủy ngay và giữ nguyên `OCCUPIED`.
- **`dwell_debounce_s = 1.0s`:** Ngưỡng lọc chuyển tiếp giữa các camera cùng quan sát một ô kho nhằm chống dao động khung hình.

### 5.2. Chụp ảnh bằng chứng và Dự phòng camera (Evidence Capture Contract)
- **Đồng bộ thời điểm:** Ảnh chụp bằng chứng được kích hoạt đồng bộ vào đúng khoảnh khắc trạng thái ô kho được xác nhận chuyển đổi và đủ điều kiện xuất bản lên MQTT.
- **Chuỗi dự phòng camera (Multi-Camera Fallback):**
  1. Camera hoàn tất quan sát (`completing_camera`).
  2. Các camera khác được gán cho cùng ô kho (`other_slot_cameras`).
  3. Bất kỳ camera nào đang hoạt động online (`any_online_camera`).
- **Lưu trữ & Giới hạn dung lượng:** Ảnh được nén JPEG chất lượng 76 (tối đa 1280px) và lưu trữ trong SQLite (`warehouse-slot-history.db`) với cơ chế tự động dọn dẹp sau 7 ngày hoặc khi tổng dung lượng vượt quá 1 GB.

### 5.3. Phục hồi trạng thái khởi động (Initial State Seed Hydration)
Khi dịch vụ khởi động hoặc cấu hình được nạp lại, hệ thống tự động đọc trạng thái xác nhận gần nhất từ cơ sở dữ liệu SQLite để khởi tạo FSM. Điều này ngăn chặn việc xuất bản trạng thái giả hoặc ghi trùng ảnh bằng chứng khi khởi động lại hệ thống.

