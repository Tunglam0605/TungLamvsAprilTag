#!/usr/bin/env bash
# Roll out only Live 8080 role management. Warehouse 8081 and MQTT remain untouched.
set -Eeuo pipefail

LIVE_UNIT=tunglam-live-monitor.service
WAREHOUSE_UNIT=tunglam-warehouse-vision.service
LIVE_OVERRIDE=/etc/systemd/system/tunglam-live-monitor.service.d/99-senior-rc.conf
EXPECTED_OLD_CODE=/home/aubot/warehouse-liveopt-release-20261026/src
RELEASE=/home/aubot/warehouse-live-roles-release-20261026
LIVE_CONFIG=/home/aubot/TungLamvsAprilTag-split-20261023-1535/config/live.toml
BACKUP_PARENT=/home/aubot/deploy-backups
BACKUP=
CHANGED=0

fail() { printf 'LIVE_ROLES_ERROR: %s\n' "$*" >&2; exit 1; }
require_root() { (( EUID == 0 )) || fail 'Run --apply or --rollback with interactive sudo on Vision PC.'; }
expected_override() {
  local code=$1
  printf '[Service]\n# Code-only release; preserve existing WorkingDirectory, ExecStart and config.\nEnvironment=PYTHONPATH=%s\n' "$code"
}
ready() {
  local port=$1
  local n
  for n in $(seq 1 20); do
    curl --silent --show-error --fail --max-time 3 -o /dev/null "http://127.0.0.1:${port}/" && return 0
    sleep 1
  done
  return 1
}
baseline() {
  [[ -d "$RELEASE" && ! -L "$RELEASE" ]] || fail 'Candidate release missing or symlinked.'
  [[ -f "$RELEASE/src/tunglam_apriltag/runtime/live_camera_settings.py" ]] || fail 'Missing camera editor.'
  [[ -f "$RELEASE/src/tunglam_apriltag/web_assets/live-admin.js" ]] || fail 'Missing Live admin UI.'
  [[ -f "$RELEASE/src/tunglam_apriltag/web_assets/live-monitor.html" ]] || fail 'Missing Live page.'
  [[ -f "$LIVE_OVERRIDE" && ! -L "$LIVE_OVERRIDE" ]] || fail 'Unexpected Live override.'
  [[ -f "$LIVE_CONFIG" && ! -L "$LIVE_CONFIG" ]] || fail 'Unexpected Live configuration.'
  cmp -s "$LIVE_OVERRIDE" <(expected_override "$EXPECTED_OLD_CODE") || fail 'Current Live code changed; refusing cutover.'
  systemctl is-active --quiet "$LIVE_UNIT" || fail 'Live service inactive.'
  systemctl is-active --quiet "$WAREHOUSE_UNIT" || fail 'Warehouse service inactive.'
  curl --silent --show-error --fail --max-time 4 -o /dev/null http://127.0.0.1:8080/ || fail 'Live HTTP unavailable.'
  curl --silent --show-error --fail --max-time 4 -o /dev/null http://127.0.0.1:8081/ || fail 'Warehouse HTTP unavailable.'
  PYTHONPATH="$RELEASE/src" /home/aubot/TungLamvsAprilTag-split-20261023-1535/.venv/bin/python -c '
from tunglam_apriltag.camera.config_persistence import load_monitoring_config
from tunglam_apriltag.runtime.role_scope import validate_camera_ownership
import tunglam_apriltag.runtime.live_main
import tunglam_apriltag.runtime.live_camera_settings
config = load_monitoring_config("/home/aubot/TungLamvsAprilTag-split-20261023-1535/config/live.toml")
validate_camera_ownership(config, "live_monitor")
' || fail 'Live-only code/config preflight failed.'
  printf 'LIVE_ROLES_PREFLIGHT_OK: Live and Warehouse healthy; scoped Live config validated.\n'
}
restore() {
  [[ -n "$BACKUP" && -f "$BACKUP/live-before.conf" ]] || return 1
  install -m 0644 "$BACKUP/live-before.conf" "$LIVE_OVERRIDE"
  systemctl daemon-reload
  systemctl restart "$LIVE_UNIT"
  ready 8080
  systemctl is-active --quiet "$WAREHOUSE_UNIT"
}
on_exit() {
  local status=$?
  trap - EXIT
  if (( status != 0 && CHANGED == 1 )); then
    printf 'LIVE_ROLES_FAILED: restoring previous Live code.\n' >&2
    restore || printf 'LIVE_ROLES_ROLLBACK_NEEDS_OPERATOR: %s\n' "$BACKUP" >&2
  fi
}
apply() {
  require_root
  baseline
  local warehouse_pid
  warehouse_pid=$(systemctl show "$WAREHOUSE_UNIT" -p MainPID --value)
  BACKUP="$BACKUP_PARENT/pre-live-roles-$(date -u +%Y%m%dT%H%M%SZ)"
  [[ ! -e "$BACKUP" && ! -L "$BACKUP" ]] || fail 'Backup collision.'
  install -d -m 0700 "$BACKUP"
  install -m 0600 "$LIVE_OVERRIDE" "$BACKUP/live-before.conf"
  install -m 0600 "$LIVE_CONFIG" "$BACKUP/live-config-before.toml"
  expected_override "$RELEASE/src" > "$BACKUP/live-candidate.conf"
  chmod 0600 "$BACKUP/live-candidate.conf"
  trap on_exit EXIT
  CHANGED=1
  install -m 0644 "$BACKUP/live-candidate.conf" "$LIVE_OVERRIDE"
  systemctl daemon-reload
  systemctl restart "$LIVE_UNIT"
  ready 8080 || fail 'New Live HTTP did not become ready.'
  systemctl is-active --quiet "$LIVE_UNIT" || fail 'Live service inactive after cutover.'
  systemctl is-active --quiet "$WAREHOUSE_UNIT" || fail 'Warehouse service changed.'
  [[ "$(systemctl show "$WAREHOUSE_UNIT" -p MainPID --value)" == "$warehouse_pid" ]] || fail 'Warehouse process restarted.'
  curl --silent --show-error --fail --max-time 4 -o /dev/null http://127.0.0.1:8081/ || fail 'Warehouse HTTP failed.'
  cmp -s "$BACKUP/live-candidate.conf" "$LIVE_OVERRIDE" || fail 'Live override differs from approved release.'
  CHANGED=0
  trap - EXIT
  printf 'LIVE_ROLES_APPLIED: Live 8080 updated; Warehouse 8081 unchanged.\n'
  printf 'LIVE_ROLES_ROLLBACK: sudo bash %s --rollback %s\n' "$0" "$BACKUP"
  printf 'LIVE_ROLES_ACCEPTANCE: Check viewer PTZ, admin unlock/lock and add/edit/disable with physical cameras.\n'
}
rollback() {
  require_root
  BACKUP=${1:?Pass exact backup path}
  [[ "$BACKUP" == "$BACKUP_PARENT"/pre-live-roles-* && -d "$BACKUP" && ! -L "$BACKUP" ]] || fail 'Invalid backup path.'
  [[ "$(realpath -e "$BACKUP")" == "$BACKUP" ]] || fail 'Backup path must be canonical.'
  [[ "$(stat -c %u "$BACKUP")" == '0' ]] || fail 'Backup must be root-owned.'
  [[ -f "$BACKUP/live-before.conf" && -f "$BACKUP/live-candidate.conf" ]] || fail 'Incomplete backup.'
  cmp -s "$LIVE_OVERRIDE" "$BACKUP/live-candidate.conf" || fail 'Live code changed since cutover.'
  restore || fail 'Live rollback failed.'
  printf 'LIVE_ROLES_ROLLBACK_OK: prior Live code restored; Warehouse unchanged.\n'
  printf 'NOTE: saved Live config backup is %s/live-config-before.toml; it is not automatically overwritten.\n' "$BACKUP"
}
case "${1:---check}" in
  --check) baseline ;;
  --apply) apply ;;
  --rollback) rollback "${2:-}" ;;
  *) fail 'Usage: --check | --apply | --rollback <backup path>' ;;
esac
