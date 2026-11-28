# shellcheck shell=bash
# Shared defaults and helpers for the ai-proxy installer.
#
# Sourcing this file only defines variables and functions: it never touches the
# machine, so the shell test harness can source it safely. Every path can be
# overridden through the environment, which is what the tests use.

# --- paths and defaults -------------------------------------------------------

# shellcheck disable=SC2034 # consumed by the other lib modules
AIP_REPO_ROOT="${AIP_REPO_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)}"
# shellcheck disable=SC2034
AIP_OPT="${AIP_OPT:-/opt/ai-proxy}"
# shellcheck disable=SC2034
AIP_ETC="${AIP_ETC:-/etc/ai-proxy}"
# shellcheck disable=SC2034
AIP_DATA="${AIP_DATA:-/var/lib/ai-proxy}"
# shellcheck disable=SC2034
AIP_DB="${AIP_DB:-$AIP_DATA/panel.db}"
# shellcheck disable=SC2034
AIP_SECRETS="${AIP_SECRETS:-$AIP_DATA/secrets}"
# shellcheck disable=SC2034
AIP_SNAPSHOTS="${AIP_SNAPSHOTS:-$AIP_DATA/snapshots}"
# shellcheck disable=SC2034
AIP_VENV="${AIP_VENV:-$AIP_OPT/venv}"
# shellcheck disable=SC2034
AIP_API_SRC="${AIP_API_SRC:-$AIP_OPT/api/src}"
# shellcheck disable=SC2034
AIP_INSTALL_JSON="${AIP_INSTALL_JSON:-$AIP_DATA/install.json}"
# shellcheck disable=SC2034
AIP_LOCK_FILE="${AIP_LOCK_FILE:-/run/lock/ai-proxy-install.lock}"
# shellcheck disable=SC2034
AIP_STATE_DIR="${AIP_STATE_DIR:-/run/ai-proxy}"
# shellcheck disable=SC2034
AIP_VERSIONS_FILE="$AIP_REPO_ROOT/infra/versions.yml"
# shellcheck disable=SC2034
AIP_API_PYTHON="$AIP_VENV/bin/python"

# Unit names. Kept in one place because several steps refer to them.
# shellcheck disable=SC2034
AIP_API_UNIT=ai-proxy-api
# shellcheck disable=SC2034
AIP_CLAUDE_UNIT=ai-proxy-claude
# shellcheck disable=SC2034
AIP_OPENAI_UNIT=ai-proxy-openai
# shellcheck disable=SC2034
AIP_BROWSER_UNIT=ai-proxy-browser
# shellcheck disable=SC2034
AIP_LOOPBACK_UNIT=ai-proxy-loopback
# shellcheck disable=SC2034
AIP_NOIPV6_UNIT=ai-proxy-noipv6
# shellcheck disable=SC2034
AIP_REALITY_UNIT=ai-proxy-reality

# Reality server tree: the installer writes server.json, the panel API renders
# config.json from it and the client UUIDs.
# shellcheck disable=SC2034
AIP_REALITY_DIR="${AIP_REALITY_DIR:-$AIP_ETC/reality}"
# shellcheck disable=SC2034
AIP_REALITY_USER=aip-reality
# shellcheck disable=SC2034
AIP_REALITY_SERVER_JSON="$AIP_REALITY_DIR/server.json"
# shellcheck disable=SC2034
AIP_REALITY_CONFIG="$AIP_REALITY_DIR/config.json"
# shellcheck disable=SC2034
AIP_XRAY_BIN="${AIP_XRAY_BIN:-$AIP_OPT/bin/xray}"

# Ports.
# shellcheck disable=SC2034
AIP_PORT_HTTP=80
# TCP 443 belongs to the Xray Reality inbound.
# shellcheck disable=SC2034
AIP_PORT_REALITY=443
# The panel, its API, the relays and the browser websocket share one caddy site.
# shellcheck disable=SC2034
AIP_PORT_PANEL=8443
# shellcheck disable=SC2034
AIP_PORT_WEBSOCKIFY=8444
# shellcheck disable=SC2034
AIP_PORT_X11VNC=5901
# shellcheck disable=SC2034
AIP_PORT_CLAUDE_RELAY=8317
# shellcheck disable=SC2034
AIP_PORT_OPENAI_RELAY=8318
# shellcheck disable=SC2034
AIP_PORT_API=8090
# Loopback-only Caddy listener that forwards the relay OAuth callback paths the
# remote browser may reach; it is not exposed outside the host.
# shellcheck disable=SC2034
AIP_PORT_OAUTH_PROXY=8082

