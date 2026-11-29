#!/usr/bin/env bash
# Tests: the pinned Xray release, the Reality server key and short id, config
# validation, the firewall, port preflight, the unit and the service wiring.
# shellcheck disable=SC1091,SC2016,SC2034,SC2317 # sourced functions; literal assertions
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup
# shellcheck source=../../lib/units.sh
source "$AIP_TEST_ROOT/lib/units.sh"
# shellcheck source=../../lib/services.sh
source "$AIP_TEST_ROOT/lib/services.sh"
# shellcheck source=../../lib/reality.sh
source "$AIP_TEST_ROOT/lib/reality.sh"

printf 'test_reality: pinned xray, server.json, the unit and the port layout\n'

# --- pins -------------------------------------------------------------------
AIP_VERSIONS_FILE="$AIP_TEST_ROOT/infra/versions.yml"
assert_eq "v26.11.9" "$(aip_component_pin xray version)" "xray is pinned to v26.11.9"
assert_eq "xray" "$(aip_component_pin xray binary)" "only the xray binary is taken from the archive"
assert_eq \
  "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-64.zip" \
  "$(aip_component_pin xray url)" "the Xray archive is the pinned release asset"
assert_eq \
  "b651f7e1d9966ee2c1b1ee1bf8b52c72771824d3065dce96bbc8bcc19ed95f82" \
  "$(aip_component_pin xray sha256)" "the Xray archive hash matches the contract"
assert_fails "the Go toolchain pin is gone" aip_component_pin go version
assert_fails "the amneziawg-go pin is gone" aip_component_pin amneziawg-go version
assert_fails "the amneziawg-tools pin is gone" aip_component_pin amneziawg-tools version
assert_not_contains "$(cat "$AIP_REPO_ROOT/lib/common.sh")" "proxy.golang.org" \
  "the Go module proxy is no longer a connectivity requirement"

# --- installed binary detection --------------------------------------------
AIP_OPT="$AIP_TEST_TMP/opt"
mkdir -p "$AIP_OPT/bin"
cat > "$AIP_OPT/bin/xray" <<'STUB'
#!/usr/bin/env bash
case "${1:-}" in
  version)
    printf 'Xray 26.11.9 (Xray, Penetrates Everything.) 676eaf6\n'
    if [ "${AIP_XRAY_TEST_LONG_VERSION:-0}" = 1 ]; then
      dd if=/dev/zero bs=65536 count=4 status=none | tr '\000' x
    fi
    ;;
  x25519)
    printf 'PrivateKey: iHKCbyFASeR4_O0MptGelIlqB2KGZE6OWG5ksuNHeHg\n'
    printf 'Password (PublicKey): W4nbtEyCh707YK7lVHrbJQn3S_gP2xN2BZtENi_aqEY\n'
    printf 'Hash32: 5MQCiwcnfK7OoMsr-Kpc744CvbgIPulbTedvRa-0O6k\n'
    ;;
  run)
    if [ "${AIP_XRAY_TEST_REJECT_CONFIG:-0}" = 1 ]; then
      printf 'Failed to start: invalid config\n' >&2
      exit 1
    fi
    printf 'Configuration OK.\n'
    ;;
  *)
    exit 1
    ;;
esac
STUB
chmod 0755 "$AIP_OPT/bin/xray"
AIP_XRAY_BIN="$AIP_OPT/bin/xray"
export AIP_XRAY_BIN

assert_ok "the pinned xray release is detected" aip_xray_current v26.11.9
assert_fails "another xray release is not accepted" aip_xray_current v26.11.8
AIP_XRAY_BIN="$AIP_OPT/bin/absent"
assert_fails "a missing xray binary is not accepted" aip_xray_current v26.11.9
AIP_XRAY_BIN="$AIP_OPT/bin/xray"

