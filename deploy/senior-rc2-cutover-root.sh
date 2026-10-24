#!/usr/bin/env bash
# Maintained release candidate; use --check first and --apply in a maintenance window.
set -Eeuo pipefail

RELEASE=/home/aubot/TungLamvsAprilTag-senior-rc2-20261024
SOURCE=/home/aubot/TungLamvsAprilTag-split-current
OVERRIDE="$RELEASE/deploy/senior-rc2-code-path.conf"
LIVE_UNIT=tunglam-live-monitor.service
WAREHOUSE_UNIT=tunglam-warehouse-vision.service
LIVE_DROPIN=/etc/systemd/system/tunglam-live-monitor.service.d/99-senior-rc.conf
WAREHOUSE_DROPIN=/etc/systemd/system/tunglam-warehouse-vision.service.d/99-senior-rc.conf
installed_live=0
installed_warehouse=0

require_baseline() {
  test -d "$RELEASE/.git" || test -f "$RELEASE/.git"
  test -f "$OVERRIDE"
  test -f "$SOURCE/config/live.toml"
  test -f "$SOURCE/config/warehouse.toml"
  test -x /home/aubot/TungLamvsAprilTag-split-20261023-1535/.venv/bin/python
  test ! -e "$LIVE_DROPIN"
  test ! -e "$WAREHOUSE_DROPIN"
  test -z "$(git -C "$RELEASE" status --porcelain)"
  systemctl is-active --quiet "$LIVE_UNIT"
  systemctl is-active --quiet "$WAREHOUSE_UNIT"
  curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8080/ >/dev/null
  curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8081/ >/dev/null
}

backup_runtime_data() {
  local backup_dir="/home/aubot/deploy-backups/pre-senior-rc2-$(date -u +%Y%m%dT%H%M%SZ)"
  install -d -m 0700 "$backup_dir"
  python3 - "$SOURCE" "$backup_dir" <<'PY'
import os
import shutil
import sqlite3
import sys
from pathlib import Path

project = Path(sys.argv[1])
target = Path(sys.argv[2])
data_dir = (project / "data").resolve(strict=True)
database_names = ("warehouse-slot-history.db", "reference-relocations.db")
databases = [data_dir / name for name in database_names]
if any(not path.is_file() for path in databases):
    raise SystemExit("Missing SQLite file; aborting cutover.")
free = os.statvfs(target).f_bavail * os.statvfs(target).f_frsize
estimated = sum(path.stat().st_size for path in databases)
if free < 2 * estimated + 512 * 1024 * 1024:
    raise SystemExit("Insufficient free space for verified SQLite snapshots.")

for original in databases:
    source = sqlite3.connect(f"file:{original}?mode=ro", uri=True)
    try:
        destination = sqlite3.connect(target / original.name)
        try:
            source.backup(destination, pages=1000, sleep=0.1)
            result = destination.execute("PRAGMA quick_check").fetchone()
            if result != ("ok",):
                raise SystemExit("SQLite backup integrity check failed.")
        finally:
            destination.close()
    finally:
        source.close()

for name in ("live.toml", "warehouse.toml"):
    shutil.copy2(project / "config" / name, target / name)
print("SENIOR_RC2_BACKUP_OK: online SQLite snapshot integrity confirmed.")
PY
  printf 'Recoverable pre-cutover snapshots saved in: %s\n' "$backup_dir"
}

http_ready() {
  local url=$1
  for attempt in $(seq 1 30); do
    if curl --fail --silent --max-time 3 -o /dev/null "$url"; then
      return 0
    fi
    sleep 1
  done
  return 1
}

rollback_failed_cutover() {
  local result=$?
  trap - ERR
  if (( result != 0 )); then
    printf 'SENIOR_RC2_CUTOVER_FAILED: removing only candidate drop-ins, restarting original services.\n' >&2
    if (( installed_warehouse )); then
      if cmp -s "$WAREHOUSE_DROPIN" "$OVERRIDE"; then
        rm -f -- "$WAREHOUSE_DROPIN"
      fi
    fi
    if (( installed_live )); then
      if cmp -s "$LIVE_DROPIN" "$OVERRIDE"; then
        rm -f -- "$LIVE_DROPIN"
      fi
    fi
    systemctl daemon-reload || true
    systemctl restart "$LIVE_UNIT" || true
    systemctl restart "$WAREHOUSE_UNIT" || true
  fi
}

case "${1:---check}" in
  --check)
    require_baseline
    printf 'SENIOR_RC2_PREFLIGHT_OK: %s\n' "$(git -C "$RELEASE" rev-parse HEAD)"
    printf 'No service or config was changed. Apply only during a supervised maintenance window.\n'
    ;;
  --apply)
    if (( EUID != 0 )); then
      printf 'Run --apply with sudo during the maintenance window.\n' >&2
      exit 2
    fi
    require_baseline
    backup_runtime_data
    printf 'Starting coordinated code-only cutover: %s\n' "$(git -C "$RELEASE" rev-parse HEAD)"
    install -d -m 0755 /etc/systemd/system/tunglam-live-monitor.service.d
    install -d -m 0755 /etc/systemd/system/tunglam-warehouse-vision.service.d
    trap rollback_failed_cutover ERR
    install -m 0644 "$OVERRIDE" "$LIVE_DROPIN"
    installed_live=1
    install -m 0644 "$OVERRIDE" "$WAREHOUSE_DROPIN"
    installed_warehouse=1
    systemctl daemon-reload
    systemctl restart "$LIVE_UNIT"
    http_ready http://127.0.0.1:8080/
    systemctl restart "$WAREHOUSE_UNIT"
    http_ready http://127.0.0.1:8081/
    systemctl is-active --quiet "$LIVE_UNIT"
    systemctl is-active --quiet "$WAREHOUSE_UNIT"
    trap - ERR
    printf 'SENIOR_RC2_CUTOVER_HEALTHY: HTTP and systemd passed. Physical PTZ, 25 slots, MQTT consumer and soak still require acceptance.\n'
    ;;
  *)
    printf 'Usage: %s --check | --apply\n' "$0" >&2
    exit 2
    ;;
esac
