#!/usr/bin/env bash
# Operator-run, code-only warehouse candidate cutover (requires interactive sudo).
# Never edits camera TOML, SQLite history, adaptive cache, or MQTT settings.
set -Eeuo pipefail

CANDIDATE_COMMIT=7839e97d74b95d6f8535dfc3bdd3bb2da7233a3d
ARCHIVE=/home/aubot/warehouse-opt-artifacts-20261024/warehouse-opt-adaptive-shadow-7839e97.tar.gz
ARCHIVE_SHA256=7f7540da93dd46145f17d6ada804b7ef00b30646404cd61c171b0aadb3c0912c
RELEASE=/home/aubot/warehouse-opt-7839e97
SOURCE=/home/aubot/TungLamvsAprilTag-split-current
BASELINE=/home/aubot/TungLamvsAprilTag-senior-rc2-20261024/deploy/senior-rc2-code-path.conf
LIVE_DROPIN=/etc/systemd/system/tunglam-live-monitor.service.d/99-senior-rc.conf
WAREHOUSE_DROPIN=/etc/systemd/system/tunglam-warehouse-vision.service.d/99-senior-rc.conf
LIVE_UNIT=tunglam-live-monitor.service
WAREHOUSE_UNIT=tunglam-warehouse-vision.service
BACKUP_PARENT=/home/aubot/deploy-backups
backup_dir=
cutover_started=0