# Public IPv4 discovery endpoints, tried in order.
# shellcheck disable=SC2034
AIP_IP_PROVIDERS=(
  "https://api.ipify.org"
  "https://ifconfig.me/ip"
  "https://icanhazip.com"
  "https://ipv4.icanhazip.com"
)

# Connectivity required before anything is downloaded.
# shellcheck disable=SC2034
AIP_CONNECTIVITY_HOSTS=(
  "https://github.com"
  "https://pypi.org"
  "https://deb.debian.org"
  "https://objects.githubusercontent.com"
)

# Runtime state, mutated by install.sh.
# shellcheck disable=SC2034
AIP_COMMAND="${AIP_COMMAND:-install}"
# shellcheck disable=SC2034
AIP_DEVELOPMENT="${AIP_DEVELOPMENT:-0}"
# shellcheck disable=SC2034
AIP_PUBLIC_IP="${AIP_PUBLIC_IP:-}"
# shellcheck disable=SC2034
AIP_MODE="${AIP_MODE:-}"
# shellcheck disable=SC2034
AIP_NEW_PASSWORD="${AIP_NEW_PASSWORD:-}"
# shellcheck disable=SC2034
AIP_CERT_NOT_AFTER="${AIP_CERT_NOT_AFTER:-}"
# shellcheck disable=SC2034
AIP_SNAPSHOT_PATH="${AIP_SNAPSHOT_PATH:-}"
# shellcheck disable=SC2034
AIP_ROLLBACK_ARMED=0
# shellcheck disable=SC2034
AIP_FAILING=0
# One temporary directory per run, on the root filesystem (not the small tmpfs
# /tmp on a 2 GiB server). AIP_TMPDIR is filled eagerly by aip_init_tmpdir;
# both variables are overridable so the shell tests never touch system paths.
# shellcheck disable=SC2034
AIP_TMPDIR="${AIP_TMPDIR:-}"
# shellcheck disable=SC2034
AIP_TMPDIR_BASE="${AIP_TMPDIR_BASE:-/var/tmp}"

# --- output -------------------------------------------------------------------

aip_log() {
  printf '==> %s\n' "$*" >&2
}

aip_say() {
  printf '%s\n' "$*"
}

aip_warn() {
  printf 'warning: %s\n' "$*" >&2
}

aip_error() {
  printf 'error: %s\n' "$*" >&2
}

aip_hint() {
  printf 'action: %s\n' "$*" >&2
}

# Refuse before the first change: reason, one action, the literal line
# "nothing changed" and exit code 1.
aip_refuse() {
  local reason=$1
  local action=${2:-}
  aip_error "$reason"
  if [ -n "$action" ]; then
    aip_hint "$action"
  fi
  printf 'nothing changed\n' >&2
  exit 1
}

# Fail after changes may have been made. Rolls back a repair snapshot first.
aip_fail() {
  local reason=$1
  local action=${2:-}
  if [ "$AIP_FAILING" = 1 ]; then
    exit 1
  fi
  AIP_FAILING=1
  set +e
  trap - ERR
  # Leave no on-demand browser or installer session behind on failure.
  if [ "${AIP_VERIFY_BROWSER_STARTED:-0}" = 1 ]; then
    systemctl stop "$AIP_BROWSER_UNIT" >/dev/null 2>&1 || true
  fi
  if [ -n "${AIP_VERIFY_SESSION_TOKEN:-}" ] && aip_api_cli_available; then
    aip_api_cli verify-session --revoke >/dev/null 2>&1 || true
  fi
  aip_rollback
  aip_error "$reason"
  if [ -n "$action" ]; then
    aip_hint "$action"
  fi
  if [ -n "$AIP_NEW_PASSWORD" ] && [ "${AIP_PASSWORD_PRINTED:-0}" = 0 ]; then
    aip_warn "a new panel password was generated but has not been shown; run ./install.sh reset-password to set a known one"
  fi
  aip_warn "the installation did not complete"
  exit 1
}

