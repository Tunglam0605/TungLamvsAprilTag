#!/usr/bin/env bash
# Warehouse-only RC3 cutover. Operator executes --check then --apply with sudo.
set -Eeuo pipefail

UNIT=tunglam-warehouse-vision.service
LIVE=tunglam-live-monitor.service
RELEASE=/home/aubot/TungLamvsAprilTag-split-current
ACTIVE=/home/aubot/warehouse-opt-7839e97/src
STAGE=/home/aubot/warehouse-webui-rc3-20261026/src
BACKUP=/home/aubot/deploy-backups/warehouse-webui-20261026-hWFZZFSx
PROJECT=/home/aubot/TungLamvsAprilTag-warehouse-opt-20261024
TEMPLATE="$PROJECT/deploy/warehouse-rc3-code-path.conf"
LOCAL_ENV="$PROJECT/deploy/.env"
DROPIN=/etc/systemd/system/tunglam-warehouse-vision.service.d/zz-warehouse-webui-20261026.conf
ROOT_ENV=/etc/tunglam-apriltag/warehouse-webui-rc3.env
BASE_DROPIN=/etc/systemd/system/tunglam-warehouse-vision.service.d/99-senior-rc.conf
changed=0

fail() { printf 'WAREHOUSE_RC3_ERROR: %s\n' "$*" >&2; exit 1; }
http_ready() {
  local n
  for n in $(seq 1 35); do
    if curl --fail --silent --max-time 3 -o /dev/null http://127.0.0.1:8081/; then
      return 0
    fi
    sleep 1
  done
  return 1
}
preflight() {
  test -d "$STAGE" || fail "Missing RC3 candidate source."
  test -d "$ACTIVE" || fail "Missing active source overlay."
  test -r "$TEMPLATE" || fail "Missing additive systemd drop-in."
  test -f "$LOCAL_ENV" || fail "Missing local credential staging file."
  test "$(stat -c '%a' "$LOCAL_ENV")" = 600 || fail "Credential staging file must have mode 0600."
  test -f "$BACKUP/sqlite/warehouse-slot-history.db" || fail "Missing SQLite backup."
  test -f "$BACKUP/sqlite/reference-relocations.db" || fail "Missing reference backup."
  test -f "$BACKUP/active-python-source/src/tunglam_apriltag/runtime/warehouse_main.py" || fail "Missing source backup."
  test -f "$BACKUP/service-unit/99-senior-rc.conf" || fail "Missing baseline unit backup."
  cmp -s "$BASE_DROPIN" "$BACKUP/service-unit/99-senior-rc.conf" || fail "Original Warehouse drop-in drifted."
  test ! -e "$DROPIN" || fail "A Warehouse RC3 drop-in already exists."
  test ! -e "$ROOT_ENV" || fail "A Warehouse RC3 credential override already exists."
  systemctl is-active --quiet "$UNIT" || fail "Warehouse service not active."
  systemctl is-active --quiet "$LIVE" || fail "Live service not active."
  curl --silent --max-time 5 -o /dev/null http://127.0.0.1:8081/ || fail "Warehouse HTTP unreachable."
  curl --silent --max-time 5 -o /dev/null http://127.0.0.1:8080/ || fail "Live HTTP unreachable."
  python3 - "$ACTIVE" "$STAGE" "$PROJECT/src" "$BACKUP" "$RELEASE/config/warehouse.toml" "$LOCAL_ENV" <<'PY'
import hashlib
import json
import pathlib
import sqlite3
import sys
import tomllib

active, stage, project, backup, config_path, credentials_path = map(pathlib.Path, sys.argv[1:])
edits = {
    "tunglam_apriltag/web_assets/" + name
    for name in ("api.js", "app.css", "app.html", "app.js", "camera-detail.js",
                 "i18n.js", "login.js", "runtime-toggle.js", "warehouse.js")
}
def files(folder):
    return {
        p.relative_to(folder).as_posix(): p
        for p in folder.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    }
def digest(file):
    return hashlib.sha256(file.read_bytes()).digest()
src, dst = files(active), files(stage)
if src.keys() != dst.keys():
    raise SystemExit("RC3 source inventory differs from active overlay.")
for name, path in src.items():
    if name in edits:
        if digest(dst[name]) != digest(project / name):
            raise SystemExit(f"RC3 WebUI asset does not match feature branch: {name}")
    elif digest(path) != digest(dst[name]):
        raise SystemExit(f"Unexpected RC3 source change: {name}")
for db in ("warehouse-slot-history.db", "reference-relocations.db"):
    with sqlite3.connect(f"file:{backup / 'sqlite' / db}?mode=ro", uri=True) as conn:
        if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit(f"Invalid SQLite backup: {db}")
json.loads((backup / "adaptive-empty-references.json").read_text())
cfg = tomllib.loads(config_path.read_text())
cams = [c for c in cfg.get("cameras", []) if c.get("role") == "warehouse_vision"]
if len(cams) != 2 or any(c.get("detector_mode") != "bit_match" for c in cams):
    raise SystemExit("Expected exactly two bit-match Warehouse cameras.")
if len(cfg.get("slots", [])) != 25:
    raise SystemExit("Expected 25 configured Warehouse slots.")
tokens = {}
for line in credentials_path.read_text().splitlines():
    if line and not line.lstrip().startswith("#"):
        key, value = line.split("=", 1)
        tokens[key] = value
if set(tokens) != {"APRILTAG_WEBUI_TOKEN", "APRILTAG_CAMERA_ADMIN_TOKEN"}:
    raise SystemExit("Unexpected Warehouse credential file format.")
if not all(tokens.values()) or len(set(tokens.values())) != 2:
    raise SystemExit("Warehouse credentials must be distinct and nonempty.")
print("WAREHOUSE_RC3_SOURCE_BACKUP_CONFIG_OK")
PY
  printf 'WAREHOUSE_RC3_PREFLIGHT_OK: no service or runtime data was modified.\n'
}
recover() {
  local exitcode=$?
  trap - EXIT
  if (( exitcode != 0 && changed )); then
    local stamp
    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    printf 'WAREHOUSE_RC3_APPLY_FAILED: restoring original code path.\n' >&2
    if [[ -f "$DROPIN" ]] && cmp -s "$DROPIN" "$TEMPLATE"; then
      mv -- "$DROPIN" "$DROPIN.failed-$stamp"
    fi
    if [[ -f "$ROOT_ENV" ]]; then
      mv -- "$ROOT_ENV" "$ROOT_ENV.failed-$stamp"
    fi
    systemctl daemon-reload || true
    systemctl restart "$UNIT" || true
  fi
}
check_auth() {
  python3 - <<'PY'
import http.cookiejar
import json
import pathlib
import urllib.request

root = "http://127.0.0.1:8081"
credentials = {}
for line in pathlib.Path("/etc/tunglam-apriltag/warehouse-webui-rc3.env").read_text().splitlines():
    if line and not line.lstrip().startswith("#"):
        name, value = line.split("=", 1)
        credentials[name] = value
for secret, expected in (
    (credentials["APRILTAG_WEBUI_TOKEN"], "operator"),
    (credentials["APRILTAG_CAMERA_ADMIN_TOKEN"], "admin"),
):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    request = urllib.request.Request(
        root + "/api/auth/login",
        data=json.dumps({"token": secret}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(request, timeout=6) as response:
        role = json.load(response).get("role")
    if role != expected:
        raise SystemExit(f"Authentication role failed: {expected}")
    with opener.open(root + "/api/v1/me", timeout=6) as response:
        actual = json.load(response)
    if actual.get("role") != expected or not actual.get("authenticated"):
        raise SystemExit(f"Authenticated identity failed: {expected}")
print("WAREHOUSE_RC3_AUTH_OK: Viewer and Admin credentials tested.")
PY
}
case "$*" in
  ""|"--check")
    preflight
    ;;
  "--apply")
    (( EUID == 0 )) || fail "Apply requires interactive sudo at the Vision PC."
    preflight
    changed=1
    trap recover EXIT
    install -m 0600 "$LOCAL_ENV" "$ROOT_ENV"
    chown root:root "$ROOT_ENV"
    install -m 0644 "$TEMPLATE" "$DROPIN"
    systemctl daemon-reload
    systemctl restart "$UNIT"
    http_ready
    systemctl is-active --quiet "$UNIT"
    systemctl is-active --quiet "$LIVE"
    check_auth
    trap - EXIT
    printf 'WAREHOUSE_RC3_APPLIED: Warehouse 8081 ready; Live 8080 untouched.\n'
    ;;
  *)
    fail "Usage: $0 --check | --apply"
    ;;
esac
