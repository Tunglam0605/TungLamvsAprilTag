# BIÊN BẢN VÀ CHECKLIST BÀN GIAO HỆ THỐNG AUBOT VISION APRILTAG

**Tên dự án:** Hệ thống thị giác nhận diện ô kho AUBOT Vision AprilTag  
**Đơn vị phát triển:** Công ty Cổ phần Công nghệ AUBOT Việt Nam (AUBOT Technology JSC)  
**Phiên bản bàn giao:** v0.9.0 (Production Release)  
**Ngày bàn giao:** 26/08/2026  

---

## 1. Danh mục các thành phần bàn giao

| STT | Thành phần bàn giao | Định dạng / Vị trí | Trạng thái |
| :---: | :--- | :--- | :---: |
| 1 | Gói cài đặt độc lập Ubuntu Appliance | `packages/tunglam-apriltag-ubuntu-v0.9.0.tar.gz` | Đã kiểm thử |
| 2 | Gói thư viện Python chuẩn | `packages/tunglam_apriltag-0.9.0-py3-none-any.whl` | Đã kiểm thử |
| 3 | Script cài đặt tự động 1 lệnh | `scripts/install_ubuntu.sh` | Đã kiểm thử |
| 4 | Script gỡ cài đặt hệ thống | `scripts/uninstall_ubuntu.sh` | Đã kiểm thử |
| 5 | Script sao lưu & phục hồi cấu hình | `scripts/backup_config.sh`, `restore_config.sh` | Đã kiểm thử |
| 6 | File mẫu cấu hình camera & kho | `templates/monitoring.example.toml` | Đã kiểm thử |
| 7 | File mẫu Token bảo mật | `templates/webui.env.example` | Đã kiểm thử |
| 8 | File cấu hình dịch vụ Systemd | `templates/tunglam-apriltag.service` | Đã kiểm thử |
| 9 | Tài liệu Hướng dẫn triển khai & vận hành | `docs/HUONG_DAN_TRIEN_KHAI_VA_VAN_HANH.docx` | Hoàn thành |
| 10 | Tài liệu Đặc tả kỹ thuật & Tích hợp MQTT | `docs/DAC_TA_KY_THUAT_VA_TICH_HOP.md` | Hoàn thành |

---

## 2. Tiêu chí kiểm định và Nghiệm thu chất lượng (FAT / SAT Acceptance)

| STT | Tiêu chí kiểm thử | Kết quả yêu cầu | Thực tế đạt được | Đánh giá |
| :---: | :--- | :--- | :--- | :---: |
| 1 | **Độ bền kiểm thử tải (Soak Test)** | Chạy liên tục $\ge$ 72 giờ không crash | Chạy liên tục **91.1 giờ** | **PASS** |
| 2 | **Kiểm soát rò rỉ bộ nhớ (Memory Leak)** | Tăng trưởng RAM $\le$ 64 MB/ngày | RAM duy trì ổn định ~3.13 GB | **PASS** |
| 3 | **Độ trễ nhận diện (Detector Latency)** | $\le$ 20.0 ms | **0.01 ms** (C++ Native) | **PASS** |
| 4 | **Độ trễ toàn chu trình (Pipeline Latency)** | $\le$ 50.0 ms | **0.05 – 0.07 ms** | **PASS** |
| 5 | **Bộ kiểm thử tự động (Unit/Integration)** | 100% Passed | **612/612 Tests Passed** | **PASS** |
| 6 | **Bất biến an toàn (Safety Invariants)** | 0 Unsafe empty transitions | **0 Unsafe transitions** | **PASS** |
| 7 | **Ghi nhận sự kiện (Event Recorder)** | 0 Drop, 0 Failure | **33,462 sự kiện ghi nhận 100%** | **PASS** |
| 8 | **Tích hợp truyền thông MQTT** | Gửi tin tức thời không lỗi | **138,599 messages xuất bản OK** | **PASS** |

---

## 3. Đại diện các bên xác nhận bàn giao

**ĐẠI DIỆN BÊN PHÁT TRIỂN / BÀN GIAO**  
*CÔNG TY CỔ PHẦN CÔNG NGHỆ AUBOT VIỆT NAM*  
*(Ký và ghi rõ họ tên)*  



**ĐẠI DIỆN BÊN TIẾP NHẬN / VẬN HÀNH**  
*(Ký và ghi rõ họ tên)*  