fail() { echo "WAREHOUSE_OPT_ERROR: $*" >&2; exit 1; }
require_root() { (( EUID == 0 )) || fail "Run from the machine's own terminal with interactive sudo."; }
http_ready() {
  local url=$1 attempt
  for attempt in $(seq 1 30); do
    if curl --fail --silent --max-time 3 -o /dev/null "$url"; then
      return 0
    fi
    sleep 1
  done
  return 1
}
candidate_dropin() {
  printf '[Service]\n# Code-only release; preserve existing WorkingDirectory, ExecStart and config.\nEnvironment=PYTHONPATH=%s/src\n' "$RELEASE"
}
verify_candidate_dropins() {
  local file
  for file in "$LIVE_DROPIN" "$WAREHOUSE_DROPIN"; do
    [[ -f "$file" ]] || fail "Missing active override: $file"
    diff -u "$file" <(candidate_dropin) >/dev/null || fail "Override was changed by someone else: $file"
  done
}
baseline_preflight() {
  [[ -f "$ARCHIVE" ]] || fail "Missing archive."
  [[ "$(sha256sum "$ARCHIVE" | cut -d' ' -f1)" == "$ARCHIVE_SHA256" ]] || fail "Archive hash mismatch."
  [[ -f "$BASELINE" ]] || fail "Missing accepted RC2 override."
  [[ -f "$SOURCE/config/live.toml" && -f "$SOURCE/config/warehouse.toml" ]] || fail "Missing camera config."
  [[ -f "$SOURCE/data/warehouse-slot-history.db" && -f "$SOURCE/data/reference-relocations.db" ]] || fail "Missing SQLite."
  [[ -f "$SOURCE/data/adaptive-empty-references.json" ]] || fail "Missing adaptive cache."
  cmp -s "$BASELINE" "$LIVE_DROPIN" || fail "Live override no longer matches RC2."
  cmp -s "$BASELINE" "$WAREHOUSE_DROPIN" || fail "Warehouse override no longer matches RC2."
  [[ ! -e "$RELEASE" && ! -L "$RELEASE" ]] || fail "Candidate release path already exists. Refusing overwrite."
  systemctl is-active --quiet "$LIVE_UNIT" || fail "Live service inactive."
  systemctl is-active --quiet "$WAREHOUSE_UNIT" || fail "Warehouse service inactive."
  curl --fail --silent --max-time 5 -o /dev/null http://127.0.0.1:8080/ || fail "Live HTTP not ready."
  curl --fail --silent --max-time 5 -o /dev/null http://127.0.0.1:8081/ || fail "Warehouse HTTP not ready."
  python3 - "$SOURCE" <<'PY'
import os, sys, tomllib
from pathlib import Path
root = Path(sys.argv[1])
config = tomllib.loads((root / "config/warehouse.toml").read_text())
cameras = config.get("cameras", [])
recognition = [cam for cam in cameras if cam.get("role") == "warehouse_vision"]
if len(recognition) != 2 or any(cam.get("detector_mode") != "bit_match" for cam in recognition):
    raise SystemExit("Expected exactly 2 configured warehouse bit-match cameras.")
data = (root / "data").resolve(strict=True)
estimated = sum((data / name).stat().st_size for name in
                ("warehouse-slot-history.db", "reference-relocations.db"))
free = os.statvfs(data).f_bavail * os.statvfs(data).f_frsize
if free < estimated * 2 + 1024 * 1024 * 1024:
    raise SystemExit("Not enough free space for verified online SQLite snapshots.")
print("WAREHOUSE_OPT_PREFLIGHT: 2 recognition cameras, disk headroom and baseline verified.")
PY
}
snapshot_runtime() {
  backup_dir="$BACKUP_PARENT/pre-warehouse-opt-$(date -u +%Y%m%dT%H%M%SZ)"
  [[ ! -e "$backup_dir" && ! -L "$backup_dir" ]] || fail "Snapshot collision or symlink."
  install -d -m 0700 "$backup_dir"
  python3 - "$SOURCE" "$backup_dir" <<'PY'
import json, shutil, sqlite3, sys, tomllib
from pathlib import Path
project = Path(sys.argv[1])
target = Path(sys.argv[2])
data = (project / "data").resolve(strict=True)
for name in ("warehouse-slot-history.db", "reference-relocations.db"):
    db = data / name
    source = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        destination = sqlite3.connect(target / name)
        try:
            source.backup(destination, pages=1000, sleep=0.1)
            if destination.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError(f"SQLite snapshot integrity failed: {name}")
        finally:
            destination.close()
    finally:
        source.close()
for name in ("live.toml", "warehouse.toml"):
    src = project / "config" / name
    shutil.copy2(src, target / name)
    tomllib.loads((target / name).read_text())
adaptive = data / "adaptive-empty-references.json"
shutil.copy2(adaptive, target / adaptive.name)
json.loads((target / adaptive.name).read_text())
print("WAREHOUSE_OPT_BACKUP_OK: SQLite integrity, configs and adaptive cache confirmed.")
PY
  install -m 0600 "$LIVE_DROPIN" "$backup_dir/live-99-senior-rc.conf"
  install -m 0600 "$WAREHOUSE_DROPIN" "$backup_dir/warehouse-99-senior-rc.conf"
  printf '%s\n' "$CANDIDATE_COMMIT" > "$backup_dir/candidate-commit.txt"
  chmod 0600 "$backup_dir"/*
}
restore_original_overrides() {
  [[ -n "$backup_dir" && -f "$backup_dir/live-99-senior-rc.conf" ]] || return 1
  install -m 0644 "$backup_dir/live-99-senior-rc.conf" "$LIVE_DROPIN"
  install -m 0644 "$backup_dir/warehouse-99-senior-rc.conf" "$WAREHOUSE_DROPIN"
  systemctl daemon-reload
  systemctl restart "$LIVE_UNIT"
  systemctl restart "$WAREHOUSE_UNIT"
  http_ready http://127.0.0.1:8080/
  http_ready http://127.0.0.1:8081/
}
rollback_on_error() {
  local status=$?
  trap - EXIT INT TERM HUP
  if (( status != 0 && cutover_started )); then
    echo "WAREHOUSE_OPT_APPLY_FAILED: restoring RC2 code paths..." >&2
    restore_original_overrides || echo "ROLLBACK_REQUIRES_OPERATOR: see backup $backup_dir" >&2
  fi
}
apply_candidate() {
  require_root
  baseline_preflight
  snapshot_runtime
  echo "Recoverable pre-cutover snapshot: $backup_dir"
  tar --extract --gzip --no-same-owner --file="$ARCHIVE" --directory=/home/aubot
  [[ -f "$RELEASE/src/tunglam_apriltag/detection/partial_tag_matcher.py" ]] || fail "Candidate extraction failed."
  PYTHONPATH="$RELEASE/src" /home/aubot/TungLamvsAprilTag-split-20261023-1535/.venv/bin/python -c 'import tunglam_apriltag.camera.manager; import tunglam_apriltag.web.application'
  cutover_started=1
  trap rollback_on_error EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP
  candidate_dropin > "$backup_dir/candidate-99-warehouse-opt.conf"
  chmod 0600 "$backup_dir/candidate-99-warehouse-opt.conf"
  install -m 0644 "$backup_dir/candidate-99-warehouse-opt.conf" "$LIVE_DROPIN"
  install -m 0644 "$backup_dir/candidate-99-warehouse-opt.conf" "$WAREHOUSE_DROPIN"
  systemctl daemon-reload
  systemctl restart "$LIVE_UNIT"
  http_ready http://127.0.0.1:8080/
  systemctl restart "$WAREHOUSE_UNIT"
  http_ready http://127.0.0.1:8081/
  systemctl is-active --quiet "$LIVE_UNIT"
  systemctl is-active --quiet "$WAREHOUSE_UNIT"
  verify_candidate_dropins
  trap - EXIT INT TERM HUP
  echo "WAREHOUSE_OPT_CODE_HEALTHY: both services active and HTTP ready."
  echo "Roll back if physical camera/25-slot/MQTT acceptance fails:"
  echo "  sudo bash $0 --rollback $backup_dir"
  echo "Adaptive mode remains ASSIST until supervised shadow validation."
}
rollback_candidate() {
  require_root
  backup_dir=${1:?rollback needs exact backup directory}
  [[ -d "$backup_dir" && ! -L "$backup_dir" ]] || fail "Missing or symlinked backup directory."
  [[ "$(realpath -e "$backup_dir")" == "$backup_dir" ]] || fail "Non-canonical backup path."
  [[ "$backup_dir" == "$BACKUP_PARENT"/pre-warehouse-opt-* ]] || fail "Invalid backup path."
  [[ "$(stat -c %u "$backup_dir")" == "0" ]] || fail "Backup is not root-owned."
  [[ -f "$backup_dir/candidate-commit.txt" ]] || fail "Missing cutover receipt."
  [[ "$(tr -d '\n' < "$backup_dir/candidate-commit.txt")" == "$CANDIDATE_COMMIT" ]] || fail "Wrong backup candidate."
  verify_candidate_dropins
  restore_original_overrides
  echo "WAREHOUSE_OPT_ROLLBACK_HEALTHY: RC2 code paths restored. Runtime databases untouched."
}
case "${1:---check}" in
  --check) baseline_preflight; echo "WAREHOUSE_OPT_CHECK_OK: no service/config changed." ;;
  --apply) apply_candidate ;;
  --rollback) rollback_candidate "${2:-}" ;;
  *) echo "Usage: bash $0 --check | --apply | --rollback /home/aubot/deploy-backups/pre-warehouse-opt-..." >&2; exit 2 ;;
esac