aip_on_error() {
  local rc=$1
  local line=$2
  trap - ERR
  aip_fail "an installation step failed: command exited with status $rc (install.sh line $line)" \
    "read the output above, fix the cause, then run ./install.sh again"
}

# Roll a repair/update back to the snapshot taken before the first change.
aip_rollback() {
  if [ "$AIP_ROLLBACK_ARMED" != 1 ]; then
    return 0
  fi
  AIP_ROLLBACK_ARMED=0
  aip_warn "restoring the snapshot taken before this update: $AIP_SNAPSHOT_PATH"
  local unit
  systemctl stop "$AIP_BROWSER_UNIT" "$AIP_API_UNIT" "$AIP_CLAUDE_UNIT" "$AIP_OPENAI_UNIT" \
    "$AIP_REALITY_UNIT" caddy >/dev/null 2>&1 || true
  if [ "${AIP_API_SOURCE_DEPLOYED:-0}" = 1 ] && [ -d "$AIP_OPT/api/src.prev" ]; then
    rm -rf -- "$AIP_OPT/api/src.failed"
    if [ -d "$AIP_API_SRC" ]; then
      mv -- "$AIP_API_SRC" "$AIP_OPT/api/src.failed"
    fi
    mv -- "$AIP_OPT/api/src.prev" "$AIP_API_SRC"
    rm -rf -- "$AIP_OPT/api/src.failed"
    AIP_API_SOURCE_DEPLOYED=0
  fi
  if [ -d "$AIP_SNAPSHOT_PATH/systemd" ]; then
    cp -a -- "$AIP_SNAPSHOT_PATH/systemd/." /etc/systemd/system/
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  if [ -d "$AIP_SNAPSHOT_PATH/browser-assets" ]; then
    cp -a -- "$AIP_SNAPSHOT_PATH/browser-assets/." "$AIP_OPT/browser/"
  fi
  if aip_api_cli restore "$AIP_SNAPSHOT_PATH"; then
    aip_warn "snapshot restored"
  else
    aip_error "snapshot restore failed; the snapshot is kept at $AIP_SNAPSHOT_PATH"
  fi
  if [ "${AIP_PANEL_DEPLOYED:-0}" = 1 ] && [ -d "$AIP_OPT/web.prev" ]; then
    rm -rf -- "$AIP_OPT/web.failed"
    if [ -d "$AIP_OPT/web" ]; then
      mv -- "$AIP_OPT/web" "$AIP_OPT/web.failed"
    fi
    mv -- "$AIP_OPT/web.prev" "$AIP_OPT/web"
    rm -rf -- "$AIP_OPT/web.failed"
    AIP_PANEL_DEPLOYED=0
  fi
  for unit in "${AIP_PREUPDATE_UNITS[@]}"; do
    systemctl start "$unit" >/dev/null 2>&1 || aip_error "could not restart $unit after rollback"
  done
}

# --- process and filesystem helpers ------------------------------------------

aip_have_cmd() {
  command -v "$1" >/dev/null 2>&1
}

aip_cleanup() {
  if [ -n "$AIP_TMPDIR" ] && [ -d "$AIP_TMPDIR" ]; then
    rm -rf -- "$AIP_TMPDIR"
  fi
  AIP_TMPDIR=""
}

# Remove temp directories left behind by killed or failed installer runs. Only
# real directories named ai-proxy-install.* under /tmp or the configured base
# are touched; the install lock guarantees no other run is using them. Call
# before aip_init_tmpdir so the current run's directory cannot match.
aip_cleanup_stale_tmpdirs() {
  local base dir
  for base in /tmp "$AIP_TMPDIR_BASE"; do
    if [ ! -d "$base" ]; then
      continue
    fi
    for dir in "$base"/ai-proxy-install.*; do
      if [ ! -d "$dir" ] || [ -L "$dir" ]; then
        continue
      fi
      rm -rf -- "$dir" 2>/dev/null || aip_warn "could not remove the stale installer directory $dir"
    done
  done
}

