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
sudo apt-get install -y python3 python3-venv python3-dev pkg-config gcc \
  libdbus-1-dev libglib2.0-dev libcairo2-dev libgirepository1.0-dev bluez

echo "==> Finding Python 3.11 or newer (NUXBT needs it)"
PY=""
# The Python must also have Bluetooth sockets (socket.AF_BLUETOOTH). uv/pyenv
# "standalone" builds (e.g. ~/.local/bin/python3.13 from 'uv python install')
# lack them, and the controller then crashes on connect. Prefer /usr/bin.
has_py() {
  "$1" -c 'import sys, socket; sys.exit(sys.version_info < (3, 11) or not hasattr(socket, "AF_BLUETOOTH"))' 2>/dev/null
}
for cand in /usr/bin/python3 /usr/bin/python3.13 /usr/bin/python3.12 /usr/bin/python3.11 \
            python3 python3.13 python3.12 python3.11; do
  if command -v "$cand" >/dev/null 2>&1 && has_py "$cand"; then
    PY="$cand"; break
  fi
done
if [[ -z "$PY" ]]; then
  # Ubuntu 22.04 ships 3.10 but has 3.11 in its repos; try that.
  sudo apt-get install -y python3.11 python3.11-venv python3.11-dev 2>/dev/null &&
    has_py /usr/bin/python3.11 && PY=/usr/bin/python3.11
fi
if [[ -z "$PY" ]]; then
  echo "!! NUXBT needs Python 3.11+ built with Bluetooth support, and none was found."
  echo "   Upgrade the OS (Raspberry Pi OS Bookworm, Debian 12, Ubuntu 24.04 all work)"
  echo "   or install the distro's python3.11 package. uv/pyenv builds will NOT work."
  exit 1
fi
echo "   using $PY ($("$PY" --version))"

echo "==> Creating Python environment in .venv"
rm -rf .venv
"$PY" -m venv .venv
.venv/bin/pip install --upgrade pip
# PyGObject 3.51+ needs GLib 2.80+; older distros (Pi OS Bookworm, Ubuntu
# 22.04) must stay on 3.50.x or the build fails.
PIN=()
if ! pkg-config --atleast-version=2.80 glib-2.0; then
  PIN=("PyGObject<3.51")
else
  sudo apt-get install -y libgirepository-2.0-dev
fi
.venv/bin/pip install nuxbt ${PIN[@]+"${PIN[@]}"} -r bridge/requirements.txt

echo "==> Turning off BlueZ's input plugin so the Pi can act as a controller"
# This stops the Pi from using Bluetooth keyboards/mice itself while Bluetooth
# runs this way. NUXBT keeps the override in /run, so a reboot undoes it; the
# bridge re-applies it every time it starts. ("nuxbt check" prints "Disabled"
# when the override is NOT applied.)
sudo .venv/bin/python -c 'from nuxbt.bluez import is_nuxbt_plugin_enabled as on, toggle_clean_bluez as t; on() or t(True)' ||
  echo "   (could not switch it now; the bridge tries again when it starts)"

# Desktop shortcut (Raspberry Pi OS desktop and other Linux desktops): start
# Phone Pad with a double-click. Opens a terminal for the sudo password.
if [[ -d /usr/share/applications && $EUID -ne 0 ]]; then
  mkdir -p "$HOME/.local/share/applications"
  cat > "$HOME/.local/share/applications/phone-pad.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Phone Pad
Comment=Use your iPhone as a Nintendo Switch controller
Exec=$DIR/start.sh
Icon=$DIR/web/icon-512.png
Terminal=true
Categories=Game;
EOF
  echo "==> Added 'Phone Pad' to the desktop menu (Games)"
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
if [[ "${1:-}" == "--service" ]]; then
  echo "Done. Phone Pad starts at every boot. Dashboard: http://$(hostname -I | awk '{print $1}'):8080/bridge"
else
  echo "Done. Start it with:  $DIR/start.sh"
fi
