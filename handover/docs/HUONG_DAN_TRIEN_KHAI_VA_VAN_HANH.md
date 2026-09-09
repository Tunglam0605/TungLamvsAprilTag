# TÀI LIỆU HƯỚNG DẪN TRIỂN KHAI VÀ VẬN HÀNH HỆ THỐNG VISION APRILTAG
*(Tài liệu lưu hành nội bộ)*

**Hệ thống:** Warehouse AprilTag Vision Monitoring System  
**Phiên bản:** v0.9.0  
**Ngày phát hành:** 26/08/2026  

---

## 1. Giới thiệu tổng quan hệ thống

Hệ thống **Vision AprilTag** là giải pháp phần mềm thị giác máy tính công nghiệp phục vụ việc tự động giám sát, nhận diện vị trí và trạng thái ô kệ kho hàng theo thời gian thực (Warehouse Slot Occupancy & Relocation Tracking).

Hệ thống được thiết kế để tích hợp trực tiếp vào hệ thống quản lý kho WCS/WMS/FMS, vận hành liên tục 24/7 với độ ổn định cao, độ trễ cực thấp và khả năng tự động cách ly, phục hồi khi có sự cố.

### Các tính năng cốt lõi:
- **Xử lý đa luồng camera RTSP đồng thời:** Hỗ trợ tăng tốc giải mã phần cứng GPU qua VAAPI kết hợp cơ chế CPU fallback linh hoạt.
- **Lõi nhận diện C++ Native siêu tốc:** Tích hợp bộ giải thuật C++ Native AprilTag Detector kết hợp cơ chế Partial Bit Matching cho độ trễ detector chỉ **0.01 ms**.
- **Bộ lọc chống nhiễu hai chiều 2.0s (Dual-sided Debounce Filter):** Chống nhiễu quang học, rung lắc và che khuất tạm thời; yêu cầu trạng thái ổn định liên tục 2.0 giây cho cả chiều EMPTY $\to$ OCCUPIED và OCCUPIED $\to$ EMPTY.
- **Chụp ảnh bằng chứng lịch sử đồng bộ (Synchronized Evidence Capture):** Chụp ảnh bằng chứng chính xác tại thời điểm xác nhận chuyển trạng thái gửi MQTT, hỗ trợ Multi-Camera Fallback đảm bảo 100% không sót ảnh.
- **Cơ chế phân quyền chặt chẽ (RBAC):** Tách biệt quyền Vận hành (`Operator`) và quyền Quản trị Camera/Kho (`Camera Admin`).
- **Giao diện WebUI Realtime:** Cập nhật trạng thái tức thời qua Server-Sent Events (SSE), hỗ trợ xem trực tiếp Fullscreen từng luồng camera và vẽ overlay bounding box.
- **Tích hợp WCS / FMS qua MQTT:** Đẩy dữ liệu trạng thái ô kho và cảnh báo bất thường liên tục về máy chủ MQTT trung tâm (`wcs.aubot.vn`).
- **Kiểm định độ bền công nghiệp 72h+:** Đã vượt qua kiểm thử độ bền thực tế hơn 91 giờ liên tục không crash, không rò rỉ bộ nhớ.

---

## 2. Yêu cầu hệ thống phần cứng và môi trường

| Thành phần | Cấu hình tối thiểu | Cấu hình khuyến nghị |
| :--- | :--- | :--- |
| **Hệ điều hành** | Ubuntu 20.04 LTS / 22.04 LTS | Ubuntu 22.04 LTS / 24.04 LTS (x86_64) |
| **CPU** | Intel Core i3 / AMD Ryzen 3 (4 Cores) | Intel Core i5 / AMD Ryzen 5 (8 Cores trở lên) |
| **RAM** | 8 GB | 16 GB |
| **GPU / Acceleration** | Intel HD Graphics / Intel QuickSync / VAAPI | Intel UHD/Iris Graphics hỗ trợ VAAPI |
| **Ổ cứng** | 30 GB SSD còn trống | 60 GB NVMe SSD |
| **Mạng (Network)** | LAN Gigabit (1000 Mbps) kết nối mạng camera | LAN Gigabit riêng biệt cho camera RTSP |

---

## 3. Hướng dẫn triển khai tự động trên máy Ubuntu mới

### Bước 1: Sao chép gói cài đặt lên máy chủ
Copy file `tunglam-apriltag-ubuntu-v0.9.0.tar.gz` (trong thư mục `packages/`) lên máy chủ Ubuntu qua lệnh `scp` hoặc USB:
```bash
scp packages/tunglam-apriltag-ubuntu-v0.9.0.tar.gz aubot@<IP_MAY_UBUNTU>:~/
```

### Bước 2: Giải nén gói cài đặt
Truy cập SSH vào máy Ubuntu và giải nén:
```bash
tar -xzf tunglam-apriltag-ubuntu-v0.9.0.tar.gz
cd tunglam-apriltag-ubuntu-v0.9.0
```

