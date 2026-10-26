#!/usr/bin/env bash
# Warehouse-only RC3 rollback; leaves Live, data, camera config and MQTT intact.
set -Eeuo pipefail

UNIT=tunglam-warehouse-vision.service
TEMPLATE=/home/aubot/TungLamvsAprilTag-warehouse-opt-20261024/deploy/warehouse-rc3-code-path.conf
DROPIN=/etc/systemd/system/tunglam-warehouse-vision.service.d/zz-warehouse-webui-20261026.conf
ROOT_ENV=/etc/tunglam-apriltag/warehouse-webui-rc3.env
BASE_DROPIN=/etc/systemd/system/tunglam-warehouse-vision.service.d/99-senior-rc.conf
BACKUP=/home/aubot/deploy-backups/warehouse-webui-20261026-hWFZZFSx
fail() { printf 'WAREHOUSE_RC3_ROLLBACK_ERROR: %s\n' "$*" >&2; exit 1; }

(( EUID == 0 )) || fail "Run with interactive sudo on Ubuntu Vision PC."
[[ -f "$DROPIN" ]] || fail "RC3 drop-in not installed."
[[ -f "$ROOT_ENV" ]] || fail "RC3 credentials file missing."
[[ -f "$BASE_DROPIN" && -f "$BACKUP/service-unit/99-senior-rc.conf" ]] || fail "Baseline code path missing."
cmp -s "$DROPIN" "$TEMPLATE" || fail "RC3 drop-in differs; refusing to overwrite another change."
cmp -s "$BASE_DROPIN" "$BACKUP/service-unit/99-senior-rc.conf" || fail "Baseline was modified; investigate before rollback."

stamp=$(date -u +%Y%m%dT%H%M%SZ)
mv -- "$DROPIN" "$DROPIN.disabled-$stamp"
mv -- "$ROOT_ENV" "$ROOT_ENV.disabled-$stamp"
systemctl daemon-reload
systemctl restart "$UNIT"
for n in $(seq 1 35); do
  if curl --fail --silent --max-time 3 -o /dev/null http://127.0.0.1:8081/; then
    systemctl is-active --quiet "$UNIT"
    printf 'WAREHOUSE_RC3_ROLLBACK_OK: previous Warehouse source and credentials restored; Live untouched.\n'
    exit 0
  fi
  sleep 1
done
fail "Previous Warehouse HTTP did not recover; inspect journal."
