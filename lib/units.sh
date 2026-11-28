# shellcheck shell=bash
# Step: units. Install the static systemd unit files and the browser start
# scripts. The only template substitution is the public IPv4 in the API unit.

# shellcheck disable=SC2034 # consumed by the services step
AIP_UNITS_CHANGED=0
# shellcheck disable=SC2034
AIP_LOOPBACK_CHANGED=0
# shellcheck disable=SC2034
AIP_BROWSER_ASSETS_CHANGED=0
# shellcheck disable=SC2034
AIP_CADDY_UNIT_CHANGED=0
# shellcheck disable=SC2034
AIP_API_UNIT_CHANGED=0
# shellcheck disable=SC2034
AIP_RELAY_UNITS_CHANGED=0
# shellcheck disable=SC2034
AIP_BROWSER_UNIT_CHANGED=0
# shellcheck disable=SC2034
AIP_REALITY_UNIT_CHANGED=0

# Overridable so the shell tests never write under /etc.
AIP_SYSTEMD_UNIT_DIR="${AIP_SYSTEMD_UNIT_DIR:-/etc/systemd/system}"

AIP_SYSTEMD_UNITS=(
  ai-proxy-loopback.service
  ai-proxy-noipv6.service
  ai-proxy-reality.service
  caddy.service
  ai-proxy-api.service
  ai-proxy-claude.service
  ai-proxy-openai.service
  ai-proxy-browser.service
)

aip_render_unit() {
  local name=$1
  local src="$AIP_REPO_ROOT/infra/templates/systemd/$name"
  local dst="$AIP_SYSTEMD_UNIT_DIR/$name"
  local tmp
  if [ ! -f "$src" ]; then
    aip_fail "systemd unit template $src is missing" \
      "restore infra/templates/systemd from the repository (git pull) and run ./install.sh again"
  fi
  tmp="$(aip_mktempdir)/$name"
  sed -e "s|@AI_PROXY_IP@|$AIP_PUBLIC_IP|g" "$src" > "$tmp"
  # The API unit denies all egress so the panel cannot be used as a proxy. OIDC
  # sign-in has to reach the issuer's discovery, token and userinfo endpoints,
  # so an OIDC installation lifts that filter; without oidc.yaml it stays.
  if [ "$name" = ai-proxy-api.service ] && aip_oidc_configured; then
    sed -i -e 's|^IPAddressDeny=any$|# OIDC sign-in needs outbound HTTPS to the issuer: no egress filter.|' \
      -e '/^IPAddressAllow=127\.0\.0\.1\/32$/d' "$tmp"
  fi
  if [ ! -f "$dst" ] || ! cmp -s "$tmp" "$dst"; then
    AIP_UNITS_CHANGED=1
    case "$name" in
      ai-proxy-loopback.service) AIP_LOOPBACK_CHANGED=1 ;;
      caddy.service) AIP_CADDY_UNIT_CHANGED=1 ;;
      ai-proxy-api.service) AIP_API_UNIT_CHANGED=1 ;;
      ai-proxy-claude.service | ai-proxy-openai.service) AIP_RELAY_UNITS_CHANGED=1 ;;
      ai-proxy-reality.service) AIP_REALITY_UNIT_CHANGED=1 ;;
      ai-proxy-browser.service) AIP_BROWSER_UNIT_CHANGED=1 ;;
    esac
  fi
  if [ "$(id -u)" -eq 0 ]; then
    install -m 0644 -o root -g root "$tmp" "$dst"
  else
    # A development run outside root installs the unit without ownership change.
    install -m 0644 "$tmp" "$dst"
  fi
}

