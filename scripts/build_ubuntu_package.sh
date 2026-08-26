#!/usr/bin/env bash
# ==============================================================================
# Script dong goi phat hanh cho Ubuntu Appliance (Chay tren Linux/Bash)
# ==============================================================================
set -Eeuo pipefail

VERSION="${1:-0.9.0}"
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="${PROJECT_ROOT}/dist"
BUILD_DIR="${PROJECT_ROOT}/build/ubuntu_release"
PACKAGE_NAME="tunglam-apriltag-ubuntu-v${VERSION}"
STAGING_DIR="${BUILD_DIR}/${PACKAGE_NAME}"
TAR_GZ_OUTPUT="${DIST_DIR}/${PACKAGE_NAME}.tar.gz"

echo "==> [1/4] Chuan bi thu muc dong goi: ${STAGING_DIR}"
rm -rf "${STAGING_DIR}"
mkdir -p "${STAGING_DIR}"
mkdir -p "${DIST_DIR}"

WHEEL_PATH="${DIST_DIR}/tunglam_apriltag-${VERSION}-py3-none-any.whl"
if [[ ! -f "${WHEEL_PATH}" ]]; then
    echo "==> [2/4] Build Python wheel..."
    python3 -m build --wheel --outdir "${DIST_DIR}"
fi

echo "==> [3/4] Sao chep cac file cau hinh, script cai dat va ma nguon..."
cp "${PROJECT_ROOT}/packaging/install_ubuntu.sh" "${STAGING_DIR}/install_ubuntu.sh"
cp "${PROJECT_ROOT}/packaging/uninstall_ubuntu.sh" "${STAGING_DIR}/uninstall_ubuntu.sh"
cp "${PROJECT_ROOT}/packaging/README_UBUNTU.md" "${STAGING_DIR}/README.md"
cp "${PROJECT_ROOT}/requirements-production.lock" "${STAGING_DIR}/requirements-production.lock"
cp "${PROJECT_ROOT}/setup.py" "${STAGING_DIR}/setup.py"
cp "${PROJECT_ROOT}/pyproject.toml" "${STAGING_DIR}/pyproject.toml"
cp "${WHEEL_PATH}" "${STAGING_DIR}/tunglam_apriltag-${VERSION}-py3-none-any.whl"

cp -r "${PROJECT_ROOT}/native" "${STAGING_DIR}/"
cp -r "${PROJECT_ROOT}/config" "${STAGING_DIR}/"
cp -r "${PROJECT_ROOT}/packaging/systemd" "${STAGING_DIR}/systemd"
cp -r "${PROJECT_ROOT}/scripts" "${STAGING_DIR}/"

find "${STAGING_DIR}" -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "${STAGING_DIR}" -name "*.pyc" -delete 2>/dev/null || true

echo "==> [4/4] Nen goi phat hanh sang ${TAR_GZ_OUTPUT}..."
rm -f "${TAR_GZ_OUTPUT}"
(cd "${BUILD_DIR}" && tar -czf "${TAR_GZ_OUTPUT}" "${PACKAGE_NAME}")
rm -rf "${BUILD_DIR}"

echo ""
echo "=========================================================================="
echo "  DONG GOI THANH CONG BAN RELEASE CHO UBUNTU: ${TAR_GZ_OUTPUT}"
echo "=========================================================================="
