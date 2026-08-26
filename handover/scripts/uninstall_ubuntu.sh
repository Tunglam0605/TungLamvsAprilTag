#!/usr/bin/env bash
# ==============================================================================
# TungLam AprilTag WebUI - Uninstaller for Ubuntu
# ==============================================================================
set -Eeuo pipefail

INSTALL_DIR="/opt/tunglam-apriltag"
CONFIG_DIR="/etc/tunglam-apriltag"
SERVICE_NAME="tunglam-apriltag.service"
SOAK_SERVICE="tunglam-apriltag-soak.service"

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    echo "[ERROR] Vui lòng chạy gỡ cài đặt với quyền sudo/root: sudo ./uninstall_ubuntu.sh" >&2
    exit 1
fi

echo "[INFO] Đang dừng và vô hiệu hóa dịch vụ systemd..."
systemctl stop "${SERVICE_NAME}" 2>/dev/null || true
systemctl disable "${SERVICE_NAME}" 2>/dev/null || true
systemctl stop "${SOAK_SERVICE}" 2>/dev/null || true
systemctl disable "${SOAK_SERVICE}" 2>/dev/null || true

rm -f "/etc/systemd/system/${SERVICE_NAME}"
rm -f "/etc/systemd/system/${SOAK_SERVICE}"
systemctl daemon-reload

read -r -p "Bạn có muốn xóa thư mục cài đặt [${INSTALL_DIR}] không? (y/N): " CONFIRM_INSTALL
if [[ "${CONFIRM_INSTALL}" =~ ^[Yy]$ ]]; then
    rm -rf "${INSTALL_DIR}"
    echo "[INFO] Đã xóa ${INSTALL_DIR}"
fi

read -r -p "Bạn có muốn xóa thư mục token/cấu hình [${CONFIG_DIR}] không? (y/N): " CONFIRM_CONFIG
if [[ "${CONFIRM_CONFIG}" =~ ^[Yy]$ ]]; then
    rm -rf "${CONFIG_DIR}"
    echo "[INFO] Đã xóa ${CONFIG_DIR}"
fi

echo "[INFO] Đã gỡ bỏ dịch vụ TungLam AprilTag thành công."
