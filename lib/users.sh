# shellcheck shell=bash
# Step: users. Service accounts without login shells and the installation
# directory tree, with exact ownership.

aip_nologin_shell() {
  if [ -x /usr/sbin/nologin ]; then
    printf '/usr/sbin/nologin\n'
  else
    printf '/bin/false\n'
  fi
}

aip_ensure_user() {
  local name=$1
  local home=$2
  local shell
  shell="$(aip_nologin_shell)"
  if id -u "$name" >/dev/null 2>&1; then
    aip_log "user: $name already exists"
    return 0
  fi
  aip_log "user: creating $name (home $home, shell $shell)"
  useradd --system --no-create-home --home-dir "$home" --shell "$shell" --user-group "$name"
}

aip_ensure_dir() {
  local path=$1
  local owner=$2
  local group=$3
  local mode=$4
  install -d -o "$owner" -g "$group" -m "$mode" "$path"
}

# The API runs as root with an empty CapabilityBoundingSet, so it cannot write
# inside the browser-owned home (0700 browser). The browser start URL therefore
# lives in the root-owned data directory: root writes it, the browser user only
# reads it. Never create or chown it inside the browser home.
aip_ensure_browser_url_file() {
  local url_file="$AIP_DATA/browser-url"
  if [ ! -f "$url_file" ]; then
    if [ "$(id -u)" -eq 0 ]; then
      install -m 0640 -o root -g browser /dev/null "$url_file"
    else
      install -m 0640 /dev/null "$url_file"
    fi
  fi
  # The file carries the provider OAuth URL and the owner's last page. Root
  # writes it; only the browser group may read it.
  if [ "$(id -u)" -eq 0 ]; then
    chown root:browser "$url_file" 2>/dev/null || true
  fi
  chmod 0640 "$url_file"
}

aip_ensure_browser_action_fifo() {
  local path="$AIP_DATA/browser-action"
  if [ -L "$path" ] || { [ -e "$path" ] && [ ! -p "$path" ]; }; then
    aip_fail "$path must be a real FIFO, not a symlink or regular file" \
      "remove the invalid path and run ./install.sh again"
  fi
  if [ ! -p "$path" ]; then
    mkfifo -m 0660 "$path"
  fi
  if [ "$(id -u)" -eq 0 ]; then
    if id -g browser >/dev/null 2>&1; then
      chown root:browser "$path"
    else
      chown root:root "$path"
    fi
  fi
  chmod 0660 "$path"
}

aip_step_users() {
  local browser_home="$AIP_DATA/browser"
  local relay_home="$AIP_DATA/relay"
  local caddy_home="$AIP_DATA/caddy"
  local reality_home="$AIP_DATA/reality"

  aip_ensure_user caddy "$caddy_home"
  aip_ensure_user relay "$relay_home"
  aip_ensure_user browser "$browser_home"
  aip_ensure_user aip-reality "$reality_home"

  # Install root and the tree the API, Caddy and the browser need.
  aip_ensure_dir "$AIP_OPT" root root 0755
  aip_ensure_dir "$AIP_OPT/bin" root root 0755
  aip_ensure_dir "$AIP_OPT/browser" root root 0755
  aip_ensure_dir "$AIP_OPT/api" root root 0755
  aip_ensure_dir "$AIP_ETC" root root 0755
  aip_ensure_dir "$AIP_REALITY_DIR" root "$AIP_REALITY_USER" 0750
  aip_ensure_dir "$AIP_ETC/relay" root relay 0750
  aip_ensure_dir "$AIP_DATA" root root 0755
  aip_ensure_dir "$AIP_DATA/caddy" caddy caddy 0750
  aip_ensure_dir "$AIP_DATA/relay" root relay 0750
  aip_ensure_dir "$AIP_DATA/relay/claude" relay relay 0700
  aip_ensure_dir "$AIP_DATA/relay/claude/auths" relay relay 0700
  aip_ensure_dir "$AIP_DATA/relay/openai" relay relay 0700
  aip_ensure_dir "$AIP_DATA/relay/openai/auths" relay relay 0700
  aip_ensure_dir "$AIP_SECRETS" root root 0700
  aip_ensure_dir "$AIP_DATA/browser" browser browser 0700
  aip_ensure_dir "$AIP_DATA/browser/profile" browser browser 0700
  aip_ensure_dir "$AIP_SNAPSHOTS" root root 0700
  aip_ensure_dir "$AIP_STATE_DIR" root root 0755

  aip_ensure_browser_url_file
  aip_ensure_browser_action_fifo
}
