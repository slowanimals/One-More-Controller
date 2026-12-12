#!/usr/bin/env bash
# One-time setup for the bridge on a Raspberry Pi (Raspberry Pi OS Bookworm or
# newer) or any Debian/Ubuntu Linux machine with Bluetooth.
#
#   ./setup-pi.sh            install everything
#   ./setup-pi.sh --service  also start the bridge automatically at boot
set -euo pipefail
cd "$(dirname "$0")"
DIR="$PWD"

echo "==> Installing system packages (needs sudo)"
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-dev pkg-config \
  libdbus-1-dev libglib2.0-dev libcairo2-dev libgirepository1.0-dev bluez

echo "==> Creating Python environment in .venv"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install nuxbt -r bridge/requirements.txt

echo "==> Turning off BlueZ's input plugin so the Pi can act as a controller"
# This stops the Pi from using Bluetooth keyboards/mice itself. Undo later
# with: sudo .venv/bin/nuxbt toggle
if ! sudo .venv/bin/nuxbt check 2>/dev/null | grep -qi "disabled"; then
  sudo .venv/bin/nuxbt toggle || echo "   (could not toggle automatically; run: sudo .venv/bin/nuxbt toggle)"
fi

if [[ "${1:-}" == "--service" ]]; then
  echo "==> Installing systemd service 'phone-pad'"
  sudo tee /etc/systemd/system/phone-pad.service >/dev/null <<EOF
[Unit]
Description=Phone Pad bridge (iPhone -> Switch controller)
After=bluetooth.target network-online.target
Wants=network-online.target

[Service]
ExecStart=$DIR/.venv/bin/python $DIR/bridge/server.py
WorkingDirectory=$DIR/bridge
Restart=on-failure
User=root

[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now phone-pad
  echo "   Logs: journalctl -u phone-pad -f"
fi

echo
echo "Done. Start it with:  sudo $DIR/.venv/bin/python $DIR/bridge/server.py"
