#!/usr/bin/env bash
set -Eeuo pipefail

RELEASE=/home/aubot/TungLamvsAprilTag-liveui-release-20261023
ORIGINAL=/home/aubot/TungLamvsAprilTag-split-20261023-1535
UNIT=/etc/systemd/system/tunglam-live-monitor.service
DROPIN_DIR=/etc/systemd/system/tunglam-live-monitor.service.d
DROPIN="$DROPIN_DIR/90-warehouse-themed-live.conf"
BACKUP=/home/aubot/deploy-backups/pre-liveui-20261023
installed=0

on_exit() {
  result=$?
  if [ "$result" -ne 0 ] && [ "$installed" -eq 1 ]; then
    printf 'LIVE_UI_CUTOVER_FAILED: reverting Live service only\n' >&2
    rm -f -- "$DROPIN"
    systemctl daemon-reload
    systemctl restart tunglam-live-monitor.service
  fi
}
trap on_exit EXIT

if [ "$(id -u)" -ne 0 ]; then
  printf 'Please run this script with sudo.\n' >&2
  exit 2
fi
test -f "$RELEASE/src/tunglam_apriltag/web_assets/live-monitor.js"
test -f "$RELEASE/deploy/live-ui-override.conf"
test -f "$ORIGINAL/config/live.toml"
test -x "$ORIGINAL/.venv/bin/python"
test -f "$UNIT"
if [ -e "$DROPIN" ]; then
  printf 'Override exists; refusing to overwrite: %s\n' "$DROPIN" >&2
  exit 2
fi
systemctl is-active --quiet tunglam-warehouse-vision.service
curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8081/ >/dev/null

install -d -m 0755 "$BACKUP"
cp -a "$UNIT" "$BACKUP/tunglam-live-monitor.service.before"
install -d -m 0755 "$DROPIN_DIR"
install -m 0644 "$RELEASE/deploy/live-ui-override.conf" "$DROPIN"
installed=1
systemctl daemon-reload
systemctl restart tunglam-live-monitor.service

healthy=0
for attempt in $(seq 1 20); do
  if systemctl is-active --quiet tunglam-live-monitor.service \
    && curl --fail --silent --show-error --max-time 3 http://127.0.0.1:8080/ | grep -q 'live-monitor.js' \
    && curl --fail --silent --show-error --max-time 3 http://127.0.0.1:8080/assets/live-adapter.js >/dev/null; then
    healthy=1
    break
  fi
  sleep 1
done
if [ "$healthy" -ne 1 ]; then
  printf 'New Live release failed health check.\n' >&2
  exit 1
fi
systemctl is-active --quiet tunglam-warehouse-vision.service
curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8081/ >/dev/null
printf 'LIVE_UI_CUTOVER_SUCCESS: Live 8080 uses Warehouse-style UI; Warehouse 8081 unchanged.\n'
printf 'Rollback: sudo bash %s/deploy/rollback-live-ui-root.sh\n' "$RELEASE"
