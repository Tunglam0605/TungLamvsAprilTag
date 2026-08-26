# Hướng dẫn đóng gói và triển khai TungLam AprilTag trên Ubuntu

Tài liệu này hướng dẫn cách đóng gói và triển khai ứng dụng giám sát kho hàng **TungLam AprilTag WebUI** trên các máy chủ / thiết bị Ubuntu (hỗ trợ Ubuntu 20.04, 22.04, 24.04 LTS).

---

## 1. Cách tạo gói phân phối độc lập (Offline / Standalone Package)

### Trên Windows:
Chạy script PowerShell:
```powershell
.\scripts\build_ubuntu_package.ps1
```

### Trên Linux:
Chạy script bash:
```bash
./scripts/build_ubuntu_package.sh
```

Kết quả sẽ sinh ra file nén độc lập trong thư mục `dist/`:
- `dist/tunglam-apriltag-ubuntu-v0.9.0.tar.gz`

---

## 2. Các bước triển khai lên máy Ubuntu mới

### Bước 1: Sao chép gói phát hành lên máy Ubuntu
Sử dụng `scp` hoặc USB để copy file nén lên máy Ubuntu đích:
```bash
scp dist/tunglam-apriltag-ubuntu-v0.9.0.tar.gz aubot@<IP_MAY_UBUNTU>:~/
```

### Bước 2: Giải nén gói cài đặt
Truy cập SSH vào máy Ubuntu và giải nén:
```bash
tar -xzf tunglam-apriltag-ubuntu-v0.9.0.tar.gz
cd tunglam-apriltag-ubuntu-v0.9.0
```

### Bước 3: Chạy lệnh cài đặt tự động
Chạy installer với quyền `sudo`:
```bash
sudo chmod +x install_ubuntu.sh
sudo ./install_ubuntu.sh
```

Trình cài đặt sẽ tự động:
1. Cài đặt các gói phụ thuộc APT (`ffmpeg`, `python3-venv`, `libturbojpeg`, `libva2`, `build-essential`, ...).
2. Tạo tài khoản người dùng `aubot`, gán quyền truy cập GPU/VAAPI (`video`, `render`).
3. Khởi tạo môi trường ảo Python `/opt/tunglam-apriltag/.venv` và cài đặt locked requirements.
4. Tự động biên dịch Native C++ Extension (`_native_detector`).
5. Tạo mã bảo mật Token tại `/etc/tunglam-apriltag/webui.env`.
6. Cài đặt và kích hoạt dịch vụ `systemd` tự khởi động cùng hệ thống (`tunglam-apriltag.service`).

---

## 3. Quản trị dịch vụ sau khi cài đặt

- **Truy cập giao diện Web:**
  `http://<IP_MAY_UBUNTU>:8080`

- **Kiểm tra trạng thái dịch vụ:**
  ```bash
  sudo systemctl status tunglam-apriltag.service
  ```

- **Xem log thời gian thực:**
  ```bash
  sudo journalctl -u tunglam-apriltag.service -f
  ```

- **Khởi động lại / Dừng dịch vụ:**
  ```bash
  sudo systemctl restart tunglam-apriltag.service
  sudo systemctl stop tunglam-apriltag.service
  ```

- **Xem / Thay đổi Token đăng nhập:**
  ```bash
  sudo cat /etc/tunglam-apriltag/webui.env
  ```

- **Cấu hình camera / vị trí kho:**
  Chỉnh sửa file cấu hình tại:
  ```bash
  sudo nano /opt/tunglam-apriltag/config/monitoring.toml
  sudo systemctl restart tunglam-apriltag.service
  ```

---

## 4. Gỡ cài đặt (Uninstall)

Nếu muốn gỡ bỏ hoàn toàn ứng dụng khỏi hệ thống:
```bash
sudo ./uninstall_ubuntu.sh
```
