#!/usr/bin/env bash
set -Eeuo pipefail

RELEASE=/home/aubot/TungLamvsAprilTag-liveui-release-20261023
DROPIN=/etc/systemd/system/tunglam-live-monitor.service.d/90-warehouse-themed-live.conf

if [ "$(id -u)" -ne 0 ]; then
  printf 'Please run this script with sudo.\n' >&2
  exit 2
fi
if [ ! -f "$DROPIN" ]; then
  printf 'No Live UI override found. Existing Live service preserved.\n'
  exit 0
fi
if ! cmp -s "$DROPIN" "$RELEASE/deploy/live-ui-override.conf"; then
  printf 'Override was modified. Refusing to delete unfamiliar config: %s\n' "$DROPIN" >&2
  exit 2
fi
rm -f -- "$DROPIN"
systemctl daemon-reload
systemctl restart tunglam-live-monitor.service
systemctl is-active --quiet tunglam-live-monitor.service
systemctl is-active --quiet tunglam-warehouse-vision.service
printf 'LIVE_UI_ROLLBACK_SUCCESS: restored original Live unit; Warehouse untouched.\n'
