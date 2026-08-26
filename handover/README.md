# GÓI BÀN GIAO HỆ THỐNG VISION APRILTAG v0.9.0
*(Tài liệu lưu hành nội bộ)*

Thư mục này chứa toàn bộ các file cài đặt, script tự động, file cấu hình mẫu và tài liệu hướng dẫn vận hành để phục vụ triển khai hệ thống **Vision AprilTag** trên các máy chủ Ubuntu mới.

---

## 📂 Cấu trúc thư mục bàn giao

```
handover/
├── README.md                                 # Tóm tắt tổng quan và hướng dẫn nhanh 1 phút
├── packages/                                 # Chứa các gói cài đặt nén độc lập
│   ├── tunglam-apriltag-ubuntu-v0.9.0.tar.gz # [QUAN TRỌNG NHẤT] Gói cài đặt độc lập cho Ubuntu
│   ├── tunglam_apriltag-0.9.0-py3-none-any.whl # Python Wheel package
│   └── tunglam_apriltag-0.9.0.tar.gz         # Python Source tarball
├── scripts/                                  # Các script triển khai & tiện ích
│   ├── install_ubuntu.sh                     # Script cài đặt tự động 1 lệnh trên Ubuntu
│   ├── uninstall_ubuntu.sh                   # Script gỡ cài đặt hệ thống
│   ├── backup_config.sh                      # Script sao lưu cấu hình & token
│   └── restore_config.sh                     # Script phục hồi cấu hình & token
├── templates/                                # File mẫu cấu hình & bảo mật
│   ├── monitoring.example.toml               # Mẫu cấu hình camera và lưới ô kệ kho
│   ├── webui.env.example                     # Mẫu khai báo Token bảo mật
│   ├── tunglam-apriltag.service              # Mẫu Systemd service unit
│   └── journald-appliance.conf               # Mẫu cấu hình giới hạn log hệ thống
└── docs/                                     # Tài liệu hướng dẫn & đặc tả kỹ thuật
    ├── HUONG_DAN_TRIEN_KHAI_VA_VAN_HANH.docx # [Tài liệu Word chuẩn] Hướng dẫn chi tiết
    ├── HUONG_DAN_TRIEN_KHAI_VA_VAN_HANH.md   # [Markdown] Hướng dẫn chi tiết
    ├── DAC_TA_KY_THUAT_VA_TICH_HOP.md        # [Markdown] Đặc tả REST API & MQTT
    └── CHECKLIST_BAN_GIAO.md                 # [Markdown] Biên bản & Checklist nghiệm thu
```

---

## ⚡ Hướng dẫn cài đặt nhanh (Quick Start trong 3 bước)

1. **Copy gói sang máy Ubuntu:**
   ```bash
   scp packages/tunglam-apriltag-ubuntu-v0.9.0.tar.gz aubot@<IP_UBUNTU>:~/
   ```

2. **Giải nén:**
   ```bash
   tar -xzf tunglam-apriltag-ubuntu-v0.9.0.tar.gz
   cd tunglam-apriltag-ubuntu-v0.9.0
   ```

3. **Chạy cài đặt tự động:**
   ```bash
   sudo ./install_ubuntu.sh
   ```

Truy cập WebUI tại: `http://<IP_UBUNTU>:8080`
- **Mã Token Vận hành (Operator):** `1231`
- **Mã Token Quản trị (Admin):** `123123`
*(Các mã token được lưu và có thể thay đổi tại `/etc/tunglam-apriltag/webui.env`)*.