# --- server.json ------------------------------------------------------------
AIP_REALITY_DIR="$AIP_TEST_TMP/reality"
AIP_REALITY_SERVER_JSON="$AIP_REALITY_DIR/server.json"
AIP_REALITY_CONFIG="$AIP_REALITY_DIR/config.json"
mkdir -p "$AIP_REALITY_DIR"
AIP_REALITY_SERVER_CHANGED=0
assert_rc 0 "the server key, public key and short id are generated" aip_reality_ensure_server_json
assert_eq "1" "$AIP_REALITY_SERVER_CHANGED" "generating server.json is reported as a change"
assert_eq "600" "$(stat -c '%a' "$AIP_REALITY_SERVER_JSON")" "server.json is 0600"
python3 - "$AIP_REALITY_SERVER_JSON" <<'PY'
import json
import re
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
assert set(data) == {"private_key", "public_key", "short_id", "server_name", "dest", "port"}, data
assert data["private_key"] == "iHKCbyFASeR4_O0MptGelIlqB2KGZE6OWG5ksuNHeHg", data
assert data["public_key"] == "W4nbtEyCh707YK7lVHrbJQn3S_gP2xN2BZtENi_aqEY", data
assert re.fullmatch(r"[0-9a-f]{16}", data["short_id"]), data
assert data["server_name"] == "www.nvidia.com", data
assert data["dest"] == "www.nvidia.com:443", data
assert data["port"] == 443, data
PY
assert_ok "the generated server.json passes the installer validation" \
  aip_reality_validate_server_json "$AIP_REALITY_SERVER_JSON"

AIP_REALITY_SERVER_CHANGED=0
before="$(aip_sha256_file "$AIP_REALITY_SERVER_JSON")"
assert_rc 0 "a repair run keeps the existing server.json" aip_reality_ensure_server_json
assert_eq "$before" "$(aip_sha256_file "$AIP_REALITY_SERVER_JSON")" "a repair run does not regenerate the keys"
assert_eq "0" "$AIP_REALITY_SERVER_CHANGED" "a repair run without changes reports no change"

printf '{"private_key": "", "public_key": "x", "short_id": "0123456789abcdef", "server_name": "www.nvidia.com", "dest": "www.nvidia.com:443", "port": 443}\n' \
  > "$AIP_REALITY_SERVER_JSON"
invalid_rc=0
invalid_output="$( ( aip_reality_ensure_server_json ) 2>&1 )" || invalid_rc=$?
assert_eq "1" "$invalid_rc" "a malformed server.json stops the installer"
assert_contains "$invalid_output" "malformed" "the refusal names the malformed file"
assert_contains "$invalid_output" "did not complete" "the malformed-file failure reports the incomplete install"

printf '{"port": 443}\n' > "$AIP_REALITY_SERVER_JSON"
assert_fails "server.json without the keys is invalid" \
  aip_reality_validate_server_json "$AIP_REALITY_SERVER_JSON"
rm -f "$AIP_REALITY_SERVER_JSON"
AIP_REALITY_SERVER_CHANGED=0
assert_rc 0 "a missing server.json is generated again" aip_reality_ensure_server_json

AIP_XRAY_BIN="$AIP_TEST_TMP/absent-xray"
step_rc=0
step_output="$( ( aip_step_reality ) 2>&1 )" || step_rc=$?
assert_eq "1" "$step_rc" "the reality step refuses without xray"
assert_contains "$step_output" "xray binary" "the refusal names the missing binary"
AIP_XRAY_BIN="$AIP_OPT/bin/xray"

# --- rendered config --------------------------------------------------------
printf '{"log": {"loglevel": "warning"}}\n' > "$AIP_REALITY_CONFIG"
assert_rc 0 "xray accepts the rendered config" aip_reality_validate_config
version_log="$(
  trap 'printf "unexpected ERR trap\n" >&2' ERR
  AIP_XRAY_TEST_LONG_VERSION=1 aip_reality_validate_config 2>&1
)"
assert_contains "$version_log" "validated with Xray 26.11.9" "validation reports the first version line"
assert_not_contains "$version_log" "unexpected ERR trap" "a large version output cannot trigger the ERR trap"
AIP_XRAY_TEST_REJECT_CONFIG=1
export AIP_XRAY_TEST_REJECT_CONFIG
config_rc=0
config_output="$( ( aip_reality_validate_config ) 2>&1 )" || config_rc=$?
assert_eq "1" "$config_rc" "an invalid config stops the installer"
assert_contains "$config_output" "xray rejected" "the refusal names the xray test"
AIP_XRAY_TEST_REJECT_CONFIG=1
export AIP_XRAY_TEST_REJECT_CONFIG
step_rc=0
step_output="$( ( aip_step_reality ) 2>&1 )" || step_rc=$?
assert_eq "1" "$step_rc" "the reality step validates an existing config.json"
assert_contains "$step_output" "xray rejected" "the step reports the xray verdict"
AIP_XRAY_TEST_REJECT_CONFIG=0
export AIP_XRAY_TEST_REJECT_CONFIG
assert_rc 0 "the reality step accepts a valid config" aip_step_reality
rm -f "$AIP_REALITY_CONFIG"
assert_rc 0 "the reality step skips config validation on a first install" aip_step_reality

