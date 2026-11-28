# shellcheck shell=bash
# Step: services. Enable the units, start the always-on ones, restart only the
# services whose unit or config changed on a repair run, and never start the
# on-demand browser.

aip_systemd_available() {
  [ -d /run/systemd/system ]
}

aip_service_active() {
  systemctl is-active --quiet "$1" 2>/dev/null
}

aip_enable_units() {
  local unit
  for unit in "$AIP_LOOPBACK_UNIT" "$AIP_NOIPV6_UNIT" "$AIP_REALITY_UNIT" \
    "$AIP_API_UNIT" "$AIP_CLAUDE_UNIT" "$AIP_OPENAI_UNIT" caddy; do
    systemctl enable "$unit" >/dev/null 2>&1
  done
  # The browser is strictly on demand and must not return after a reboot.
  systemctl disable "$AIP_BROWSER_UNIT" >/dev/null 2>&1 || true
}

aip_start_unit() {
  local unit=$1
  systemctl reset-failed "$unit" >/dev/null 2>&1 || true
  systemctl start "$unit"
}

aip_ensure_unit_active() {
  local unit=$1
  if aip_service_active "$unit"; then
    return 0
  fi
  aip_log "starting $unit"
  aip_start_unit "$unit"
}

aip_step_services() {
  if ! aip_systemd_available; then
    if [ "$AIP_DEVELOPMENT" = 1 ]; then
      aip_warn "development mode: systemd is not running, skipping service management"
      return 0
    fi
    aip_fail "systemd is not running, the services cannot be managed" \
      "run the installer on a supported server with systemd as PID 1"
  fi

  aip_enable_units
  aip_log "units enabled (browser stays stopped and starts on demand)"

  # The filter must be in place before anything it protects starts.
  if [ "$AIP_MODE" = repair ] && [ "$AIP_LOOPBACK_CHANGED" = 1 ]; then
    aip_log "restarting the loopback filter (unit or rules changed)"
    systemctl restart "$AIP_LOOPBACK_UNIT"
  else
    aip_ensure_unit_active "$AIP_LOOPBACK_UNIT"
  fi

  # The provider netplan may hand IPv6 back on boot; strip it before services.
  aip_ensure_unit_active "$AIP_NOIPV6_UNIT"

  if [ "$AIP_MODE" = install ]; then
    aip_start_unit "$AIP_CLAUDE_UNIT"
    aip_start_unit "$AIP_OPENAI_UNIT"
    aip_start_unit "$AIP_API_UNIT"
    aip_start_unit caddy
  else
    # Repair/update: restart what changed, otherwise only make sure it runs.
    if [ "$AIP_RELAY_UNITS_CHANGED" = 1 ] || [ "$AIP_RELAY_BINARY_CHANGED" = 1 ] ||
      [ "$AIP_RELAY_CONFIG_CHANGED" = 1 ]; then
      aip_log "restarting the relays (unit, binary or config changed)"
      systemctl restart "$AIP_CLAUDE_UNIT" "$AIP_OPENAI_UNIT"
    else
      aip_ensure_unit_active "$AIP_CLAUDE_UNIT"
      aip_ensure_unit_active "$AIP_OPENAI_UNIT"
    fi

    if [ "$AIP_API_UNIT_CHANGED" = 1 ] || [ "$AIP_API_ENV_CHANGED" = 1 ] ||
      [ "$AIP_API_SOURCE_CHANGED" = 1 ] || [ "$AIP_DB_CHANGED" = 1 ] ||
      [ "${AIP_OIDC_CONFIG_CHANGED:-0}" = 1 ]; then
      aip_log "restarting the panel API (unit, env, sources, database or OIDC config changed)"
      systemctl restart "$AIP_API_UNIT"
    else
      aip_ensure_unit_active "$AIP_API_UNIT"
    fi

    if [ "$AIP_CADDY_UNIT_CHANGED" = 1 ] || [ "$AIP_CADDY_BINARY_CHANGED" = 1 ]; then
      aip_log "restarting caddy (unit or binary changed)"
      systemctl restart caddy
    elif [ "$AIP_CADDYFILE_CHANGED" = 1 ]; then
      aip_log "reloading caddy (Caddyfile changed)"
      systemctl reload caddy || systemctl restart caddy
    else
      aip_ensure_unit_active caddy
    fi
  fi

  # Caddy must give up TCP 443 before xray can bind it: on a repair the old
  # panel site still owns that port until the Caddyfile reload above.
  if [ "$AIP_MODE" = repair ] &&
    { [ "${AIP_REALITY_UNIT_CHANGED:-0}" = 1 ] || [ "${AIP_REALITY_SERVER_CHANGED:-0}" = 1 ] ||
      [ "${AIP_REALITY_CONFIG_CHANGED:-0}" = 1 ] || [ "${AIP_XRAY_BINARY_CHANGED:-0}" = 1 ]; }; then
    aip_log "restarting Reality (unit, binary, server key or config changed)"
    systemctl restart "$AIP_REALITY_UNIT"
  else
    aip_ensure_unit_active "$AIP_REALITY_UNIT"
  fi

  if [ "$AIP_MODE" = install ]; then
    aip_log "services started"
    return 0
  fi

  # A running on-demand browser must be stopped when its stack changed; the API
  # starts it again with the new config when needed.
  if aip_service_active "$AIP_BROWSER_UNIT"; then
    if [ "$AIP_BROWSER_UNIT_CHANGED" = 1 ] || [ "$AIP_BROWSER_ASSETS_CHANGED" = 1 ] ||
      [ "$AIP_BROWSER_ENV_CHANGED" = 1 ] || [ "$AIP_BROWSER_TIMEZONE_CHANGED" = 1 ] ||
      [ "$AIP_CHROME_CHANGED" = 1 ]; then
      aip_log "stopping the browser (its stack changed)"
      systemctl stop "$AIP_BROWSER_UNIT"
    fi
  fi
  aip_log "services updated"
}
