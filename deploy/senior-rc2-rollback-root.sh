#!/usr/bin/env bash
# Revert code path only; do not touch camera config, SQLite or historical events.
set -Eeuo pipefail

SOURCE=/home/aubot/TungLamvsAprilTag-senior-rc2-20261024/deploy/senior-rc2-code-path.conf
LIVE_DROPIN=/etc/systemd/system/tunglam-live-monitor.service.d/99-senior-rc.conf
WAREHOUSE_DROPIN=/etc/systemd/system/tunglam-warehouse-vision.service.d/99-senior-rc.conf

if (( EUID != 0 )); then
  printf 'Run with sudo.\n' >&2
  exit 2
fi
for target in "$LIVE_DROPIN" "$WAREHOUSE_DROPIN"; do
  if [[ -e "$target" ]] && ! cmp -s "$SOURCE" "$target"; then
    printf 'Unknown/mutated override, refusing to remove: %s\n' "$target" >&2
    exit 2
  fi
done
if [[ -e "$LIVE_DROPIN" ]]; then
  rm -f -- "$LIVE_DROPIN"
fi
if [[ -e "$WAREHOUSE_DROPIN" ]]; then
  rm -f -- "$WAREHOUSE_DROPIN"
fi
systemctl daemon-reload
systemctl restart tunglam-live-monitor.service
systemctl restart tunglam-warehouse-vision.service
systemctl is-active --quiet tunglam-live-monitor.service
systemctl is-active --quiet tunglam-warehouse-vision.service
printf 'SENIOR_RC2_ROLLBACK_SUCCESS: former code routes restored; runtime data preserved.\n'
