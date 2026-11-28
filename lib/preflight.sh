# shellcheck shell=bash
# Step: preflight. Every check runs before the first change to the machine, and
# a failure uses the installation contract's refusal format: reason, one action,
# the line "nothing changed", exit code 1.

aip_preflight_root() {
  if [ "$(id -u)" -ne 0 ]; then
    aip_refuse "the installer must run as root" \
      "run it with sudo: sudo ./install.sh"
  fi
}

# shellcheck disable=SC1090 # the test override is sourced only as os-release data
aip_preflight_os() {
  local os_id="" version_id="" arch=""
  local release_file="${AIP_OS_RELEASE_FILE:-/etc/os-release}"
  if [ -r "$release_file" ]; then
    os_id="$(. "$release_file" && printf '%s' "${ID:-}")"
    version_id="$(. "$release_file" && printf '%s' "${VERSION_ID:-}")"
  fi
  if aip_have_cmd dpkg; then
    arch="$(dpkg --print-architecture 2>/dev/null || true)"
  fi
  if [ -z "$arch" ]; then
    arch="$(uname -m)"
    if [ "$arch" = "x86_64" ]; then
      arch=amd64
    fi
  fi
  if [ "$arch" = "amd64" ]; then
    case "$os_id:$version_id" in
      debian:13 | ubuntu:26.04) return 0 ;;
    esac
  fi
  aip_refuse "unsupported system: Debian 13 amd64 or Ubuntu 26.04 amd64 is required (found ${os_id:-unknown} ${version_id:-unknown} ${arch:-unknown})" \
    "use a server running Debian 13 amd64 or Ubuntu 26.04 amd64"
}

aip_preflight_ram() {
  local ram
  if ! ram="$(aip_ram_mib)"; then
    aip_refuse "cannot read the installed memory from /proc/meminfo" \
      "run the installer on a supported server"
  fi
  if [ "$ram" -lt 1800 ]; then
    aip_refuse "not enough memory: ${ram} MiB detected, at least 1800 MiB is required" \
      "move the service to the supported server size with 2 GiB of RAM"
  fi
  aip_log "memory: ${ram} MiB"
}

aip_preflight_disk() {
  local free
  free="$(aip_disk_free_mib /)"
  if [ -z "$free" ]; then
    aip_refuse "cannot read free disk space for /" \
      "check the root filesystem with df -h"
  fi
  if [ "$free" -lt 8192 ]; then
    aip_refuse "not enough free disk space: ${free} MiB free on /, at least 8192 MiB is required" \
      "free at least 8 GiB on the root filesystem and run the installer again"
  fi
  aip_log "free disk on /: ${free} MiB"
}

aip_preflight_ip() {
  local ip=""
  if [ -n "${AI_PROXY_IP:-}" ]; then
    if ! aip_is_public_ipv4 "$AI_PROXY_IP"; then
      aip_refuse "AI_PROXY_IP=${AI_PROXY_IP} is not a public IPv4 address" \
        "unset AI_PROXY_IP and let the installer detect the server address, or set it to the public address"
    fi
    ip="$AI_PROXY_IP"
  else
    ip="$(aip_detect_public_ipv4 2>/dev/null || true)"
    if [ -z "$ip" ]; then
      aip_refuse "could not detect a public IPv4 address for this server" \
        "confirm the server has a public IPv4 address (curl -4 https://api.ipify.org) and run the installer again"
    fi
  fi
  AIP_PUBLIC_IP="$ip"
  aip_log "public IPv4: $AIP_PUBLIC_IP"
}

aip_preflight_ports() {
  local port rc
  local -a ports=(
    "$AIP_PORT_HTTP" "$AIP_PORT_REALITY" "$AIP_PORT_PANEL"
    "$AIP_PORT_API" "$AIP_PORT_CLAUDE_RELAY" "$AIP_PORT_OPENAI_RELAY"
    "$AIP_PORT_X11VNC" "$AIP_PORT_WEBSOCKIFY" "$AIP_PORT_OAUTH_PROXY"
  )
  for port in "${ports[@]}"; do
    rc=0
    aip_check_port_available "$port" "$AIP_MODE" || rc=$?
    case "$rc" in
      0)
        ;;
      1)
        aip_refuse "TCP port ${port} is already in use by another service" \
          "stop the service using port ${port} and run the installer again"
        ;;
      2)
        if [ "$AIP_MODE" = repair ]; then
          aip_warn "cannot inspect port ${port}; continuing because an existing installation was found"
        else
          aip_refuse "cannot determine whether TCP port ${port} is free (iproute2 ss is missing or failed)" \
            "install iproute2 (apt-get install -y iproute2) and run the installer again"
        fi
        ;;
    esac
  done
  aip_log "public and loopback ports are free or held by the existing installation"
}

aip_preflight_connectivity() {
  local url failed=()
  for url in "${AIP_CONNECTIVITY_HOSTS[@]}"; do
    if ! curl --silent --show-error --location --max-time 15 --output /dev/null "$url" 2>/dev/null; then
      failed+=("$url")
    fi
  done
  if [ "${#failed[@]}" -gt 0 ]; then
    aip_refuse "no connectivity to ${failed[*]}" \
      "check DNS and outbound HTTPS connectivity of the server, then run the installer again"
  fi
  aip_log "connectivity: github.com, pypi.org, deb.debian.org, objects.githubusercontent.com"
}

aip_step_preflight() {
  aip_preflight_root
  aip_preflight_os
  aip_preflight_ram
  aip_preflight_disk
  aip_preflight_ip
  aip_preflight_ports
  aip_preflight_connectivity
  aip_preflight_oidc
  aip_preflight_browser_idle
}

aip_preflight_browser_idle() {
  if [ "$AIP_MODE" = repair ] && systemctl is-active --quiet "$AIP_BROWSER_UNIT"; then
    aip_refuse "the remote browser is in use; verification would interrupt it" \
      "close the panel browser or sign-in window, wait for idle shutdown and run ./install.sh again"
  fi
}

# Git is a documented host prerequisite. Check the checkout before apt or any
# other machine change; development runs are allowed to be dirty.
aip_preflight_repo_clean() {
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_log "development mode: skipping the clean-git-checkout check"
    return 0
  fi
  if ! aip_have_cmd git; then
    aip_refuse "git is not available; it is required before running the installer" \
      "install git (apt-get install -y git) and run the installer again"
  fi
  if ! aip_git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    aip_refuse "$AIP_REPO_ROOT is not a git clone of the ai-proxy repository" \
      "clone it with git clone https://github.com/anysda/ai-proxy and run ./install.sh from the clone"
  fi
  local dirty
  dirty="$(aip_git status --porcelain 2>/dev/null || true)"
  if [ -n "$dirty" ]; then
    aip_refuse "the repository has local changes, an update would be ambiguous" \
      "commit or discard the local changes (git status), then run the installer again"
  fi
  aip_log "repository is a clean git checkout at $(aip_git_commit)"
}
