#!/usr/bin/env bash
# Supervise TigerVNC, app-mode Chrome and websockify in one private cgroup.
# Only websockify is reachable by Caddy, and only on 127.0.0.1:8444.
set -Eeuo pipefail

readonly DISPLAY_NUMBER=1
readonly VNC_PORT=5901
readonly WEBSOCKET_PORT=8444
readonly INTERFACE=127.0.0.1
readonly STARTUP_SCRIPT=/opt/ai-proxy/browser/xstartup
readonly HOME_DIR=/var/lib/ai-proxy/browser
readonly PROFILE_DIR="$HOME_DIR/profile"
readonly ACTION_FIFO=/var/lib/ai-proxy/browser-action
readonly TIMEZONE_FILE=/etc/ai-proxy/browser-timezone
readonly CHROME=/opt/google/chrome/google-chrome
readonly MAX_ACTION_URL=2048

log() {
  printf 'ai-proxy browser: %s\n' "$*" >&2
}

if [ "${EUID:-$(id -u)}" -eq 0 ]; then
  log "refusing to run as root; the unit runs this script as the browser user"
  exit 1
fi
for command in Xtigervnc /usr/bin/python3 xdotool xmodmap; do
  if ! command -v "$command" >/dev/null 2>&1; then
    log "$command is not installed; run ./install.sh again"
    exit 1
  fi
done
if [ ! -x "$STARTUP_SCRIPT" ] || [ ! -x "$CHROME" ]; then
  log "the browser assets are incomplete; run ./install.sh again"
  exit 1
fi
if [ -L "$ACTION_FIFO" ] || [ ! -p "$ACTION_FIFO" ]; then
  log "$ACTION_FIFO is missing or is not a real FIFO"
  exit 1
fi

umask 0077
export HOME="$HOME_DIR"
export DISPLAY=":${DISPLAY_NUMBER}"
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
export TZ=UTC
if [ -s "$TIMEZONE_FILE" ]; then
  TZ="$(head -n 1 "$TIMEZONE_FILE" | tr -d '\r\n')"
  export TZ
fi
mkdir -p "$HOME_DIR" "$PROFILE_DIR"

valid_action_url() {
  local url=$1
  [ "${#url}" -le "$MAX_ACTION_URL" ] || return 1
  [[ $url =~ ^https?://[^[:space:][:cntrl:]]+$ ]]
}

# Each app window is one panel tab: no browser tabs, omnibox, avatar or menu.
run_action() {
  local action=$1 url=$2
  case "$action" in
    new-tab) ;;
    *)
      log "ignoring an invalid browser action"
      return 0
      ;;
  esac
  if ! valid_action_url "$url"; then
    log "ignoring an invalid browser URL"
    return 0
  fi
  "$CHROME" --user-data-dir="$PROFILE_DIR" --app="$url" >/dev/null 2>&1 &
}

consume_actions() {
  local line
  # O_RDWR keeps the FIFO open between independent nonblocking API writes.
  while IFS= read -r line; do
    run_action "${line%%$'\t'*}" "${line#*$'\t'}"
  done <>"$ACTION_FIFO"
}

children=()
# shellcheck disable=SC2317 # invoked by the EXIT and signal traps
cleanup() {
  trap - EXIT INT TERM
  local pid
  for pid in "${children[@]}"; do
    kill "$pid" >/dev/null 2>&1 || true
  done
  for pid in "${children[@]}"; do
    wait "$pid" >/dev/null 2>&1 || true
  done
}
trap cleanup EXIT
trap 'exit 0' INT TERM

# One X/RFB server supplies damage-driven updates and the UTF-8 Extended Clipboard.
# A higher damage-rate ceiling cuts the wait for interactive repaints; idle is unchanged.
# Disable raw scancodes: use the layout-resolved keysym supplied by noVNC.
Xtigervnc "$DISPLAY" -geometry 1280x800 -depth 24 -nolisten tcp -ac -noreset -nocursor -AlwaysShared=1 \
  -localhost -interface "$INTERFACE" -UseIPv6=0 -rfbport "$VNC_PORT" -SecurityTypes None \
  -FrameRate=120 -RawKeyboard=0 -SetPrimary=0 -SendPrimary=0 &
children+=("$!")

# The socket, not an arbitrary delay, is the X server readiness event.
for _ in {1..200}; do
  if [ -S "/tmp/.X11-unix/X${DISPLAY_NUMBER}" ]; then
    break
  fi
  if ! kill -0 "${children[0]}" >/dev/null 2>&1; then
    log "Xtigervnc exited before creating the display socket"
    exit 1
  fi
  sleep 0.05
done
if [ ! -S "/tmp/.X11-unix/X${DISPLAY_NUMBER}" ]; then
  log "Xtigervnc did not create the display socket within 10 seconds"
  exit 1
fi

xmodmap /opt/ai-proxy/browser/russian-keysyms
"$STARTUP_SCRIPT" &
children+=("$!")
consume_actions &
children+=("$!")
# Load the bridge alongside Chrome. Its listener remains the API readiness signal,
# so bind only after Chrome has a visible window on this private display.
/usr/bin/python3 - --heartbeat=30 "$INTERFACE:$WEBSOCKET_PORT" "$INTERFACE:$VNC_PORT" <<'PY' &
import multiprocessing
import subprocess
import sys
import time

from websockify.websocketproxy import websockify_init

deadline = time.monotonic() + 20
while subprocess.run(
    ["xdotool", "search", "--limit", "1", "--onlyvisible", "--class", "google-chrome"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
).returncode != 0:
    if time.monotonic() >= deadline:
        sys.exit("ai-proxy browser: Chrome did not create a visible window within 20 seconds")
    time.sleep(0.05)
# Window mapping may reposition the pointer; park it before accepting viewer input.
subprocess.run(["xdotool", "mousemove", "1279", "799"], check=True)
# Python 3.14 defaults to forkserver, which cannot import this stdin entry point.
multiprocessing.set_start_method("fork")
websockify_init()
PY
children+=("$!")

# Any lost desktop or transport process makes the whole unit stop cleanly.
status=0
wait -n "${children[@]}" || status=$?
exit "$status"