# --- unit template ----------------------------------------------------------
systemd_dir="$AIP_TEST_ROOT/infra/templates/systemd"
assert_fails "the AmneziaWG unit is removed" test -e "$systemd_dir/ai-proxy-vpn.service"
assert_fails "the AmneziaWG NAT unit is removed" test -e "$systemd_dir/ai-proxy-vpn-nat.service"
assert_fails "the AmneziaWG NAT table is removed" test -e "$AIP_TEST_ROOT/infra/templates/nftables/vpn-nat.nft"
reality_unit="$(cat "$systemd_dir/ai-proxy-reality.service")"
assert_contains "$reality_unit" "User=aip-reality" "the unit runs as the dedicated user"
assert_contains "$reality_unit" "Group=aip-reality" "the unit runs in the dedicated group"
assert_contains "$reality_unit" "ExecStart=/opt/ai-proxy/bin/xray run -config /etc/ai-proxy/reality/config.json" \
  "the unit starts the pinned binary with the rendered config"
assert_contains "$reality_unit" "AmbientCapabilities=CAP_NET_BIND_SERVICE" "Reality may bind TCP 443"
assert_contains "$reality_unit" "CapabilityBoundingSet=CAP_NET_BIND_SERVICE" "Reality has no other capabilities"
assert_contains "$reality_unit" "NoNewPrivileges=yes" "Reality cannot gain privileges"
assert_contains "$reality_unit" "ProtectSystem=strict" "Reality protects the system tree"
assert_contains "$reality_unit" "ProtectHome=yes" "Reality cannot read home directories"
assert_contains "$reality_unit" "PrivateTmp=yes" "Reality gets a private /tmp"
assert_contains "$reality_unit" "PrivateDevices=yes" "Reality receives a minimal device set"
assert_contains "$reality_unit" "ProtectKernelTunables=yes" "Reality cannot change kernel knobs"
assert_contains "$reality_unit" "ProtectControlGroups=yes" "Reality cannot change cgroups"
assert_contains "$reality_unit" "RestrictAddressFamilies=AF_INET AF_INET6" "Reality keeps both address families"
assert_contains "$reality_unit" "Restart=on-failure" "a crashed Reality comes back"
assert_contains "$reality_unit" "RestartSec=2" "the restart delay is two seconds"
assert_contains "$reality_unit" "WantedBy=multi-user.target" "Reality returns after a reboot"
assert_contains "${AIP_SYSTEMD_UNITS[*]}" "ai-proxy-reality.service" "the Reality unit is installed with the others"
assert_not_contains "${AIP_SYSTEMD_UNITS[*]}" "ai-proxy-vpn" "no AmneziaWG unit remains in the installed list"

# --- legacy units and NAT ---------------------------------------------------
stub_dir="$AIP_TEST_TMP/bin"
mkdir -p "$stub_dir"
cat > "$stub_dir/systemctl" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$AIP_TEST_SYSTEMCTL_LOG"
STUB
chmod 0755 "$stub_dir/systemctl"
PATH="$stub_dir:$PATH"
export PATH
AIP_TEST_SYSTEMCTL_LOG="$AIP_TEST_TMP/systemctl.log"
export AIP_TEST_SYSTEMCTL_LOG
: > "$AIP_TEST_SYSTEMCTL_LOG"
AIP_SYSTEMD_UNIT_DIR="$AIP_TEST_TMP/systemd"
AIP_ETC="$AIP_TEST_TMP/etc"
mkdir -p "$AIP_SYSTEMD_UNIT_DIR" "$AIP_ETC"
printf '[Unit]\n' > "$AIP_SYSTEMD_UNIT_DIR/ai-proxy-vpn.service"
printf '[Unit]\n' > "$AIP_SYSTEMD_UNIT_DIR/ai-proxy-vpn-nat.service"
printf 'table inet ai_proxy_vpn {}\n' > "$AIP_ETC/vpn-nat.nft"
AIP_UNITS_CHANGED=0
aip_remove_legacy_vpn_units
assert_fails "the legacy VPN unit file is removed" test -e "$AIP_SYSTEMD_UNIT_DIR/ai-proxy-vpn.service"
assert_fails "the legacy NAT unit file is removed" test -e "$AIP_SYSTEMD_UNIT_DIR/ai-proxy-vpn-nat.service"
assert_fails "the legacy NAT rules file is removed" test -e "$AIP_ETC/vpn-nat.nft"
assert_contains "$(cat "$AIP_TEST_SYSTEMCTL_LOG")" "disable --now ai-proxy-vpn" "the legacy VPN is stopped before removal"
assert_eq "1" "$AIP_UNITS_CHANGED" "removing legacy units counts as a unit change"

