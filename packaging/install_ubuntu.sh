#!/usr/bin/env bash
# ==============================================================================
# TungLam AprilTag WebUI - Automated Ubuntu Appliance Installer
# Supported OS: Ubuntu 20.04 LTS, 22.04 LTS, 24.04 LTS
# ==============================================================================
set -Eeuo pipefail

INSTALL_DIR="/opt/tunglam-apriltag"
CONFIG_DIR="/etc/tunglam-apriltag"
SERVICE_USER="aubot"
SERVICE_NAME="tunglam-apriltag.service"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Color helpers
C_GREEN="\033[0;32m"
C_YELLOW="\033[1;33m"
C_RED="\033[0;31m"
C_CYAN="\033[0;36m"
C_RESET="\033[0m"

log_info() { echo -e "${C_GREEN}[INFO]${C_RESET} $*"; }
log_warn() { echo -e "${C_YELLOW}[WARN]${C_RESET} $*"; }
log_err()  { echo -e "${C_RED}[ERROR]${C_RESET} $*" >&2; }
log_step() { echo -e "\n${C_CYAN}==>${C_RESET} ${C_GREEN}$*${C_RESET}"; }

# 1. Require root/sudo
if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    log_err "Vui lòng chạy trình cài đặt với quyền sudo/root: sudo ./install_ubuntu.sh"
    exit 1
fi

log_step "1. Kiểm tra môi trường hệ điều hành Ubuntu"
if [[ -f /etc/os-release ]]; then
    . /etc/os-release
    log_info "Hệ điều hành: ${NAME:-Linux} ${VERSION:-}"
else
    log_warn "Không xác định được phiên bản hệ điều hành. Tiếp tục với giả định là Debian/Ubuntu."
fi

# 2. Cài đặt các gói hệ thống APT cần thiết
log_step "2. Cài đặt các gói phụ thuộc hệ thống (APT packages)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends \
    python3 \
    python3-venv \
    python3-pip \
    python3-dev \
    build-essential \
    pkg-config \
    ffmpeg \
    libturbojpeg0-dev \
    libturbojpeg0 \
    libva2 \
    libva-drm2 \
    libva-dev \
    vainfo \
    curl \
    tar \
    gzip \
    coreutils

log_info "Các gói APT hệ thống đã được cài đặt thành công."

# 3. Tạo tài khoản người dùng hệ thống (System User)
log_step "3. Cấu hình người dùng dịch vụ (${SERVICE_USER})"
if ! id -u "${SERVICE_USER}" >/dev/null 2>&1; then
    log_info "Đang tạo người dùng hệ thống: ${SERVICE_USER}"
    useradd -m -s /bin/bash "${SERVICE_USER}"
fi

# Thêm user vào group video và render để hỗ trợ tăng tốc phần cứng VAAPI (GPU Decoding)
for grp in video render; do
    if getent group "${grp}" >/dev/null 2>&1; then
        usermod -aG "${grp}" "${SERVICE_USER}"
        log_info "Đã thêm ${SERVICE_USER} vào nhóm ${grp}."
    fi
done

# 4. Thiết lập thư mục cài đặt /opt/tunglam-apriltag
log_step "4. Thiết lập thư mục cài đặt tại ${INSTALL_DIR}"
mkdir -p "${INSTALL_DIR}"
mkdir -p "${INSTALL_DIR}/config"
mkdir -p "${INSTALL_DIR}/logs"
mkdir -p "${CONFIG_DIR}"

# Sao chép mã nguồn / package vào INSTALL_DIR
if [[ -d "${SCRIPT_DIR}/src" ]]; then
    log_info "Đang triển khai từ thư mục mã nguồn..."
    cp -a "${SCRIPT_DIR}/src" "${INSTALL_DIR}/"
    cp -a "${SCRIPT_DIR}/native" "${INSTALL_DIR}/" 2>/dev/null || true
    cp -a "${SCRIPT_DIR}/pyproject.toml" "${INSTALL_DIR}/" 2>/dev/null || true
    cp -a "${SCRIPT_DIR}/setup.py" "${INSTALL_DIR}/" 2>/dev/null || true
    cp -a "${SCRIPT_DIR}/requirements-production.lock" "${INSTALL_DIR}/" 2>/dev/null || true
    cp -a "${SCRIPT_DIR}/scripts" "${INSTALL_DIR}/" 2>/dev/null || true
