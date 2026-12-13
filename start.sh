#!/usr/bin/env bash
# Start Phone Pad: one command, nothing to remember.
#
#   ./start.sh                  start the bridge and open the dashboard (on a Mac, as
#                               the Connect Anything app); its Bluetooth is the controller
#   ./start.sh --browser        Mac: dashboard in the browser instead of the app
#   ./start.sh --backend board  use the Pico W board instead (firmware/; no sudo)
#   ./start.sh --dry-run        test mode anywhere (no Switch, no sudo)
#   ./start.sh --service        start automatically at every boot (Linux)
#
# Any other options go to bridge/server.py (--type left, --pair, --port 9000, --board ADDR).
set -euo pipefail
cd "$(dirname "$0")"
DIR="$PWD"

bold=$'\033[1m'; dim=$'\033[2m'; off=$'\033[0m'
[[ -t 1 ]] || { bold=""; dim=""; off=""; }
say() { echo "${bold}==>${off} $*"; }

ARGS=("$@")
PORT=8080
DRY=0
BOARD=0
BROWSER=0
for ((i = 0; i < ${#ARGS[@]}; i++)); do
  case "${ARGS[i]}" in
    --port) PORT="${ARGS[i + 1]:-8080}" ;;
    --port=*) PORT="${ARGS[i]#--port=}" ;;
    --dry-run) DRY=1 ;;
    --backend) [[ "${ARGS[i + 1]:-}" == board ]] && BOARD=1 ;;
    --backend=board) BOARD=1 ;;
    --browser) BROWSER=1 ;;
    --service) exec ./setup-pi.sh --service ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  esac
done
# --browser is for this script only, not the bridge.
if [[ $BROWSER -eq 1 ]]; then
  KEEP=(); for a in "${ARGS[@]}"; do [[ "$a" == --browser ]] || KEEP+=("$a"); done
  ARGS=("${KEEP[@]+"${KEEP[@]}"}")
fi
DASH="http://localhost:$PORT/bridge"

# Open the dashboard in a browser, as the desktop user (never as root).
open_dashboard() {
  if [[ "$(uname)" == Darwin ]]; then
    open "$DASH"
  elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] && command -v xdg-open >/dev/null; then
    if [[ $EUID -eq 0 && -n "${SUDO_USER:-}" ]]; then
      sudo -u "$SUDO_USER" env DISPLAY="${DISPLAY:-}" WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-}" \
        XDG_RUNTIME_DIR="/run/user/$(id -u "$SUDO_USER")" xdg-open "$DASH"
    else
      xdg-open "$DASH"
    fi
  fi
} >/dev/null 2>&1

# Wait for the bridge to answer, then open the dashboard once.
open_when_ready() {
  for _ in $(seq 1 120); do
    if curl -fs -o /dev/null "$DASH" 2>/dev/null; then open_dashboard || true; return; fi
    sleep 0.5
  done
}

if [[ "$(uname)" == Darwin ]]; then
  # macOS: only Python packages are needed (no Bluetooth setup, no sudo).
  if ! .venv/bin/python -c 'import aiohttp, qrcode, IOBluetooth, GameController, hid' 2>/dev/null; then
    say "First run: setting up Python packages (about a minute)"
    python3 -m venv .venv
    .venv/bin/pip install -q --upgrade pip
    .venv/bin/pip install -q -r bridge/requirements.txt
  fi
  # The app: a native window that runs the bridge itself (app/build.sh).
  APP="$HOME/Applications/Connect Anything.app"
  APP_BIN="$APP/Contents/MacOS/ConnectAnything"
  if [[ $BROWSER -eq 0 ]] && xcrun --find clang >/dev/null 2>&1; then
    if [[ ! -x "$APP_BIN" || app/main.m -nt "$APP_BIN" || app/build.sh -nt "$APP_BIN" ]] ||
       [[ "$(/usr/libexec/PlistBuddy -c 'Print :RepoPath' "$APP/Contents/Info.plist" 2>/dev/null)" != "$DIR" ]]; then
      say "Building the Connect Anything app (once)"
      app/build.sh >/dev/null || BROWSER=1
    fi
    if [[ $BROWSER -eq 0 ]]; then
      say "Opening Connect Anything ${dim}(it runs the bridge; quit the app to stop it)${off}"
      exec open "$APP" --args "${ARGS[@]+"${ARGS[@]}"}"
    fi
  fi
  if [[ $DRY -eq 1 ]]; then say "Starting in test mode. Opening ${bold}$DASH${off}"
  else say "Starting. This Mac's Bluetooth will act as the controller. Opening ${bold}$DASH${off}"; fi
  open_when_ready &
  exec .venv/bin/python bridge/server.py "${ARGS[@]+"${ARGS[@]}"}"
fi

# Linux / Raspberry Pi
if systemctl is-active --quiet phone-pad 2>/dev/null; then
  say "Phone Pad is already running as a service."
  echo "    Dashboard: ${bold}http://$(hostname -I 2>/dev/null | awk '{print $1}'):$PORT/bridge${off}"
  echo "    ${dim}Logs: journalctl -u phone-pad -f    Stop: sudo systemctl stop phone-pad${off}"
  open_dashboard || true
  exit 0
fi

if ! .venv/bin/python -c 'import aiohttp, qrcode' 2>/dev/null ||
   { [[ $DRY -eq 0 && $BOARD -eq 0 ]] && ! .venv/bin/python -c 'import nuxbt' 2>/dev/null; }; then
  say "First run: installing everything (a few minutes, needs sudo once)"
  ./setup-pi.sh
fi
# Added later (Connect Anything): install it without redoing the whole setup.
if ! .venv/bin/python -c 'import evdev' 2>/dev/null; then
  say "Installing evdev (reads other input devices)"
  .venv/bin/pip install -q evdev || echo "    (couldn't install evdev: other devices stay off)"
fi

if [[ $DRY -eq 0 && $BOARD -eq 0 && $EUID -ne 0 ]]; then
  say "Bluetooth needs administrator rights: asking for your password"
  exec sudo --preserve-env=DISPLAY,WAYLAND_DISPLAY,XAUTHORITY "$0" "$@"
fi

open_when_ready &
exec "$DIR/.venv/bin/python" "$DIR/bridge/server.py" "${ARGS[@]+"${ARGS[@]}"}"