# --- firewall ---------------------------------------------------------------
log="$AIP_TEST_TMP/ufw.log"
cat > "$stub_dir/ufw" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$AIP_TEST_UFW_LOG"
if [ "${1:-}" = status ]; then
  printf 'Status: active\n'
fi
STUB
chmod 0755 "$stub_dir/ufw"
AIP_TEST_UFW_LOG="$log"
export AIP_TEST_UFW_LOG
AIP_UFW_DEFAULTS_FILE="$AIP_TEST_TMP/ufw-defaults"
printf 'IPV6=no\n' > "$AIP_UFW_DEFAULTS_FILE"
AIP_DEVELOPMENT=0
assert_rc 0 "the firewall step succeeds without NAT or UDP" aip_step_firewall
rules="$(cat "$log")"
for port in 22 80 443 8443; do
  assert_contains "$rules" "allow $port/tcp" "TCP port $port is allowed"
done
assert_not_contains "$rules" "51820" "the AmneziaWG UDP port is gone"
assert_not_contains "$rules" "allow 8444" "the loopback websocket is not exposed"
assert_not_contains "$rules" "allow 5901" "the loopback VNC port is not exposed"
assert_contains "$(cat "$AIP_UFW_DEFAULTS_FILE")" 'DEFAULT_FORWARD_POLICY="DROP"' \
  "the old VPN forward policy is a secure DROP"
assert_contains "$(cat "$AIP_UFW_DEFAULTS_FILE")" "IPV6=yes" "UFW still filters IPv6"
assert_not_contains "$(cat "$AIP_REPO_ROOT/lib/base.sh")" "net.ipv4.ip_forward" \
  "the base step no longer enables IP forwarding"

# --- preflight ports --------------------------------------------------------
install_ss_stub
listeners="$AIP_TEST_TMP/listeners.txt"
: > "$listeners"
AIP_TEST_SS_FILE="$listeners"
export AIP_TEST_SS_FILE
AIP_MODE=install
assert_rc 0 "free TCP 443 and 8443 pass preflight" aip_preflight_ports
printf 'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("xray",pid=7,fd=3))\n' > "$listeners"
AIP_MODE=repair
assert_rc 0 "a repair may reuse the xray listener on 443" aip_preflight_ports
AIP_MODE=install
occupied_rc=0
occupied_output="$( ( aip_preflight_ports ) 2>&1 )" || occupied_rc=$?
assert_eq "1" "$occupied_rc" "a foreign listener on TCP 443 is refused before installation"
assert_contains "$occupied_output" "already in use" "the port refusal states the reason"
assert_contains "$occupied_output" "nothing changed" "the port refusal says nothing changed"
printf 'LISTEN 0 4096 0.0.0.0:8443 0.0.0.0:* users:(("nginx",pid=8,fd=3))\n' > "$listeners"
AIP_MODE=install
occupied_rc=0
( aip_preflight_ports ) >/dev/null 2>&1 || occupied_rc=$?
assert_eq "1" "$occupied_rc" "a foreign listener on TCP 8443 is refused before installation"
: > "$listeners"

