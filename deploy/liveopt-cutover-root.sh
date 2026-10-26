#!/usr/bin/env bash
# Live-only code cutover: leaves Warehouse 8081, camera TOML and SQLite untouched.
set -Eeuo pipefail

LIVE_UNIT=tunglam-live-monitor.service
WAREHOUSE_UNIT=tunglam-warehouse-vision.service
LIVE_OVERRIDE=/etc/systemd/system/tunglam-live-monitor.service.d/99-senior-rc.conf
EXPECTED_OLD_CODE=/home/aubot/warehouse-opt-7839e97/src
RELEASE=/home/aubot/warehouse-liveopt-release-20261026
BACKUP_PARENT=/home/aubot/deploy-backups
BACKUP=
CHANGED=0

fail() { printf 'LIVEOPT_ERROR: %s\n' "$*" >&2; exit 1; }
require_root() { (( EUID == 0 )) || fail 'Run on Ubuntu Vision PC with interactive sudo.'; }
ready() {
  local port=$1
  local attempt
  for attempt in $(seq 1 20); do
    curl -fsS --max-time 3 -o /dev/null "http://127.0.0.1:${port}/" && return 0
    sleep 1
  done
  return 1
}
expected_override() {
  local src=$1
  printf '[Service]\n# Code-only release; preserve existing WorkingDirectory, ExecStart and config.\nEnvironment=PYTHONPATH=%s\n' "$src"
}
check_baseline() {
  [[ -d "$RELEASE" && ! -L "$RELEASE" ]] || fail 'Candidate release missing or symlinked.'
  [[ -f "$RELEASE/src/tunglam_apriltag/runtime/live_web.py" ]] || fail 'Missing Live server code.'
  [[ -f "$RELEASE/src/tunglam_apriltag/web_assets/live-monitor.js" ]] || fail 'Missing Live UI.'
  [[ -f "$RELEASE/src/tunglam_apriltag/web_assets/live-adapter.js" ]] || fail 'Missing Live adapter.'
  [[ -f "$LIVE_OVERRIDE" && ! -L "$LIVE_OVERRIDE" ]] || fail 'Unexpected Live override.'
  cmp -s "$LIVE_OVERRIDE" <(expected_override "$EXPECTED_OLD_CODE") || fail 'Live baseline changed; refuse overwrite.'
  systemctl is-active --quiet "$LIVE_UNIT" || fail 'Live service is not active.'
  systemctl is-active --quiet "$WAREHOUSE_UNIT" || fail 'Warehouse service is not active.'
  curl -fsS --max-time 4 -o /dev/null http://127.0.0.1:8080/ || fail 'Live HTTP failed.'
  curl -fsS --max-time 4 -o /dev/null http://127.0.0.1:8081/ || fail 'Warehouse HTTP failed.'
  PYTHONPATH="$RELEASE/src" /home/aubot/TungLamvsAprilTag-split-20261023-1535/.venv/bin/python -c 'import tunglam_apriltag.runtime.live_web; import tunglam_apriltag.runtime.live_main'
  printf 'LIVEOPT_PREFLIGHT_OK: production services healthy, new Live imports valid.\n'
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
    printf 'LIVEOPT_CUTOVER_FAILED: restoring previous Live override.\n' >&2
    restore || printf 'LIVEOPT_ROLLBACK_NEEDS_OPERATOR: %s\n' "$BACKUP" >&2
  fi
}
apply() {
  require_root
  check_baseline
  BACKUP="$BACKUP_PARENT/pre-liveopt-$(date -u +%Y%m%dT%H%M%SZ)"
  [[ ! -e "$BACKUP" && ! -L "$BACKUP" ]] || fail 'Backup path collision.'
  install -d -m 0700 "$BACKUP"
  install -m 0600 "$LIVE_OVERRIDE" "$BACKUP/live-before.conf"
  expected_override "$RELEASE/src" > "$BACKUP/live-candidate.conf"
  chmod 0600 "$BACKUP/live-candidate.conf"
  trap on_exit EXIT
  CHANGED=1
  install -m 0644 "$BACKUP/live-candidate.conf" "$LIVE_OVERRIDE"
  systemctl daemon-reload
  systemctl restart "$LIVE_UNIT"
  ready 8080 || fail 'New Live HTTP did not recover.'
  systemctl is-active --quiet "$LIVE_UNIT" || fail 'Live service stopped.'
  systemctl is-active --quiet "$WAREHOUSE_UNIT" || fail 'Warehouse service stopped.'
  curl -fsS --max-time 4 -o /dev/null http://127.0.0.1:8081/ || fail 'Warehouse HTTP failed.'
  cmp -s "$BACKUP/live-candidate.conf" "$LIVE_OVERRIDE" || fail 'Live override differs from candidate.'
  CHANGED=0
  trap - EXIT
  printf 'LIVEOPT_APPLIED: Live 8080 uses isolated new code; Warehouse 8081 unchanged.\n'
  printf 'ROLLBACK: sudo bash %s --rollback %s\n' "$0" "$BACKUP"
}
rollback() {
  require_root
  BACKUP=${1:?Pass exact backup path}
  [[ "$BACKUP" == "$BACKUP_PARENT"/pre-liveopt-* && -d "$BACKUP" && ! -L "$BACKUP" ]] || fail 'Invalid backup path.'
  [[ "$(realpath -e "$BACKUP")" == "$BACKUP" ]] || fail 'Backup must be canonical.'
  [[ "$(stat -c %u "$BACKUP")" == '0' ]] || fail 'Backup must be root-owned.'
  [[ -f "$BACKUP/live-before.conf" && -f "$BACKUP/live-candidate.conf" ]] || fail 'Incomplete backup.'
  cmp -s "$LIVE_OVERRIDE" "$BACKUP/live-candidate.conf" || fail 'Live code changed since cutover; refuse rollback overwrite.'
  restore || fail 'Live rollback failed.'
  printf 'LIVEOPT_ROLLBACK_OK: Live previous code restored; Warehouse unchanged.\n'
}
case "${1:---check}" in
  --check) check_baseline ;;
  --apply) apply ;;
  --rollback) rollback "${2:-}" ;;
  *) fail 'Usage: --check | --apply | --rollback <exact backup path>' ;;
esac