### Bước 3: Chạy script cài đặt tự động
```bash
sudo chmod +x install_ubuntu.sh
sudo ./install_ubuntu.sh
```

**Quá trình cài đặt tự động thực hiện:**
1. Cài đặt các gói hệ thống APT (`ffmpeg`, `python3-venv`, `libturbojpeg`, `libva2`, `build-essential`,...).
2. Thiết lập user `aubot` và cấp quyền truy cập phần cứng GPU (`video`, `render`).
3. Khởi tạo môi trường ảo Python tại `/opt/tunglam-apriltag/.venv` và cài đặt các thư viện tiêu chuẩn.
4. Tự động biên dịch lõi C++ Native Detector (`_native_detector`).
5. Tạo mã Token bảo mật ngẫu nhiên tại `/etc/tunglam-apriltag/webui.env` với quyền `600`.
6. Đăng ký và kích hoạt dịch vụ `systemd` tự khởi động cùng máy tính (`tunglam-apriltag.service`).

---

## 4. Hướng dẫn cấu hình hệ thống

### 4.1. Cấu hình Camera và Vị trí Ô Kho
File cấu hình chính: `/opt/tunglam-apriltag/config/monitoring.toml`

Để chỉnh sửa cấu hình:
```bash
sudo nano /opt/tunglam-apriltag/config/monitoring.toml
```

**Các mục cấu hình chính trong file:**
1. **`[warehouse]`**: Khai báo số hàng (`rows`), số cột (`columns`), họ tag (`family = "tag36h11"`).
2. **`[[cameras]]`**:
   - `id`: Mã định danh camera (duy nhất, ví dụ: `cam-kho-1`).
   - `source`: Đường dẫn RTSP stream (ví dụ: `rtsp://admin:Pass@192.168.1.142:554/cam/realmonitor?channel=1&subtype=0`).
   - `fps`: Tốc độ khung hình (khuyến nghị 15).
   - `performance_mode`: Chế độ hiệu năng (`auto`, `balanced`, `high_fps`).
3. **`[integration.mqtt]`**: Cấu hình kết nối MQTT Broker (`host = "wcs.aubot.vn"`, Port, Topics).

Sau khi chỉnh sửa cấu hình, khởi động lại dịch vụ:
```bash
sudo systemctl restart tunglam-apriltag.service
```

### 4.2. Xem và đổi Token đăng nhập WebUI
File chứa Token bảo mật: `/etc/tunglam-apriltag/webui.env`
```bash
sudo cat /etc/tunglam-apriltag/webui.env
```
Hệ thống thiết lập sẵn 2 mã Token mặc định:
- **`APRILTAG_WEBUI_TOKEN`**: **`1231`** — Dùng cho nhân viên vận hành (`Operator` - quyền xem trạng thái, xem camera, lịch sử ô kho).
- **`APRILTAG_CAMERA_ADMIN_TOKEN`**: **`123123`** — Dùng cho kỹ sư quản trị (`Admin` - quyền cấu hình camera, vẽ ROI, đổi thông số kho, cấu hình MQTT).

*(Nếu muốn thay đổi mã token, chỉ cần sửa file `/etc/tunglam-apriltag/webui.env` và chạy `sudo systemctl restart tunglam-apriltag.service`)*.

---

## 5. Hướng dẫn vận hành và giám sát hàng ngày

### 5.1. Truy cập WebUI
Mở trình duyệt Web (Chrome / Edge / Firefox) và truy cập:
`http://<IP_MAY_UBUNTU>:8080`

Đăng nhập bằng mã Token tương ứng với vai trò (`Operator` hoặc `Admin`).

### 5.2. Các chức năng trên giao diện:
1. **Tab Giám Sát Kho (Warehouse Grid):**
   - Hiển thị ma trận ô kệ kho thời gian thực.
   - Màu sắc trạng thái:
     - 🟢 **Xanh lá (EMPTY):** Ô kho trống, tag nhìn thấy rõ ràng.
     - 🔵 **Xanh dương (OCCUPIED):** Có pallet/hàng đặt trên ô (che khuất tag).
     - 🟡 **Vàng (MISALIGNED):** Tag bị lệch góc hoặc biến dạng vượt ngưỡng.
     - ⚪ **Xám (UNKNOWN):** Mất tín hiệu camera hoặc chưa xác định.
2. **Tab Danh Sách Camera:**
   - Xem trực tiếp video từ các camera giám sát.
   - Bấm nút **Fullscreen (Toàn màn hình)** để phóng to từng camera.
   - Bật/Tắt hiển thị khung nhận diện tag (Bounding Box & Corner Coordinates).
3. **Tab Cấu hình & ROI (Yêu cầu quyền Admin):**
   - Tinh chỉnh vùng nhận diện (ROI) cho từng ô kệ trực tiếp trên video.
   - Quản lý thông số phát hiện tag và thử nghiệm độ nhạy.
