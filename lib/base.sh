# shellcheck shell=bash
# Step: base. Host-wide prerequisites: apt packages, swap, zram, sysctl,
# journald size cap and the en_US.UTF-8 locale.

# shellcheck disable=SC2034 # consumed by aip_step_base
AIP_BASE_PACKAGES=(
  # core tools used by the installer and the service
  ufw openssl ca-certificates python3-venv curl git unzip iproute2
  # network and memory tuning
  systemd-zram-generator
  # loopback access filter for the DevTools, VNC and websockify ports
  nftables
  # browser desktop and standard RFB stream, all loopback-only at runtime
  tigervnc-standalone-server websockify matchbox-window-manager xauth xdotool x11-xserver-utils libgl1-mesa-dri
  fonts-liberation fonts-dejavu-core fonts-noto-core fonts-noto-color-emoji
  # locale
  locales
  # Chrome runtime dependencies (Debian 13 and Ubuntu 26.04 use the t64 names)
  libnss3 libatk-bridge2.0-0t64 libatk1.0-0t64 libcups2t64 libdrm2 libgbm1
  libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 libpango-1.0-0 libcairo2
  libasound2t64 libatspi2.0-0t64 libx11-xcb1 libxcb-dri3-0 libgtk-3-0t64
  libglib2.0-0t64 libnspr4 libvulkan1
  # unpacking and database inspection
  xz-utils sqlite3
)

aip_apt_install() {
  local packages=("$@")
  if [ "${#packages[@]}" -eq 0 ]; then
    return 0
  fi
  aip_log "installing apt packages: ${packages[*]}"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "${packages[@]}"
}

aip_total_swap_mib() {
  awk '/^SwapTotal:/ {print int($2 / 1024)}' /proc/meminfo
}

aip_setup_swap() {
  local total
  total="$(aip_total_swap_mib)"
  if [ -z "$total" ]; then
    aip_warn "cannot read SwapTotal; skipping the swap check"
    return 0
  fi
  if [ "$total" -ge 2048 ]; then
    aip_log "swap: ${total} MiB already available"
    return 0
  fi
  if [ ! -f /swapfile ]; then
    aip_log "creating a 2 GiB swap file at /swapfile"
    if ! fallocate -l 2G /swapfile 2>/dev/null; then
      dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
    fi
    chmod 0600 /swapfile
    mkswap /swapfile >/dev/null
  fi
  if ! swapon --show=NAME --noheadings 2>/dev/null | grep -qx '/swapfile'; then
    swapon /swapfile
  fi
  if ! grep -qE '^/swapfile[[:space:]]' /etc/fstab 2>/dev/null; then
    printf '/swapfile none swap sw 0 0\n' >> /etc/fstab
  fi
  aip_log "swap: /swapfile (2 GiB) enabled"
}

aip_setup_zram() {
  local conf=/etc/systemd/zram-generator.conf
  local desired changed=0
  desired="$(cat <<'EOF'
[zram0]
zram-size = 512
compression-algorithm = zstd
EOF
)"
  if [ ! -f "$conf" ] || [ "$(cat "$conf")" != "$desired" ]; then
    printf '%s\n' "$desired" > "$conf"
    changed=1
    aip_log "zram: wrote $conf (512 MiB)"
  fi
  if [ "$changed" -eq 0 ] && systemctl is-active --quiet systemd-zram-setup@zram0.service; then
    return 0
  fi
  if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
    if ! systemctl restart systemd-zram-setup@zram0.service >/dev/null 2>&1; then
      aip_warn "could not start systemd-zram-setup@zram0.service now; zram starts on the next boot"
    fi
  else
    aip_warn "systemd is not running; zram is configured for the next boot"
  fi
}

aip_setup_sysctl() {
  local conf=/etc/sysctl.d/90-ai-proxy.conf
  local desired
  desired="$(cat <<'EOF'
# ai-proxy: keep swap rarely used, allow large TCP buffers, disable IPv6.
vm.swappiness = 10
net.core.rmem_max = 67108864
net.core.wmem_max = 67108864
net.ipv4.tcp_rmem = 4096 87380 67108864
net.ipv4.tcp_wmem = 4096 65536 67108864
net.ipv6.conf.all.disable_ipv6 = 1
net.ipv6.conf.default.disable_ipv6 = 1
net.ipv6.conf.lo.disable_ipv6 = 1
EOF
)"
  if [ ! -f "$conf" ] || [ "$(cat "$conf")" != "$desired" ]; then
    printf '%s\n' "$desired" > "$conf"
    aip_log "sysctl: wrote $conf"
  fi
  if ! sysctl --load="$conf" >/dev/null 2>&1; then
    aip_warn "some sysctl keys could not be applied now; they apply on the next boot"
  fi
  aip_disable_ipv6_interfaces
}

# The all/default keys do not reach interfaces that already exist, so each
# per-interface knob is set explicitly. A failure is only a warning: the next
# boot applies the sysctl file.
aip_disable_ipv6_interfaces() {
  local directory="${AIP_IPV6_CONF_DIR:-/proc/sys/net/ipv6/conf}"
  local path
  for path in "$directory"/*/disable_ipv6; do
    if [ ! -e "$path" ]; then
      continue
    fi
    if ! printf '1\n' > "$path" 2>/dev/null; then
      aip_warn "could not disable IPv6 for ${path%/*} now"
    fi
  done
}

aip_setup_journald() {
  local conf=/etc/systemd/journald.conf.d/90-ai-proxy.conf
  local desired
  desired="$(cat <<'EOF'
[Journal]
SystemMaxUse=32M
RuntimeMaxUse=32M
EOF
)"
  if [ ! -f "$conf" ] || [ "$(cat "$conf")" != "$desired" ]; then
    install -d -m 0755 /etc/systemd/journald.conf.d
    printf '%s\n' "$desired" > "$conf"
    aip_log "journald: capped at 32 MiB in $conf"
    if [ -d /run/systemd/system ]; then
      systemctl restart systemd-journald >/dev/null 2>&1 || aip_warn "could not restart systemd-journald"
    fi
  fi
}

aip_setup_locale() {
  if [ ! -f /etc/locale.gen ]; then
    aip_warn "/etc/locale.gen is missing; skipping en_US.UTF-8 setup"
    return 0
  fi
  if ! grep -qE '^en_US\.UTF-8[[:space:]]+UTF-8' /etc/locale.gen; then
    sed -i 's/^#[[:space:]]*en_US\.UTF-8[[:space:]]\+UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen
    if ! grep -qE '^en_US\.UTF-8[[:space:]]+UTF-8' /etc/locale.gen; then
      printf 'en_US.UTF-8 UTF-8\n' >> /etc/locale.gen
    fi
    aip_log "locale: enabled en_US.UTF-8"
  fi
  locale-gen >/dev/null 2>&1 || aip_warn "locale-gen reported a problem"
  if aip_have_cmd update-locale; then
    update-locale LANG=en_US.UTF-8 >/dev/null 2>&1 || true
  fi
}

aip_step_base() {
  if ! aip_have_cmd apt-get; then
    aip_fail "apt-get is missing; this is not a supported system" \
      "use Debian 13 amd64 or Ubuntu 26.04 amd64 and run ./install.sh again"
  fi
  aip_log "updating apt package lists"
  DEBIAN_FRONTEND=noninteractive apt-get update -q
  aip_apt_install "${AIP_BASE_PACKAGES[@]}"
  aip_setup_swap
  aip_setup_zram
  aip_setup_sysctl
  aip_setup_journald
  aip_setup_locale
}