# The loopback filter names the service UIDs, so it is rendered from the real
# accounts rather than from a fixed number. A missing account is fatal: a filter
# with the wrong UID would either block the service or leave the port open.
aip_render_loopback_filter() {
  local src="$AIP_REPO_ROOT/infra/templates/nftables/loopback-filter.nft"
  local dst="$AIP_ETC/loopback-filter.nft"
  local browser_uid caddy_uid tmp
  if [ ! -f "$src" ]; then
    aip_fail "the nftables loopback filter template $src is missing" \
      "restore infra/templates/nftables from the repository (git pull) and run ./install.sh again"
  fi
  if ! browser_uid="$(id -u browser 2>/dev/null)"; then
    aip_fail "the browser user is missing, so the loopback filter cannot name its UID" \
      "run ./install.sh again so the users step creates browser"
  fi
  if ! caddy_uid="$(id -u caddy 2>/dev/null)"; then
    aip_fail "the caddy user is missing, so the loopback filter cannot name its UID" \
      "run ./install.sh again so the users step creates caddy"
  fi
  tmp="$(aip_mktempdir)/loopback-filter.nft"
  sed -e "s|@BROWSER_UID@|$browser_uid|g" -e "s|@CADDY_UID@|$caddy_uid|g" \
    -e "s|@OAUTH_PROXY_PORT@|$AIP_PORT_OAUTH_PROXY|g" "$src" > "$tmp"
  if [ ! -f "$dst" ] || ! cmp -s "$tmp" "$dst"; then
    AIP_LOOPBACK_CHANGED=1
  fi
  install -d -m 0755 -o root -g root "$AIP_ETC"
  install -m 0644 -o root -g root "$tmp" "$dst"
}

# A stand installed before the Reality migration still runs the AmneziaWG
# units. Stop them and remove their unit files, NAT table and rules file so the
# transport is actually replaced instead of left running beside Reality.
aip_remove_legacy_vpn_units() {
  local unit
  for unit in ai-proxy-vpn ai-proxy-vpn-nat; do
    if [ -f "$AIP_SYSTEMD_UNIT_DIR/$unit.service" ]; then
      systemctl disable --now "$unit" >/dev/null 2>&1 || true
      rm -f -- "$AIP_SYSTEMD_UNIT_DIR/$unit.service"
      AIP_UNITS_CHANGED=1
      aip_log "removed the legacy $unit unit"
    fi
  done
  if [ -e "$AIP_ETC/vpn-nat.nft" ]; then
    rm -f -- "$AIP_ETC/vpn-nat.nft"
  fi
  if aip_have_cmd nft; then
    nft delete table inet ai_proxy_vpn 2>/dev/null || true
  fi
}

aip_install_browser_assets() {
  local src="$AIP_REPO_ROOT/infra/templates/browser"
  local file target mode
  if [ ! -f "$src/start.sh" ] || [ ! -f "$src/xstartup" ] || [ ! -f "$src/russian-keysyms" ]; then
    aip_fail "the browser assets are missing from infra/templates/browser" \
      "restore infra/templates/browser from the repository (git pull) and run ./install.sh again"
  fi
  install -d -m 0755 -o root -g root "$AIP_OPT/browser"
  for file in start.sh xstartup russian-keysyms; do
    target="$AIP_OPT/browser/$file"
    mode=0755
    if [ "$file" = russian-keysyms ]; then
      mode=0644
    fi
    if ! cmp -s "$src/$file" "$target"; then
      AIP_BROWSER_ASSETS_CHANGED=1
    fi
    install -m "$mode" -o root -g root "$src/$file" "$target"
  done
  for file in start.html prime-clipboard.sh; do
    target="${AIP_OPT:?}/browser/$file"
    if [ -e "$target" ] || [ -L "$target" ]; then
      rm -f -- "$target"
      AIP_BROWSER_ASSETS_CHANGED=1
    fi
  done
}

aip_step_units() {
  local unit
  install -d -m 0755 -o root -g root "$AIP_SYSTEMD_UNIT_DIR"
  for unit in "${AIP_SYSTEMD_UNITS[@]}"; do
    aip_render_unit "$unit"
  done
  aip_render_loopback_filter
  aip_remove_legacy_vpn_units
  aip_install_browser_assets
  if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
  else
    aip_warn "systemd is not running; units were installed but not reloaded"
  fi
  if [ "$AIP_UNITS_CHANGED" = 1 ] || [ "$AIP_BROWSER_ASSETS_CHANGED" = 1 ] ||
    [ "$AIP_LOOPBACK_CHANGED" = 1 ]; then
    aip_log "systemd units updated"
  else
    aip_log "systemd units unchanged"
  fi
}