# Create the single temporary directory for this run on the root filesystem and
# keep it in AIP_TMPDIR. Call eagerly, outside any command substitution: a
# `$(aip_init_tmpdir)` assignment would run in a subshell and be lost, leaking
# one directory per call (which filled the tmpfs /tmp on the 2 GiB stand).
aip_init_tmpdir() {
  if [ -n "$AIP_TMPDIR" ]; then
    export AIP_TMPDIR
    return 0
  fi
  if [ ! -d "$AIP_TMPDIR_BASE" ]; then
    aip_fail "the temporary directory base $AIP_TMPDIR_BASE does not exist" \
      "create it or set AIP_TMPDIR_BASE to a writable directory on the root filesystem, then run ./install.sh again"
  fi
  AIP_TMPDIR="$(mktemp -d "$AIP_TMPDIR_BASE/ai-proxy-install.XXXXXX")" || \
    aip_fail "could not create a temporary directory under $AIP_TMPDIR_BASE" \
      "free space on the root filesystem or set AIP_TMPDIR_BASE to a writable directory, then run ./install.sh again"
  chmod 0700 "$AIP_TMPDIR" 2>/dev/null || true
  export AIP_TMPDIR
}

# Print the directory created for this run. Callers must reuse it with subpaths
# (for example "$(aip_mktempdir)/caddy"); the EXIT trap removes it.
aip_mktempdir() {
  if [ -z "$AIP_TMPDIR" ]; then
    aip_fail "the installer temporary directory was not initialised (internal error)" \
      "run ./install.sh again; if this persists, report the bug"
  fi
  printf '%s\n' "$AIP_TMPDIR"
}

# A concurrent second run must not interleave with this one.
aip_acquire_lock() {
  local lock_dir
  lock_dir="$(dirname -- "$AIP_LOCK_FILE")"
  if [ ! -d "$lock_dir" ]; then
    install -d -m 0755 "$lock_dir"
  fi
  exec 9>"$AIP_LOCK_FILE"
  if ! flock --nonblock 9; then
    aip_refuse "another ai-proxy operation is already running" \
      "wait for it to finish and run the command again"
  fi
}

aip_sha256_file() {
  sha256sum -- "$1" | cut -d' ' -f1
}

aip_sha256_of_text() {
  printf '%s' "$1" | sha256sum | cut -d' ' -f1
}

# Deterministic hash of a directory tree (paths plus content hashes).
aip_dir_hash() {
  local dir=$1
  if [ ! -d "$dir" ]; then
    printf 'absent\n'
    return 0
  fi
  (
    cd -- "$dir" || exit 1
    find . -type f -print0 | sort -z | xargs -0 -r sha256sum | sha256sum | cut -d' ' -f1
  )
}

# The version file is JSON, which is also valid YAML 1.2. Keeping it in that
# subset lets the installer parse it before Python dependencies are installed.
aip_versions_get() {
  local file=$1
  local component=$2
  local key=$3
  python3 - "$file" "$component" "$key" <<'PY'
import json
import sys

path, component, key = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
except (OSError, ValueError) as exc:
    print(f"cannot read {path}: {exc}", file=sys.stderr)
    sys.exit(1)
node = data.get(component)
if not isinstance(node, dict) or key not in node:
    print(f"{path} has no key {component}.{key}", file=sys.stderr)
    sys.exit(1)
value = node[key]
if not isinstance(value, str):
    print(f"{path}: {component}.{key} is not a string", file=sys.stderr)
    sys.exit(1)
print(value)
PY
}

aip_read_password_line() {
  local line
  while IFS= read -r line; do
    case "$line" in
      PASSWORD=*)
        AIP_NEW_PASSWORD="${line#PASSWORD=}"
        ;;
    esac
  done <<< "$1"
}

# Wait until a command succeeds. Usage: aip_retry <seconds> <interval> <cmd...>
aip_retry() {
  local timeout=$1
  local interval=$2
  shift 2
  local deadline=$((SECONDS + timeout))
  while :; do
    if "$@"; then
      return 0
    fi
    if [ "$SECONDS" -ge "$deadline" ]; then
      return 1
    fi
    sleep "$interval"
  done
}

# --- public IPv4 --------------------------------------------------------------

