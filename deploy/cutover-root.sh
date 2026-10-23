#!/usr/bin/env bash
# Maintenance-window cutover: legacy 8080 -> Live 8080 + Warehouse 8081.
# Run as root on Ubuntu Vision PC. No database, config or backup deletion.
set -Eeuo pipefail

OLD="tunglam-apriltag.service"
LIVE="tunglam-live-monitor.service"
WAREHOUSE="tunglam-warehouse-vision.service"
RELEASE="/home/aubot/TungLamvsAprilTag-split-20261023-1535"
LINK="/home/aubot/TungLamvsAprilTag-split-current"
BACKUP="/home/aubot/deploy-backups/pre-split-20261023-1535"

if (( EUID != 0 )); then
  echo "Please run: sudo bash $0" >&2
  exit 2
fi
if [[ "$(readlink -f "$LINK")" != "$RELEASE" ]]; then
  echo "Release symlink does not match verified stage." >&2
  exit 2
fi
for target in "$BACKUP/release.tar.gz" "$BACKUP/sqlite/warehouse-slot-history.db" \
  "$RELEASE/config/live.toml" "$RELEASE/config/warehouse.toml" \
  "$RELEASE/deploy/systemd/$LIVE" "$RELEASE/deploy/systemd/$WAREHOUSE" \
  /etc/tunglam-apriltag/webui.env; do
  [[ -f "$target" ]] || { echo "Missing prerequisite: $target" >&2; exit 2; }
done
systemctl is-active --quiet "$OLD" || { echo "Legacy service is not active; stop." >&2; exit 2; }
if systemctl is-active --quiet "$LIVE" || systemctl is-active --quiet "$WAREHOUSE"; then
  echo "A split service is already active; stop and inspect." >&2
  exit 2
fi

rollback() {
  trap - ERR
  echo "Cutover failed. Attempting to restore legacy service..." >&2
  systemctl disable --now "$WAREHOUSE" "$LIVE" || true
  systemctl enable --now "$OLD" || true
  systemctl is-active "$OLD" || true
  echo "Verify the legacy WebUI at http://127.0.0.1:8080/." >&2
}
trap rollback ERR

install -o root -g root -m 0644 "$RELEASE/deploy/systemd/$LIVE" "/etc/systemd/system/$LIVE"
install -o root -g root -m 0644 "$RELEASE/deploy/systemd/$WAREHOUSE" "/etc/systemd/system/$WAREHOUSE"
systemctl daemon-reload
systemctl disable --now "$OLD"
systemctl enable --now "$LIVE"
systemctl enable --now "$WAREHOUSE"

sleep 8
systemctl is-active --quiet "$LIVE"
systemctl is-active --quiet "$WAREHOUSE"
curl -fsSL --max-time 8 -o /dev/null http://127.0.0.1:8080/
curl -fsSL --max-time 8 -o /dev/null http://127.0.0.1:8081/

trap - ERR
echo "CUTOVER_SUCCESS: Live=8080, Warehouse=8081; legacy disabled."
echo "Next: verify 3 Live cameras, 2 AprilTag cameras, 25 slots and MQTT consumer behavior."
