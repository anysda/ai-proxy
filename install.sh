#!/usr/bin/env bash
# ai-proxy installer entry point.
#
#   ./install.sh                     install, repair or update
#   ./install.sh status              address, version, certificate, services, tokens
#   ./install.sh doctor              diagnostics, non-zero exit on failure
#   ./install.sh reset-password      new password once, end every session
#   ./install.sh --development       local install without download verification
#
# Every change is made by the step modules under lib/, in the installation
# contract's order. The installer never writes secrets to the terminal except
# the one-time panel password in the final report; with oidc.yaml in the
# repository root the panel signs in through Authentik and has no password.
set -Eeuo pipefail

AIP_REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
export AIP_REPO_ROOT

# shellcheck source=lib/common.sh
source "$AIP_REPO_ROOT/lib/common.sh"
# shellcheck source=lib/oidc.sh
source "$AIP_REPO_ROOT/lib/oidc.sh"
# shellcheck source=lib/preflight.sh
source "$AIP_REPO_ROOT/lib/preflight.sh"
# shellcheck source=lib/base.sh
source "$AIP_REPO_ROOT/lib/base.sh"
# shellcheck source=lib/users.sh
source "$AIP_REPO_ROOT/lib/users.sh"
# shellcheck source=lib/python.sh
source "$AIP_REPO_ROOT/lib/python.sh"
# shellcheck source=lib/components.sh
source "$AIP_REPO_ROOT/lib/components.sh"
# shellcheck source=lib/reality.sh
source "$AIP_REPO_ROOT/lib/reality.sh"
# shellcheck source=lib/units.sh
source "$AIP_REPO_ROOT/lib/units.sh"
# shellcheck source=lib/configs.sh
source "$AIP_REPO_ROOT/lib/configs.sh"
# shellcheck source=lib/panel.sh
source "$AIP_REPO_ROOT/lib/panel.sh"
# shellcheck source=lib/firewall.sh
source "$AIP_REPO_ROOT/lib/firewall.sh"
# shellcheck source=lib/services.sh
source "$AIP_REPO_ROOT/lib/services.sh"
# shellcheck source=lib/verify.sh
source "$AIP_REPO_ROOT/lib/verify.sh"
# shellcheck source=lib/report.sh
source "$AIP_REPO_ROOT/lib/report.sh"
# shellcheck source=lib/commands.sh
source "$AIP_REPO_ROOT/lib/commands.sh"

aip_step() {
  local name=$1
  local function=$2
  aip_log "----- $name -----"
  "$function"
}

aip_take_snapshot() {
  local output=""
  local path=""
  local unit
  aip_log "taking a snapshot of the database and the configs before updating"
  if ! output="$(aip_api_cli snapshot)"; then
    aip_fail "could not create the pre-update snapshot" \
      "check the API CLI (ai_proxy_api snapshot) and run ./install.sh again"
  fi
  path="${output##*$'\n'}"
  case "$path" in
    "$AIP_SNAPSHOTS"/*) ;;
    *)
      aip_fail "the API returned a snapshot outside $AIP_SNAPSHOTS" \
        "check the API CLI (ai_proxy_api snapshot) and run ./install.sh again"
      ;;
  esac
  if [ -L "$path" ] || [ ! -d "$path" ] || [ ! -f "$path/panel.db" ]; then
    aip_fail "the API did not return a usable snapshot path" \
      "check the API CLI (ai_proxy_api snapshot) and run ./install.sh again"
  fi
  if ! python3 - "$path/panel.db" <<'PY'
import sqlite3
import sys

connection = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
try:
    result = connection.execute("PRAGMA integrity_check").fetchone()
finally:
    connection.close()
raise SystemExit(0 if result and result[0] == "ok" else 1)
PY
  then
    aip_fail "the pre-update snapshot failed its SQLite integrity check" \
      "remove the invalid snapshot and run ./install.sh again"
  fi
  install -d -m 0700 "$path/systemd" "$path/browser-assets"
  for unit in "${AIP_SYSTEMD_UNITS[@]}"; do
    if [ -f "/etc/systemd/system/$unit" ]; then
      cp -a -- "/etc/systemd/system/$unit" "$path/systemd/$unit"
    fi
  done
  if [ -d "$AIP_OPT/browser" ]; then
    cp -a -- "$AIP_OPT/browser/." "$path/browser-assets/"
  fi
  AIP_PREUPDATE_UNITS=()
  for unit in "$AIP_CLAUDE_UNIT" "$AIP_OPENAI_UNIT" "$AIP_API_UNIT" "$AIP_REALITY_UNIT" caddy; do
    if aip_service_active "$unit"; then
      AIP_PREUPDATE_UNITS+=("$unit")
    fi
  done
  AIP_SNAPSHOT_PATH="$path"
  AIP_ROLLBACK_ARMED=1
  aip_log "snapshot created at $AIP_SNAPSHOT_PATH (restored automatically on failure)"
}

aip_install() {
  trap 'aip_on_error $? $LINENO' ERR

  AIP_MODE="$(aip_detect_mode)"
  local version
  version="$(aip_git_version)"
  aip_log "ai-proxy installer $version (mode: $AIP_MODE, development: $AIP_DEVELOPMENT)"
  if [ "$AIP_MODE" = repair ]; then
    aip_log "existing installation found: $AIP_INSTALL_JSON; repairing and updating in place"
  else
    aip_log "no existing installation found; this is a fresh install"
  fi
  aip_acquire_lock
  # One temp directory on the root filesystem for the whole run; stale dirs from
  # killed runs are removed first (the lock guarantees no concurrent run).
  aip_cleanup_stale_tmpdirs
  aip_init_tmpdir

  aip_step preflight aip_step_preflight
  aip_preflight_repo_clean
  # A new commit can arrive before its CI image. Leave the running installation alone until it verifies.
  aip_step panel-artifact aip_prepare_panel
  if [ "$AIP_MODE" = repair ]; then
    aip_take_snapshot
  else
    aip_log "fresh install: no snapshot to take"
  fi

  aip_step base aip_step_base
  aip_step users aip_step_users
  aip_step python aip_step_python
  aip_step components aip_step_components
  aip_step reality aip_step_reality
  aip_step units aip_step_units
  aip_step configs aip_step_configs
  aip_step panel aip_step_panel
  aip_step firewall aip_step_firewall
  aip_step services aip_step_services
  aip_step verify aip_step_verify
  aip_step report aip_step_report

  AIP_ROLLBACK_ARMED=0
  trap - ERR
  aip_log "installation complete"
}

aip_main() {
  local parse_rc=0
  aip_parse_args "$@" || parse_rc=$?
  if [ "$parse_rc" -ne 0 ]; then
    aip_usage >&2
    exit 2
  fi
  trap 'aip_cleanup' EXIT
  trap 'aip_fail "the run was interrupted" "run ./install.sh again"' INT
  trap 'aip_fail "the run was interrupted" "run ./install.sh again"' TERM
  case "$AIP_COMMAND" in
    install)
      aip_install
      ;;
    status)
      aip_command_status
      ;;
    doctor)
      aip_command_doctor
      ;;
    reset-password)
      aip_command_reset_password
      ;;
    help)
      aip_command_help
      ;;
    *)
      aip_error "unknown command: $AIP_COMMAND"
      aip_usage >&2
      exit 2
      ;;
  esac
}

aip_main "$@"