# True only for globally routable unicast IPv4 addresses. Rejects private,
# loopback, link-local, CGNAT, multicast, documentation and reserved ranges.
aip_is_public_ipv4() {
  local ip=${1:-}
  local o1 o2 o3 o4
  if [[ ! "$ip" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]]; then
    return 1
  fi
  o1=$((10#${BASH_REMATCH[1]}))
  o2=$((10#${BASH_REMATCH[2]}))
  o3=$((10#${BASH_REMATCH[3]}))
  o4=$((10#${BASH_REMATCH[4]}))
  if [ "$o1" -gt 255 ] || [ "$o2" -gt 255 ] || [ "$o3" -gt 255 ] || [ "$o4" -gt 255 ]; then
    return 1
  fi
  # 0.0.0.0/8 "this network", 10/8, 127/8 loopback, 169.254/16 link-local,
  # 172.16/12, 192.168/16, 100.64/10 CGNAT, 192.0.0/24, 192.0.2/24,
  # 198.18/15 benchmark, 198.51.100/24, 203.0.113/24, 192.88.99/24,
  # 224/4 multicast and 240/4 reserved are not public unicast.
  if [ "$o1" -eq 0 ] || [ "$o1" -eq 10 ] || [ "$o1" -eq 127 ]; then
    return 1
  fi
  if [ "$o1" -eq 169 ] && [ "$o2" -eq 254 ]; then
    return 1
  fi
  if [ "$o1" -eq 172 ] && [ "$o2" -ge 16 ] && [ "$o2" -le 31 ]; then
    return 1
  fi
  if [ "$o1" -eq 192 ] && [ "$o2" -eq 168 ]; then
    return 1
  fi
  if [ "$o1" -eq 100 ] && [ "$o2" -ge 64 ] && [ "$o2" -le 127 ]; then
    return 1
  fi
  if [ "$o1" -eq 192 ] && [ "$o2" -eq 0 ]; then
    if [ "$o3" -eq 0 ] || [ "$o3" -eq 2 ]; then
      return 1
    fi
  fi
  if [ "$o1" -eq 198 ] && { [ "$o2" -eq 18 ] || [ "$o2" -eq 19 ]; }; then
    return 1
  fi
  if [ "$o1" -eq 198 ] && [ "$o2" -eq 51 ] && [ "$o3" -eq 100 ]; then
    return 1
  fi
  if [ "$o1" -eq 203 ] && [ "$o2" -eq 0 ] && [ "$o3" -eq 113 ]; then
    return 1
  fi
  if [ "$o1" -eq 192 ] && [ "$o2" -eq 88 ] && [ "$o3" -eq 99 ]; then
    return 1
  fi
  if [ "$o1" -ge 224 ]; then
    return 1
  fi
  return 0
}

# Print a validated public IPv4. AI_PROXY_IP wins when it is already public.
aip_detect_public_ipv4() {
  local candidate url
  if [ -n "${AI_PROXY_IP:-}" ]; then
    if aip_is_public_ipv4 "$AI_PROXY_IP"; then
      printf '%s\n' "$AI_PROXY_IP"
      return 0
    fi
    return 1
  fi
  for url in "${AIP_IP_PROVIDERS[@]}"; do
    if candidate="$(curl -4 -fsS --max-time 10 "$url" 2>/dev/null)"; then
      candidate="${candidate%%$'\n'*}"
      candidate="$(printf '%s' "$candidate" | tr -d '[:space:]')"
      if aip_is_public_ipv4 "$candidate"; then
        printf '%s\n' "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

# Resolve the address the installation runs on without requiring preflight.
aip_resolve_ip() {
  local ip=""
  if [ -n "$AIP_PUBLIC_IP" ]; then
    printf '%s\n' "$AIP_PUBLIC_IP"
    return 0
  fi
  if [ -f "$AIP_INSTALL_JSON" ]; then
    ip="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("ip",""))' "$AIP_INSTALL_JSON" 2>/dev/null || true)"
  fi
  if [ -z "$ip" ] && [ -n "${AI_PROXY_IP:-}" ] && aip_is_public_ipv4 "$AI_PROXY_IP"; then
    ip="$AI_PROXY_IP"
  fi
  if [ -z "$ip" ]; then
    ip="$(aip_detect_public_ipv4 2>/dev/null || true)"
  fi
  printf '%s\n' "$ip"
}

# --- ports --------------------------------------------------------------------

# 0: listening, 1: not listening, 2: cannot tell (ss missing or failed).
aip_port_listening() {
  local port=$1
  local out
  if ! aip_have_cmd ss; then
    return 2
  fi
  if ! out="$(ss -H -ltn "sport = :$port" 2>/dev/null)"; then
    return 2
  fi
  if [ -n "$out" ]; then
    return 0
  fi
  return 1
}

aip_port_owner_name() {
  local port=$1
  local out
  out="$(ss -H -ltnp "sport = :$port" 2>/dev/null)" || return 1
  printf '%s\n' "$out" | sed -n 's/.*users:(("\([^"]*\)".*/\1/p' | head -n 1
}

aip_port_owned_by_install() {
  local port=$1
  local name expected
  name="$(aip_port_owner_name "$port")" || return 1
  [ -n "$name" ] || return 1
  # Before the migration the panel site owned 443; a repair moves that site to
  # AIP_PORT_PANEL, so the old caddy listener is ours rather than foreign.
  if [ "$port" = "$AIP_PORT_REALITY" ] && [ "$name" = caddy ]; then
    return 0
  fi
  if [ -n "${AIP_OWNED_PORT_PROC:-}" ]; then
    [ "$name" = "$AIP_OWNED_PORT_PROC" ]
    return
  fi
  case "$port" in
    "$AIP_PORT_HTTP" | "$AIP_PORT_PANEL" | "$AIP_PORT_OAUTH_PROXY") expected=caddy ;;
    "$AIP_PORT_REALITY") expected=xray ;;
    "$AIP_PORT_X11VNC")
      # A running browser on an older installation still owns this port during preflight.
      [[ $name = Xtigervnc || $name = x11vnc ]]
      return
      ;;
    "$AIP_PORT_CLAUDE_RELAY" | "$AIP_PORT_OPENAI_RELAY") expected=cli-proxy-api ;;
    "$AIP_PORT_WEBSOCKIFY" | "$AIP_PORT_API") expected=python ;;
    *) return 1 ;;
  esac
  if [ "$expected" = python ]; then
    case "$name" in
      python | python3 | websockify) return 0 ;;
    esac
  fi
  [ "$name" = "$expected" ]
}

# 0: may be used, 1: foreign listener, 2: cannot tell.
aip_check_port_available() {
  local port=$1
  local mode=$2
  local rc=0
  if aip_port_listening "$port"; then
    rc=0
  else
    rc=$?
  fi
  if [ "$rc" -eq 1 ]; then
    return 0
  fi
  if [ "$rc" -eq 2 ]; then
    return 2
  fi
  if [ "$mode" = repair ] && aip_port_owned_by_install "$port"; then
    return 0
  fi
  return 1
}

# --- memory and disk ----------------------------------------------------------

aip_ram_mib() {
  local file="${AIP_MEMINFO_FILE:-/proc/meminfo}"
  local kb
  kb="$(awk '/^MemTotal:/ {print $2}' "$file" 2>/dev/null)" || return 1
  if [ -z "$kb" ]; then
    return 1
  fi
  printf '%s\n' "$((kb / 1024))"
}

aip_disk_free_mib() {
  local path=${1:-/}
  df -P -m -- "$path" 2>/dev/null | awk 'NR==2 {print $4}'
}

# --- modes, marker, git -------------------------------------------------------

aip_installed() {
  [ -f "$AIP_INSTALL_JSON" ] || [ -s "$AIP_DB" ]
}

aip_detect_mode() {
  if aip_installed; then
    AIP_MODE=repair
  else
    AIP_MODE=install
  fi
  printf '%s\n' "$AIP_MODE"
}

aip_git() {
  git -C "$AIP_REPO_ROOT" "$@"
}

aip_git_commit() {
  aip_git rev-parse HEAD 2>/dev/null || true
}

aip_git_version() {
  local version=""
  version="$(aip_git describe --tags --always 2>/dev/null || true)"
  if [ -z "$version" ]; then
    version="$(aip_git_commit)"
  fi
  if [ -z "$version" ]; then
    version="unknown"
  fi
  printf '%s\n' "$version"
}

# --- Python API bridge --------------------------------------------------------

# Run the panel API CLI from the installed venv with the documented env.
aip_api_cli() {
  local ip
  ip="$(aip_resolve_ip)"
  AI_PROXY_IP="$ip" \
  AI_PROXY_DB="$AIP_DB" \
  AI_PROXY_ETC="$AIP_ETC" \
  AI_PROXY_DATA="$AIP_DATA" \
  AI_PROXY_OPT="$AIP_OPT" \
  PYTHONPATH="$AIP_API_SRC" \
  "$AIP_API_PYTHON" -m ai_proxy_api "$@"
}

aip_api_cli_available() {
  [ -x "$AIP_API_PYTHON" ] && [ -f "$AIP_API_SRC/ai_proxy_api/__init__.py" ] &&
    PYTHONPATH="$AIP_API_SRC" "$AIP_API_PYTHON" -c 'import ai_proxy_api' >/dev/null 2>&1
}

# --- network / HTTP helpers ---------------------------------------------------

aip_curl() {
  curl --silent --show-error --location --retry 2 --connect-timeout 15 --max-time 900 "$@"
}

aip_http_code() {
  # Usage: aip_http_code <url> [extra curl args...]
  local url=$1
  shift
  curl --silent --show-error --location --max-time 30 \
    --output /dev/null --write-out '%{http_code}' "$@" "$url" 2>/dev/null || printf '000'
}

# --- report formatting --------------------------------------------------------

aip_format_report() {
  local ip=$1
  local password=$2
  local cert_not_after=$3
  local development=${4:-0}
  local oidc=${5:-0}
  printf '\nDone\n\n'
  printf '  Panel:    https://%s:%s\n' "$ip" "$AIP_PORT_PANEL"
  if [ -n "$password" ]; then
    printf '  Password: %s   (shown once)\n' "$password"
  elif [ "$oidc" = 1 ]; then
    printf '  Sign in:  OIDC only, no panel password\n'
  else
    printf '  Password: unchanged\n'
  fi
  printf '\n'
  if [ "$development" = 1 ]; then
    printf '  Certificate: not verified (development mode)\n'
  elif [ -n "$cert_not_after" ]; then
    printf "  Certificate: Let's Encrypt for %s, valid until %s\n" "$ip" "$cert_not_after"
  else
    printf '  Certificate: not checked\n'
  fi
  printf '  Ports: %s ACME, %s Reality, %s panel\n' \
    "$AIP_PORT_HTTP" "$AIP_PORT_REALITY" "$AIP_PORT_PANEL"
  printf '  Update: git pull && ./install.sh\n\n'
}

# --- argument parsing and usage ----------------------------------------------

aip_usage() {
  cat <<'EOF'
Usage: ./install.sh [--development] [command]

Commands:
  install          Install, repair or update the service (default)
  status           Show the address, version, certificate, services and token counters
  doctor           Run diagnostics; exits non-zero when a check fails
  reset-password   Generate a new panel password, print it once and end every session

Options:
  --development    Skip download hash verification, the clean-git check, the
                   firewall and the trusted-certificate checks; deploy
                   app/.output/public instead of the OCI panel image
  -h, --help       Show this help

On the first run the installer prints the panel password once. Later runs repair
and update in place: data, secrets, password and the browser profile are kept.
With oidc.yaml in the repository root the panel signs in through Authentik: the
installer validates that file, installs it as /etc/ai-proxy/oidc.yaml (0600) and
never creates or prints a panel password.

Ports: 80 ACME only, 443 VLESS Reality, 8443 the panel and its API.
EOF
}

aip_parse_args() {
  AIP_COMMAND=install
  AIP_DEVELOPMENT=0
  AIP_COMMAND_SET=0
  local arg
  for arg in "$@"; do
    case "$arg" in
      --development)
        AIP_DEVELOPMENT=1
        ;;
      -h | --help)
        AIP_COMMAND=help
        AIP_COMMAND_SET=1
        ;;
      install | status | doctor | reset-password)
        if [ "$AIP_COMMAND_SET" = 1 ]; then
          printf 'error: more than one command given: %s\n' "$arg" >&2
          return 2
        fi
        AIP_COMMAND="$arg"
        AIP_COMMAND_SET=1
        ;;
      -*)
        printf 'error: unknown option: %s\n' "$arg" >&2
        return 2
        ;;
      *)
        printf 'error: unknown command: %s\n' "$arg" >&2
        return 2
        ;;
    esac
  done
  return 0
}
