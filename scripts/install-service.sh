#!/usr/bin/env bash
# Install (or remove with --remove) a systemd service that watches data/inbox and serves the reports on port 8080.
set -euo pipefail
REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
UNIT=/etc/systemd/system/sleep-sounds.service
if [ "${1:-}" = "--remove" ]; then
  sudo systemctl disable --now sleep-sounds.service || true
  sudo rm -f "$UNIT"; sudo systemctl daemon-reload; echo removed; exit 0
fi
[ -x "$REPO/.venv/bin/python" ] || { echo "run ./setup.sh first"; exit 1; }
sed -e "s#@REPO@#$REPO#g" -e "s#@USER@#$(id -un)#g" "$REPO/systemd/sleep-sounds.service.template" | sudo tee "$UNIT" >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now sleep-sounds.service
sleep 2
systemctl --no-pager --lines=5 status sleep-sounds.service || true
echo "Inbox: $REPO/data/inbox     Reports: http://$(hostname -I | awk '{print $1}'):8080/"
echo "Logs:  journalctl -u sleep-sounds -f"