elif [[ -f "${SCRIPT_DIR}/tunglam_apriltag-0.9.0-py3-none-any.whl" ]]; then
    log_info "Đang triển khai từ gói Wheel..."
    cp -a "${SCRIPT_DIR}"/*.whl "${INSTALL_DIR}/"
    cp -a "${SCRIPT_DIR}/native" "${INSTALL_DIR}/" 2>/dev/null || true
    cp -a "${SCRIPT_DIR}/setup.py" "${INSTALL_DIR}/" 2>/dev/null || true
    cp -a "${SCRIPT_DIR}/requirements-production.lock" "${INSTALL_DIR}/" 2>/dev/null || true
    cp -a "${SCRIPT_DIR}/scripts" "${INSTALL_DIR}/" 2>/dev/null || true
fi

# Cấu hình mẫu nếu chưa có
if [[ ! -f "${INSTALL_DIR}/config/monitoring.toml" ]]; then
    if [[ -f "${SCRIPT_DIR}/config/monitoring.example.toml" ]]; then
        cp "${SCRIPT_DIR}/config/monitoring.example.toml" "${INSTALL_DIR}/config/monitoring.toml"
    elif [[ -f "${SCRIPT_DIR}/config/default.toml" ]]; then
        cp "${SCRIPT_DIR}/config/default.toml" "${INSTALL_DIR}/config/monitoring.toml"
    fi
fi

# 5. Khởi tạo môi trường ảo Python và cài đặt thư viện
log_step "5. Khởi tạo Python venv và biên dịch Native C++ Extension"
if [[ ! -d "${INSTALL_DIR}/.venv" ]]; then
    python3 -m venv "${INSTALL_DIR}/.venv"
fi

"${INSTALL_DIR}/.venv/bin/python" -m pip install --upgrade pip setuptools wheel

if [[ -f "${INSTALL_DIR}/requirements-production.lock" ]]; then
    log_info "Cài đặt locked dependencies..."
    "${INSTALL_DIR}/.venv/bin/python" -m pip install -r "${INSTALL_DIR}/requirements-production.lock"
fi

# Cài đặt package & compile native C++ detector
cd "${INSTALL_DIR}"
if [[ -f "${INSTALL_DIR}/setup.py" && -d "${INSTALL_DIR}/native" ]]; then
    log_info "Biên dịch và cài đặt native C++ detector..."
    "${INSTALL_DIR}/.venv/bin/python" -m pip install --no-deps -e .
else
    WHL_FILE=$(find "${INSTALL_DIR}" -maxdepth 1 -name "tunglam_apriltag-*.whl" | head -n 1)
    if [[ -n "${WHL_FILE}" ]]; then
        "${INSTALL_DIR}/.venv/bin/python" -m pip install --no-deps "${WHL_FILE}"
    fi
fi

# Kiểm tra import native detector
"${INSTALL_DIR}/.venv/bin/python" -c "
try:
    from tunglam_apriltag.detection import _native_detector
    print('[INFO] Native detector C++ compiled & loaded successfully:', _native_detector.__file__)
except Exception as e:
    print('[WARN] Running in pure-python/fallback detector mode:', e)
"

# 6. Thiết lập Tokens và biến môi trường bảo mật
log_step "6. Thiết lập file cấu hình bảo mật ${CONFIG_DIR}/webui.env"
if [[ ! -f "${CONFIG_DIR}/webui.env" ]]; then
    OPERATOR_TOKEN=$(head -c 16 /dev/urandom | od -A n -t x1 | tr -d ' \n')
    ADMIN_TOKEN=$(head -c 24 /dev/urandom | od -A n -t x1 | tr -d ' \n')
    cat <<EOF > "${CONFIG_DIR}/webui.env"
# Autogenerated credentials for TungLam AprilTag WebUI
APRILTAG_WEBUI_TOKEN=${OPERATOR_TOKEN}
APRILTAG_CAMERA_ADMIN_TOKEN=${ADMIN_TOKEN}
APRILTAG_QUALIFICATION_ENABLED=1
APRILTAG_EVENT_RECORDER_ENABLED=1
EOF
    log_info "Đã sinh mã token ngẫu nhiên mới trong ${CONFIG_DIR}/webui.env"
    log_warn "OPERATOR TOKEN: ${OPERATOR_TOKEN}"
    log_warn "CAMERA ADMIN TOKEN: ${ADMIN_TOKEN}"
else
    log_info "File ${CONFIG_DIR}/webui.env đã tồn tại, giữ nguyên cấu hình hiện có."
fi

chown -R root:root "${CONFIG_DIR}"
chmod 755 "${CONFIG_DIR}"
chmod 600 "${CONFIG_DIR}/webui.env"

# Phân quyền thư mục /opt/tunglam-apriltag cho user aubot
chown -R "${SERVICE_USER}:${SERVICE_USER}" "${INSTALL_DIR}"

# 7. Cài đặt Systemd Service
log_step "7. Đăng ký và khởi chạy Systemd Service (${SERVICE_NAME})"
if [[ -f "${SCRIPT_DIR}/packaging/systemd/tunglam-apriltag.service" ]]; then
    cp "${SCRIPT_DIR}/packaging/systemd/tunglam-apriltag.service" "/etc/systemd/system/${SERVICE_NAME}"
elif [[ -f "${SCRIPT_DIR}/systemd/tunglam-apriltag.service" ]]; then
    cp "${SCRIPT_DIR}/systemd/tunglam-apriltag.service" "/etc/systemd/system/${SERVICE_NAME}"
elif [[ -f "${INSTALL_DIR}/packaging/systemd/tunglam-apriltag.service" ]]; then
    cp "${INSTALL_DIR}/packaging/systemd/tunglam-apriltag.service" "/etc/systemd/system/${SERVICE_NAME}"
else
    cat <<EOF > "/etc/systemd/system/${SERVICE_NAME}"
[Unit]
Description=AUBOT Vision AprilTag warehouse monitoring WebUI
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=60
StartLimitBurst=10

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
SupplementaryGroups=video render
WorkingDirectory=${INSTALL_DIR}
EnvironmentFile=${CONFIG_DIR}/webui.env
Environment=PYTHONUNBUFFERED=1
ExecStart=${INSTALL_DIR}/.venv/bin/python -m tunglam_apriltag.webui --config ${INSTALL_DIR}/config/monitoring.toml --bind 0.0.0.0 --port 8080 --log-level INFO
Restart=always
RestartSec=3s
KillSignal=SIGTERM
KillMode=control-group
TimeoutStopSec=30s
UMask=0077
LimitNOFILE=65536
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
StandardOutput=journal
StandardError=journal
SyslogIdentifier=tunglam-apriltag
LogRateLimitIntervalSec=30s
LogRateLimitBurst=2000

[Install]
WantedBy=multi-user.target
EOF
fi

systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"
systemctl restart "${SERVICE_NAME}"

# 8. Kiểm tra trạng thái hoạt động (Health Check)
log_step "8. Kiểm tra dịch vụ sau khi khởi chạy"
sleep 2
if systemctl is-active --quiet "${SERVICE_NAME}"; then
    log_info "Dịch vụ ${SERVICE_NAME} đang chạy (ACTIVE)."
    echo ""
    echo "=========================================================================="
    echo -e "${C_GREEN}  CHÚC MỪNG! TRIỂN KHAI HOÀN TẤT THÀNH CÔNG TRÊN UBUNTU!${C_RESET}"
    echo "=========================================================================="
    echo "  - WebUI Address: http://$(hostname -I | awk '{print $1}'):8080"
    echo "  - File cấu hình Token: ${CONFIG_DIR}/webui.env"
    echo "  - Thư mục ứng dụng: ${INSTALL_DIR}"
    echo "  - Lệnh xem logs: sudo journalctl -u ${SERVICE_NAME} -f"
    echo "  - Lệnh quản lý: sudo systemctl (status|restart|stop|start) ${SERVICE_NAME}"
    echo "=========================================================================="
else
    log_err "Dịch vụ không khởi động được. Xem log bằng lệnh: sudo journalctl -u ${SERVICE_NAME} -n 50 --no-pager"
    exit 1
fi
