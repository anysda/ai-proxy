#!/usr/bin/env bash
# Minimal systemctl stand-in for local runs (state kept under $FAKE_SYSTEMCTL_STATE).
set -euo pipefail
state_dir="${FAKE_SYSTEMCTL_STATE:?}"
mkdir -p "$state_dir"
unit=""
action=""
for arg in "$@"; do
  case "$arg" in
    -*) ;;
    start|stop|restart|is-active|is-enabled|enable|disable|show|daemon-reload) action="$arg" ;;
    *) unit="$arg" ;;
  esac
done
if [[ "$action" == "daemon-reload" || -z "$unit" ]]; then
  exit 0
fi
unit_file="$state_dir/$unit"
case "$action" in
  start)
    touch "$unit_file"
    ;;
  stop)
    rm -f "$unit_file"
    ;;
  restart)
    touch "$unit_file"
    ;;
  is-active)
    if [[ -f "$unit_file" ]]; then
      echo active
      exit 0
    fi
    echo inactive
    exit 3
    ;;
  is-enabled)
    echo enabled
    exit 0
    ;;
  enable|disable)
    ;;
  show)
    echo success
    ;;
  *)
    exit 0
    ;;
esac
