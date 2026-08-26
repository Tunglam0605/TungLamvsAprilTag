#!/usr/bin/env bash
# ==============================================================================
# TungLam AprilTag WebUI - Script Sao Lưu Cấu Hình (Backup Configuration)
# ==============================================================================
set -Eeuo pipefail

BACKUP_DIR="${1:-./tunglam_backup_$(date +%Y%m%d_%H%M%S)}"
INSTALL_DIR="/opt/tunglam-apriltag"
CONFIG_DIR="/etc/tunglam-apriltag"

echo "[INFO] Đang tạo thư mục sao lưu: ${BACKUP_DIR}"
mkdir -p "${BACKUP_DIR}"

if [[ -f "${CONFIG_DIR}/webui.env" ]]; then
    cp -a "${CONFIG_DIR}/webui.env" "${BACKUP_DIR}/webui.env"
    echo "[INFO] Đã sao lưu token bảo mật: webui.env"
fi

if [[ -f "${INSTALL_DIR}/config/monitoring.toml" ]]; then
    cp -a "${INSTALL_DIR}/config/monitoring.toml" "${BACKUP_DIR}/monitoring.toml"
    echo "[INFO] Đã sao lưu file cấu hình camera: monitoring.toml"
fi

if [[ -d "${INSTALL_DIR}/data" ]]; then
    cp -a "${INSTALL_DIR}/data" "${BACKUP_DIR}/data" 2>/dev/null || true
    echo "[INFO] Đã sao lưu dữ liệu local: data/"
fi

echo "=========================================================================="
echo "  SAO LƯU THÀNH CÔNG TẠI: ${BACKUP_DIR}"
echo "=========================================================================="
