# shellcheck shell=bash
# Step: firewall. Build a deterministic ruleset for the dedicated VPS. IPv6 is
# disabled by sysctl, but ufw filters it too so a returning v6 address cannot
# bypass the rules.

AIP_UFW_DEFAULTS_FILE="${AIP_UFW_DEFAULTS_FILE:-/etc/default/ufw}"

aip_ufw_status() {
  ufw status 2>/dev/null || true
}

aip_ufw_enable_ipv6() {
  if [ ! -f "$AIP_UFW_DEFAULTS_FILE" ]; then
    aip_fail "$AIP_UFW_DEFAULTS_FILE is missing" \
      "reinstall ufw (apt-get install -y ufw) and run ./install.sh again"
  fi
  if grep -q '^IPV6=' "$AIP_UFW_DEFAULTS_FILE"; then
    sed -i 's/^IPV6=.*/IPV6=yes/' "$AIP_UFW_DEFAULTS_FILE"
  else
    printf 'IPV6=yes\n' >> "$AIP_UFW_DEFAULTS_FILE"
  fi
}

# ufw 0.36 exits with "Missing policy for 'forward'" for every command when
# /etc/default/ufw has no DEFAULT_FORWARD_POLICY, so the key always has to
# exist. An older installation set ACCEPT for the AmneziaWG NAT; Reality opens
# its own outbound connections, so the value returns to the secure DROP default.
aip_ufw_forward_policy_drop() {
  if [ ! -f "$AIP_UFW_DEFAULTS_FILE" ]; then
    aip_fail "$AIP_UFW_DEFAULTS_FILE is missing" \
      "reinstall ufw (apt-get install -y ufw) and run ./install.sh again"
  fi
  if grep -q '^DEFAULT_FORWARD_POLICY=' "$AIP_UFW_DEFAULTS_FILE"; then
    sed -i 's/^DEFAULT_FORWARD_POLICY=.*/DEFAULT_FORWARD_POLICY="DROP"/' "$AIP_UFW_DEFAULTS_FILE"
  else
    printf 'DEFAULT_FORWARD_POLICY="DROP"\n' >> "$AIP_UFW_DEFAULTS_FILE"
  fi
}

aip_step_firewall() {
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_warn "development mode: not changing the firewall"
    return 0
  fi
  if ! aip_have_cmd ufw; then
    aip_fail "ufw is not installed, the firewall cannot be configured" \
      "install ufw (apt-get install -y ufw) and run ./install.sh again"
  fi

  aip_ufw_enable_ipv6
  # Repair the forward policy before the first ufw call: a missing key makes
  # every ufw command fail.
  aip_ufw_forward_policy_drop
  # This is a dedicated single-service VPS. Reset removes stale allow rules so
  # the resulting input surface is exactly SSH, ACME, Reality and the panel.
  # It resets ufw's own tables only; ai_proxy_filter is a separate inet table
  # owned by ai-proxy-loopback, which starts after this step.
  ufw --force reset >/dev/null
  ufw --force default deny incoming >/dev/null
  ufw --force default allow outgoing >/dev/null
  ufw allow 22/tcp >/dev/null
  ufw allow "$AIP_PORT_HTTP/tcp" >/dev/null
  ufw allow "$AIP_PORT_REALITY/tcp" >/dev/null
  ufw allow "$AIP_PORT_PANEL/tcp" >/dev/null
  ufw --force enable >/dev/null
  if ! aip_ufw_status | grep -q 'Status: active'; then
    aip_fail "ufw is not active after configuration" \
      "check ufw status and enable it (ufw --force enable), then run ./install.sh again"
  fi
  aip_log "ufw: active, IPv4 and IPv6, incoming denied, outgoing allowed, 22/80/443/8443/tcp open"
}