4. **Xem Lịch Sử Ô Kho (Slot History & Evidence):**
   - Click trực tiếp vào từng ô trên ma trận để xem lịch sử chuyển trạng thái.
   - Bấm vào sự kiện để xem ảnh chụp bằng chứng thực tế tại đúng thời điểm ô chuyển sang `EMPTY` hoặc `OCCUPIED`.

### 5.3. Cơ chế chống nhiễu chuyển trạng thái (Dual-sided Debounce Filter)
Để đảm bảo tín hiệu gửi tới WCS/FMS qua MQTT hoàn toàn chuẩn xác và không bị rung giật (glitch), hệ thống áp dụng cơ chế lọc chống nhiễu hai chiều:
1. **Chuyển từ EMPTY $\to$ OCCUPIED (Đặt hàng vào ô):**
   - Khi hàng hóa/pallet che khuất mã tag, hệ thống kích hoạt bộ đếm thời gian `2.0 giây`.
   - Toàn bộ camera quan sát ô đó phải liên tục không nhìn thấy tag trong suốt 2.0s thì hệ thống mới chốt trạng thái `OCCUPIED`.
2. **Chuyển từ OCCUPIED $\to$ EMPTY (Lấy hàng ra khỏi ô):**
   - Khi pallet được nhấc đi và mã tag lộ ra, hệ thống yêu cầu mã tag phải được nhận diện rõ ràng và liên tục trong `2.0 giây`.
   - Nếu trong khoảng 2.0s này có người/xe đi qua che khuất tạm thời hoặc tag bị chập chờn, bộ đếm thời gian sẽ **tự động hủy ngay lập tức** và duy trì trạng thái `OCCUPIED`.
   - Cơ chế này loại bỏ 100% rủi ro báo sai ô trống khi hàng hóa chỉ bị xê dịch nhẹ hoặc có vật cản di chuyển ngang qua.

### 5.4. Cơ chế chụp ảnh bằng chứng lịch sử (Synchronized Evidence Capture)
- **Đồng bộ thời điểm:** Ảnh chụp bằng chứng được ghi nhận chính xác tại thời điểm trạng thái ô kho được xác nhận thành công và đủ điều kiện xuất bản lên MQTT.
- **Dự phòng đa camera (Multi-Camera Fallback):**
  1. Ưu tiên 1: Chụp từ camera vừa hoàn thành việc xác nhận trạng thái ô kho.
  2. Ưu tiên 2: Nếu camera trên bận hoặc chưa có frame mới, tự động lấy ảnh từ camera phụ khác cùng quan sát ô kho đó.
  3. Ưu tiên 3: Tự động fallback sang bất kỳ camera nào đang online trong hệ thống.
- Nhờ cơ chế này, toàn bộ sự kiện lịch sử đều đảm bảo có ảnh chụp thực tế kèm theo metadata chẩn đoán, không bao giờ bị mất hoặc thiếu ảnh.

---

## 6. Các lệnh quản trị dịch vụ (System Administrator Cheatsheet)

| Tác vụ | Lệnh thực hiện |
| :--- | :--- |
| **Xem trạng thái hoạt động** | `sudo systemctl status tunglam-apriltag.service` |
| **Khởi động lại dịch vụ** | `sudo systemctl restart tunglam-apriltag.service` |
| **Dừng dịch vụ** | `sudo systemctl stop tunglam-apriltag.service` |
| **Xem log trực tiếp** | `sudo journalctl -u tunglam-apriltag.service -f` |
| **Xem 100 dòng log gần nhất** | `sudo journalctl -u tunglam-apriltag.service -n 100 --no-pager` |
| **Sao lưu cấu hình** | `sudo ./scripts/backup_config.sh` |
| **Phục hồi cấu hình** | `sudo ./scripts/restore_config.sh <THU_MUC_BACKUP>` |

---

## 7. Xử lý sự cố thường gặp (Troubleshooting)

### 1. Camera báo trạng thái "Mất kết nối" (State: Error / Reconnecting)
- **Nguyên nhân:** Camera mất nguồn, đứt cáp mạng LAN, hoặc sai tài khoản/mật khẩu RTSP.
- **Cách xử lý:** 
  1. Kiểm tra lệnh ping tới IP camera: `ping <IP_CAMERA>`.
  2. Kiểm tra luồng RTSP bằng ffprobe: `ffprobe -rtsp_transport tcp "rtsp://..."`.
  3. Kiểm tra thông tin đăng nhập trong file `monitoring.toml`.

### 2. Không truy cập được WebUI qua cổng 8080
- **Nguyên nhân:** Dịch vụ chưa chạy hoặc bị chặn bởi Firewall (ufw).
- **Cách xử lý:**
  1. Kiểm tra dịch vụ: `sudo systemctl status tunglam-apriltag.service`.
  2. Mở cổng firewall: `sudo ufw allow 8080/tcp`.

### 3. Giao diện Web báo lỗi "Authentication Required"
- **Nguyên nhân:** Hết hạn phiên đăng nhập hoặc nhập sai Token.
- **Cách xử lý:** Đăng xuất và nhập lại chính xác mã Token trong `/etc/tunglam-apriltag/webui.env`.
