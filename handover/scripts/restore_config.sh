#!/usr/bin/env bash
# ==============================================================================
# TungLam AprilTag WebUI - Script Phục Hồi Cấu Hình (Restore Configuration)
# ==============================================================================
set -Eeuo pipefail

BACKUP_DIR="${1:-}"
INSTALL_DIR="/opt/tunglam-apriltag"
CONFIG_DIR="/etc/tunglam-apriltag"

if [[ -z "${BACKUP_DIR}" || ! -d "${BACKUP_DIR}" ]]; then
    echo "[ERROR] Vui lòng chỉ định thư mục sao lưu: sudo ./restore_config.sh <DUONG_DAN_THU_MUC_BACKUP>" >&2
    exit 1
fi

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    echo "[ERROR] Vui lòng chạy phục hồi với quyền sudo/root: sudo ./restore_config.sh <DUONG_DAN>" >&2
    exit 1
fi

echo "[INFO] Đang phục hồi từ ${BACKUP_DIR}..."

if [[ -f "${BACKUP_DIR}/webui.env" ]]; then
    mkdir -p "${CONFIG_DIR}"
    cp -a "${BACKUP_DIR}/webui.env" "${CONFIG_DIR}/webui.env"
    chown root:root "${CONFIG_DIR}/webui.env"
    chmod 600 "${CONFIG_DIR}/webui.env"
    echo "[INFO] Đã phục hồi ${CONFIG_DIR}/webui.env"
fi

if [[ -f "${BACKUP_DIR}/monitoring.toml" ]]; then
    mkdir -p "${INSTALL_DIR}/config"
    cp -a "${BACKUP_DIR}/monitoring.toml" "${INSTALL_DIR}/config/monitoring.toml"
    chown -R aubot:aubot "${INSTALL_DIR}/config" 2>/dev/null || true
    echo "[INFO] Đã phục hồi ${INSTALL_DIR}/config/monitoring.toml"
fi

if [[ -d "${BACKUP_DIR}/data" ]]; then
    mkdir -p "${INSTALL_DIR}/data"
    cp -a "${BACKUP_DIR}/data/." "${INSTALL_DIR}/data/"
    chown -R aubot:aubot "${INSTALL_DIR}/data" 2>/dev/null || true
    echo "[INFO] Đã phục hồi ${INSTALL_DIR}/data"
fi

systemctl restart tunglam-apriltag.service 2>/dev/null || true
echo "=========================================================================="
echo "  PHỤC HỒI CẤU HÌNH THÀNH CÔNG VÀ ĐÃ KHỞI ĐỘNG LẠI DỊCH VỤ!"
echo "=========================================================================="