# --- services ---------------------------------------------------------------
: > "$AIP_TEST_SYSTEMCTL_LOG"
aip_enable_units
enable_output="$(cat "$AIP_TEST_SYSTEMCTL_LOG")"
assert_contains "$enable_output" "enable ai-proxy-reality" "the Reality unit returns after a reboot"
assert_not_contains "$enable_output" "ai-proxy-vpn" "no AmneziaWG unit is enabled"
aip_systemd_available() { return 0; }
aip_service_active() { return 1; }
AIP_MODE=install
AIP_LOOPBACK_CHANGED=0
AIP_REALITY_UNIT_CHANGED=0
AIP_REALITY_SERVER_CHANGED=0
AIP_REALITY_CONFIG_CHANGED=0
AIP_XRAY_BINARY_CHANGED=0
: > "$AIP_TEST_SYSTEMCTL_LOG"
aip_step_services
install_output="$(cat "$AIP_TEST_SYSTEMCTL_LOG")"
assert_contains "$install_output" "start ai-proxy-reality" "a fresh install starts Reality"
reality_line="$(grep -n 'start ai-proxy-reality' "$AIP_TEST_SYSTEMCTL_LOG" | head -n 1 | cut -d: -f1)"
loopback_line="$(grep -n 'start ai-proxy-loopback' "$AIP_TEST_SYSTEMCTL_LOG" | head -n 1 | cut -d: -f1)"
assert_ok "the loopback filter starts before Reality" test "$loopback_line" -lt "$reality_line"

aip_service_active() { return 0; }
AIP_MODE=repair
AIP_LOOPBACK_CHANGED=0
AIP_REALITY_CONFIG_CHANGED=1
AIP_REALITY_UNIT_CHANGED=0
AIP_RELAY_UNITS_CHANGED=0
AIP_RELAY_BINARY_CHANGED=0
AIP_RELAY_CONFIG_CHANGED=0
AIP_API_UNIT_CHANGED=0
AIP_API_ENV_CHANGED=0
AIP_API_SOURCE_CHANGED=0
AIP_DB_CHANGED=0
AIP_OIDC_CONFIG_CHANGED=0
AIP_CADDY_UNIT_CHANGED=0
AIP_CADDY_BINARY_CHANGED=0
AIP_CADDYFILE_CHANGED=0
AIP_BROWSER_UNIT_CHANGED=0
AIP_BROWSER_ASSETS_CHANGED=0
AIP_BROWSER_ENV_CHANGED=0
AIP_BROWSER_TIMEZONE_CHANGED=0
AIP_CHROME_CHANGED=0
AIP_XRAY_BINARY_CHANGED=0
AIP_REALITY_SERVER_CHANGED=0
: > "$AIP_TEST_SYSTEMCTL_LOG"
aip_step_services
assert_contains "$(cat "$AIP_TEST_SYSTEMCTL_LOG")" "restart ai-proxy-reality" \
  "a changed Reality config restarts the unit"
AIP_REALITY_CONFIG_CHANGED=0
AIP_REALITY_SERVER_CHANGED=1
: > "$AIP_TEST_SYSTEMCTL_LOG"
aip_step_services
assert_contains "$(cat "$AIP_TEST_SYSTEMCTL_LOG")" "restart ai-proxy-reality" \
  "a new server key restarts the unit"
AIP_REALITY_SERVER_CHANGED=0

# --- renderer contract ------------------------------------------------------
configs_content="$(cat "$AIP_REPO_ROOT/lib/configs.sh")"
assert_contains "$configs_content" "reality/config.json" "the configs step requires the rendered Reality config"
assert_contains "$configs_content" 'aip_reality_validate_config "$AIP_REALITY_CONFIG"' \
  "the configs step validates the Reality config with xray"
assert_contains "$configs_content" 'AIP_REALITY_SERVER_JSON' "the configs step requires server.json"
assert_not_contains "$configs_content" "awg" "no AmneziaWG validation remains"

# --- install.sh -------------------------------------------------------------
install_content="$(cat "$AIP_REPO_ROOT/install.sh")"
assert_contains "$install_content" 'source "$AIP_REPO_ROOT/lib/reality.sh"' "the reality module is sourced"
assert_not_contains "$install_content" 'lib/vpn.sh' "the vpn module is no longer sourced"
assert_not_contains "$install_content" "AI_PROXY_VPN_PORT" "the removed UDP port is not exported"
reality_step_line="$(grep -n 'aip_step reality aip_step_reality' "$AIP_REPO_ROOT/install.sh" | head -n 1 | cut -d: -f1)"
components_line="$(grep -n 'aip_step components aip_step_components' "$AIP_REPO_ROOT/install.sh" | head -n 1 | cut -d: -f1)"
units_line="$(grep -n 'aip_step units aip_step_units' "$AIP_REPO_ROOT/install.sh" | head -n 1 | cut -d: -f1)"
assert_ok "the reality step runs after the components" test "$reality_step_line" -gt "$components_line"
assert_ok "the reality step runs before the units are installed" test "$reality_step_line" -lt "$units_line"

test_summary
