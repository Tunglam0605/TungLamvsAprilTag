# Live Monitor — Hai mật khẩu, hai cấp quyền và quản trị camera (thiết kế)

Ngày: 2026-10-26. Trạng thái: Chờ chủ dự án duyệt trước khi sửa code.

## Mục đích
Live 8080 có hai cấp truy cập rõ như Warehouse 8081: Người xem (operator) và Quản trị viên (admin). Không làm lộ thông tin kết nối camera cho người xem, nhưng người xem vẫn dùng PTZ. Quản trị viên được thêm/sửa/xóa/cài đặt và bật/tắt camera Live.

## Hiện trạng đã xác minh
- Backend Live đã sử dụng hai secret cấu hình hiện có: `APRILTAG_WEBUI_TOKEN` và `APRILTAG_CAMERA_ADMIN_TOKEN`; không cần tạo pass mặc định mới.
- Giao diện một ô mật khẩu chung; chỉ ẩn nút bật/tắt engine nếu không phải admin. Không có trang cấu hình Live.
- `GET /api/cameras` Live trả về id, label, ptz_enabled; các lệnh PTZ cho tài khoản đăng nhập, phù hợp yêu cầu mới.
- `LiveMonitorService` có danh sách camera theo role `live_monitor`, `CameraMonitorManager.replace_config` có thể giữ worker không đổi và thay worker bị ảnh hưởng; `save_monitoring_config` tạo backup và ghi TOML atomically.
- Production dùng hai systemd service và tách config; Warehouse 8081 phải bất biến.

## Quyền
| Khả năng | Operator / Xem | Admin / Quản trị |
| --- | --- | --- |
| Xem video, bố cục, chọn camera hiển thị và chất lượng | Có | Có |
| PTZ quay/nghiêng/zoom và dừng PTZ | Có | Có |
| Dừng phát hình tại trình duyệt (không tắt worker camera) | Có | Có |
| Xem thông tin kết nối RTSP/ONVIF, thông số cài đặt nhạy cảm | Không | Có |
| Thêm/sửa/xóa camera, cấu hình nguồn, FPS, ONVIF, bật/tắt worker | Không | Có |
| Bật/tắt engine Live | Không | Có |
| Sửa Warehouse, slot, SQLite, MQTT | Không | Không |

## Giải pháp chọn: Đồng bộ trải nghiệm nâng quyền Warehouse
1. Đăng nhập người xem bằng mật khẩu operator. Trang Live hiển thị huy hiệu “Đang xem”.
2. Người xem mở “Quản trị” và nhập mật khẩu admin để nâng quyền trong phiên; không thay mật khẩu operator đang lưu trên máy chủ.
3. Backend cung cấp danh tính/role, cấp khóa quyền admin, hết hạn theo session và trả về operator. UI xóa mọi dữ liệu cấu hình nhạy cảm khỏi DOM/bộ nhớ khi khóa/hết hạn/logout.
4. Nút “Cấu hình camera” và form quản lý chỉ hiện với admin; chỉ admin được gọi API xem/sửa cấu hình. Backend xác thực quyền tại từng endpoint, không dựa vào ẩn nút.
5. API xem thông thường chỉ trả id/label/trạng thái/PTZ, không bao giờ trả RTSP URL, username, password, ONVIF credential, token hoặc cấu hình riêng.
6. Admin thêm/sửa/xóa/switch enabled trong `config/live.toml` qua bộ validate whitelist; bắt buộc `role=live_monitor`, không chạm camera Warehouse, không cho cập nhật các phần `warehouse`/`slots`/`integration`.
7. Mỗi lần lưu: kiểm tra input, tạo snapshot/backup, lưu atomically, cập nhật `LiveMonitorService` và dùng `manager.replace_config` chỉ thay worker liên quan nếu engine đang chạy; có rollback khi apply thất bại.
8. Không thay đổi secret hiện có hoặc service Warehouse; triển khai qua release Live 8080 riêng sau khi unit/API tests và nghiệm thu.

## Cách khác đã cân nhắc
- Hai màn đăng nhập độc lập theo vai trò: ít logic nâng quyền hơn nhưng trải nghiệm khác Warehouse và buộc logout để đổi vai trò. Không chọn.
- Dùng UI quản trị Warehouse để chỉnh Live camera: xung đột ranh giới sở hữu và config/service độc lập; không chọn.

## Kiểm thử chấp nhận
- Operator login và PTZ thành công, nhưng API đọc thông tin nguồn cấu hình/POST sửa/xóa/tắt camera và engine trả 403; không rò rỉ RTSP/token trong API, DOM hoặc lỗi.
- Admin mở khóa, xem cài đặt, thêm/sửa/tắt/bật/xóa camera Live; dữ liệu lưu sau restart; worker không thay đổi không bị restart.
- Khóa quyền / admin session expiry hủy dữ liệu config ở frontend, các thao tác admin bị từ chối ở backend ngay lập tức.
- Test config sai, trùng ID, camera role sai, save lỗi, hot-reload lỗi, backup/rollback; Warehouse 8081 giữ PID, 25 ô, MQTT và SQLite không đổi.
- Thử nhiều camera Live, PTZ, FPS & frame age trước/sau; không tự nhận 25–30 FPS khi chưa đo.

## Phạm vi không làm
- Không đổi luồng nhận diện kho, MQTT, schema SQLite hoặc camera Warehouse.
- Không cấp quyền người xem bật/tắt worker hoặc xem mật khẩu/URL camera.
- Không tự cập nhật production trước khi đạt test và được duyệt cutover.
